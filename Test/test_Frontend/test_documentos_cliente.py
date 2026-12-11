"""Descarga del PDF de una fuente desde el Backend."""
import io
import sys
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

RAIZ = Path(__file__).resolve().parents[2]
for ruta in (str(RAIZ / "Frontend"), str(RAIZ)):
    if ruta not in sys.path:
        sys.path.insert(0, ruta)

from Test.test_Frontend import qt_test_harness  # noqa: E402

qt_test_harness.setup_qt_harness()

from models.source import Source  # noqa: E402
from services import api, documentos, session  # noqa: E402


class Respuesta(io.BytesIO):
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class Descarga(unittest.TestCase):
    def setUp(self):
        for objetivo, valor in (("API_URL", "http://127.0.0.1:8000"), ("MODO", "real")):
            p = patch.object(api, objetivo, valor)
            p.start()
            self.addCleanup(p.stop)
        p = patch.object(session, "token", "abc")
        p.start()
        self.addCleanup(p.stop)

    def test_pide_codigo_vigencia_y_version_con_la_sesion(self):
        fuente = Source("HTM240-MNT-001", "1", 1, obsoleto=True, chunk_id="HTM240-MNT-001@1.0_x_01_ab")
        with patch("urllib.request.urlopen", return_value=Respuesta(b"%PDF-1")) as abrir:
            res = documentos.descargar(fuente)
        self.assertTrue(res.ok, res.error)
        self.assertEqual(res.contenido, b"%PDF-1")
        peticion = abrir.call_args.args[0]
        self.assertEqual(peticion.full_url,
                         "http://127.0.0.1:8000/documentos/HTM240-MNT-001?obsoleto=true&version=1.0")
        self.assertEqual(peticion.get_header("Authorization"), "Bearer abc")

    def test_el_nombre_del_documento_va_codificado(self):
        with patch("urllib.request.urlopen", return_value=Respuesta(b"%PDF-1")) as abrir:
            documentos.descargar(Source("../x?y", "1", 1))
        self.assertIn("/documentos/..%2Fx%3Fy?obsoleto=false", abrir.call_args.args[0].full_url)

    def test_errores(self):
        for codigo, esperado in ((401, api.SESSION_EXPIRED), (404, documentos.NO_DISPONIBLE),
                                 (500, documentos.FALLO)):
            error = urllib.error.HTTPError("u", codigo, "x", None, io.BytesIO(b""))
            with patch("urllib.request.urlopen", side_effect=error):
                res = documentos.descargar(Source("D", "1", 1))
            self.assertEqual((res.ok, res.error), (False, esperado), codigo)
        with patch("urllib.request.urlopen", side_effect=urllib.error.URLError("caído")):
            self.assertEqual(documentos.descargar(Source("D", "1", 1)).error, documentos.FALLO)
        with patch("urllib.request.urlopen", return_value=Respuesta(b"<html>")):
            self.assertFalse(documentos.descargar(Source("D", "1", 1)).ok)

    def test_modo_simulado_no_pide_nada(self):
        with patch.object(api, "MODO", "simulado"), patch("urllib.request.urlopen") as abrir:
            res = documentos.descargar(Source("D", "1", 1))
        abrir.assert_not_called()
        self.assertEqual(res.error, documentos.SIMULADO)


if __name__ == "__main__":
    unittest.main()
