"""Gestión de usuarios del administrador: peticiones, acceso y vista.

Como el panel de métricas: el acceso se prueba con el arnés de PySide6 y la vista, que usa widgets que
el arnés no tiene, con el PySide6 real en un proceso aparte.
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
for path_dir in (str(ROOT_DIR / "Frontend"), str(ROOT_DIR)):
    if path_dir not in sys.path:
        sys.path.insert(0, path_dir)

from Test.test_Frontend import qt_test_harness

qt_test_harness.setup_qt_harness()

from services import api, session, usuarios  # noqa: E402
from Test.test_Frontend.test_conexion_simulada import BaseFrontendTestCase  # noqa: E402
from views import metricas_acceso  # noqa: E402
from views.main_window import MainWindow  # noqa: E402


class TestPeticiones(BaseFrontendTestCase):
    def test_rutas_y_cuerpos(self):
        with patch("services.api.call", return_value=(200, {"usuarios": []})) as m:
            self.assertTrue(usuarios.list_users().ok)
            m.assert_called_with("GET", "/usuarios", None)
        alta = {"nombre_usuario": "marta", "nombre": "Marta", "contrasena": "12345678", "rol": "usuario"}
        with patch("services.api.call", return_value=(201, {"id": 5})) as m:
            self.assertTrue(usuarios.create_user(alta).ok)
            m.assert_called_with("POST", "/usuarios", alta)
        with patch("services.api.call", return_value=(200, {"id": 5})) as m:
            usuarios.deactivate_user(5)
            m.assert_called_with("POST", "/usuarios/5/baja", {})
            usuarios.deactivate_user(5, 2)
            m.assert_called_with("POST", "/usuarios/5/baja", {"reasignar_a": 2})

    def test_errores(self):
        casos = ((401, None, api.SESSION_EXPIRED, True),
                 (403, None, usuarios.SOLO_ADMIN, False),
                 (409, {"mensaje": "Ya hay un usuario con ese nombre."}, "Ya hay un usuario con ese nombre.", False),
                 (500, {"mensaje": "detalle interno"}, usuarios.FAILED, False))
        for status, cuerpo, mensaje, caducada in casos:
            with patch("services.api.call", return_value=(status, cuerpo)):
                res = usuarios.list_users()
            self.assertEqual((res.ok, res.error, res.session_expired), (False, mensaje, caducada), status)
        with patch("services.api.call", side_effect=api.ConnectionFailed()):
            self.assertEqual(usuarios.list_users().error, usuarios.FAILED)


class TestAcceso(BaseFrontendTestCase):
    def test_solo_el_admin_ve_el_boton(self):
        for rol, visto in (("usuario", False), ("", False), ("admin", True)):
            session.start("u", "t", "1", rol)
            boton = MainWindow("u").findChild(metricas_acceso.QPushButton, "btnUsuarios")
            self.assertEqual(boton is not None, visto, rol)


GUION = textwrap.dedent("""
    import sys
    from PySide6.QtWidgets import QApplication, QDialog, QPushButton, QTableWidget, QLabel
    app = QApplication([])
    from services import api

    def u(i, nombre, activo=True, pendientes=0):
        return {"id": i, "nombre_usuario": nombre, "nombre": nombre.title(), "rol": "usuario",
                "activo": activo, "incidencias_pendientes": pendientes}

    gente = [u(1, "admin"), u(2, "marta", pendientes=2), u(3, "luis"), u(4, "viejo", activo=False)]
    pedidas = []

    def falsa(metodo, ruta, cuerpo=None):
        pedidas.append((metodo, ruta, cuerpo))
        if metodo == "GET":
            return 200, {"usuarios": gente}
        return (201 if ruta == "/usuarios" else 200), {"id": 9}

    api.call = falsa
    from services import session
    session.start("admin", "t", "1", "admin")
    from views import usuarios

    def esperar():
        for _ in range(200):
            app.processEvents()
            if not usuarios.PanelUsuarios.en_curso:
                break
            from PySide6.QtCore import QThread
            QThread.msleep(5)
        app.processEvents()

    panel = usuarios.PanelUsuarios(); esperar()
    tabla = panel.findChild(QTableWidget, "tablaUsuarios")
    assert [tabla.item(f, 0).text() for f in range(tabla.rowCount())] == ["admin", "marta", "luis", "viejo"]
    assert tabla.item(3, 3).text() == "De baja" and tabla.item(0, 3).text() == "Activo"

    baja = panel.findChild(QPushButton, "btnBajaUsuario")
    assert not baja.isEnabled()                      # nada elegido
    tabla.selectRow(0); assert not baja.isEnabled()  # uno mismo
    tabla.selectRow(3); assert not baja.isEnabled()  # ya de baja
    tabla.selectRow(1); assert baja.isEnabled()

    # con incidencias pendientes hay que elegir responsable antes de aceptar
    d = usuarios.DialogoBaja(panel, gente[1], gente)
    assert [d.responsable.itemData(i) for i in range(d.responsable.count())] == [None, 1, 3]
    assert not d.aceptar.isEnabled()
    d.responsable.setCurrentIndex(2); assert d.aceptar.isEnabled() and d.elegido() == 3
    sin = usuarios.DialogoBaja(panel, gente[2], gente)
    assert sin.responsable is None and sin.aceptar.isEnabled() and sin.elegido() is None

    def aceptar_baja(dialogo):
        dialogo.responsable.setCurrentIndex(2)
        return QDialog.Accepted
    usuarios.DialogoBaja.exec = aceptar_baja
    del pedidas[:]; baja.click(); esperar()
    assert pedidas[0] == ("POST", "/usuarios/2/baja", {"reasignar_a": 3}), pedidas
    assert pedidas[1][:2] == ("GET", "/usuarios")

    a = usuarios.DialogoAlta(panel)
    assert not a.aceptar.isEnabled()
    a.usuario.setText("Nu evo"); a.nombre.setText("Nuevo"); a.clave.setText("12345678")
    assert not a.aceptar.isEnabled()                 # el usuario no admite espacios
    a.usuario.setText("Nuevo.1"); assert a.aceptar.isEnabled()
    a.clave.setText("corta"); assert not a.aceptar.isEnabled()
    a.clave.setText("12345678")
    assert a.datos() == {"nombre_usuario": "nuevo.1", "nombre": "Nuevo", "contrasena": "12345678",
                         "rol": "usuario"}

    def aceptar_alta(dialogo):
        dialogo.usuario.setText("nuevo"); dialogo.nombre.setText("N"); dialogo.clave.setText("12345678")
        return QDialog.Accepted
    usuarios.DialogoAlta.exec = aceptar_alta
    del pedidas[:]; panel.findChild(QPushButton, "btnAltaUsuario").click(); esperar()
    assert pedidas[0][:2] == ("POST", "/usuarios") and pedidas[1][:2] == ("GET", "/usuarios"), pedidas

    caducadas = []
    panel.session_expired.connect(caducadas.append)
    api.call = lambda *a, **k: (401, None)
    panel.cargar(); esperar()
    assert caducadas == [api.SESSION_EXPIRED]
    from views.incidencias import describe          # quién la lleva, en el detalle de la incidencia
    item = {"id": 1, "estado": "abierta", "usuario": "marta (usuario eliminado)", "responsable": "luis"}
    texto = describe(item)
    assert "Abierta por marta (usuario eliminado)" in texto and "Responsable: luis" in texto, texto
    assert "Responsable:" not in describe({**item, "responsable": ""})
    print("OK")
""")


class TestVista(unittest.TestCase):
    def test_vista_con_pyside6_real(self):
        entorno = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONPATH": str(ROOT_DIR / "Frontend")}
        r = subprocess.run([sys.executable, "-c", GUION], cwd=str(ROOT_DIR / "Frontend"), env=entorno,
                           capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("OK", r.stdout)


if __name__ == "__main__":
    unittest.main()
