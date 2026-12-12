"""GET /documentos/{codigo}: PDF del corpus para el visor de fuentes (sin base de datos)."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from Backend.api.app.main import app
from Backend.api.app.sesiones import usuario_actual


class SinSesion(unittest.TestCase):
    def test_sin_sesion_da_401(self):
        with TestClient(app) as client:
            r = client.get("/documentos/HTM240-MNT-001")
        self.assertEqual(r.status_code, 401)
        self.assertEqual(r.json()["codigo_error"], "sesion_caducada")


class ConSesion(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.raiz = Path(tmp.name) / "manuales"
        for nombre, cuerpo in {
            "04/HTM240-MNT-001_Plan_mantenimiento.pdf": b"%PDF-vigente",
            "00/HTM240-MNT-001_Plan_mantenimiento_v1.0_SUSTITUIDO.pdf": b"%PDF-antiguo",
            "08/HTM240-BOL-001.pdf": b"%PDF-boletin",
            "HTM240_Documentacion_Completa_Alumnos.pdf": b"%PDF-todo",
        }.items():
            ruta = self.raiz / nombre
            ruta.parent.mkdir(parents=True, exist_ok=True)
            ruta.write_bytes(cuerpo)
        (Path(tmp.name) / "HTM240-SEC-001.pdf").write_bytes(b"%PDF-fuera")
        entorno = patch.dict(os.environ, {"ARSOFT_MANUALES_DIR": str(self.raiz)})
        entorno.start()
        self.addCleanup(entorno.stop)
        app.dependency_overrides[usuario_actual] = lambda: {"id": 1}
        self.addCleanup(app.dependency_overrides.pop, usuario_actual, None)
        self.client = TestClient(app)

    def test_sirve_el_documento_vigente(self):
        r = self.client.get("/documentos/HTM240-MNT-001")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["content-type"], "application/pdf")
        self.assertEqual(r.content, b"%PDF-vigente")

    def test_sirve_el_sustituido_de_la_version_pedida(self):
        r = self.client.get("/documentos/HTM240-MNT-001", params={"obsoleto": "true", "version": "1.0"})
        self.assertEqual(r.content, b"%PDF-antiguo")

    def test_nombre_sin_sufijo(self):
        self.assertEqual(self.client.get("/documentos/HTM240-BOL-001").content, b"%PDF-boletin")

    def test_no_se_sirve_otra_version_ni_la_vigente_en_lugar_de_la_sustituida(self):
        for ruta, params in (("HTM240-MNT-001", {"obsoleto": "true", "version": "0.9"}),
                             ("HTM240-BOL-001", {"obsoleto": "true"}),
                             ("HTM240-XXX-999", {})):
            r = self.client.get(f"/documentos/{ruta}", params=params)
            self.assertEqual(r.status_code, 404, (ruta, params))
            self.assertEqual(r.json()["codigo_error"], "documento_no_disponible")

    def test_no_admite_rutas(self):
        for codigo in ("..%2FHTM240-SEC-001", "%2E%2E%5CHTM240-SEC-001", "%2E%2E", "HTM240-SEC-001",
                       "HTM240_Documentacion_Completa_Alumnos", "HTM240-MNT-001.pdf", "*"):
            r = self.client.get(f"/documentos/{codigo}")
            self.assertIn(r.status_code, (404, 422), codigo)
            self.assertNotIn(b"%PDF", r.content, codigo)

    def test_sin_carpeta_de_manuales_da_404(self):
        with patch.dict(os.environ, {"ARSOFT_MANUALES_DIR": str(self.raiz / "no_existe")}):
            self.assertEqual(self.client.get("/documentos/HTM240-MNT-001").status_code, 404)
