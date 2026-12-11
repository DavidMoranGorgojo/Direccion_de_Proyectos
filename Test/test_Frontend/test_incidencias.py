"""
Incidencias en el Frontend: capa de red y escalado desde el chat.
La ventana del histórico se prueba con PySide6 real en test_incidencias_ventana.py.

Ejecución:
    pytest Test/test_Frontend/test_incidencias.py
"""

from __future__ import annotations
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
for path_dir in (str(ROOT_DIR / "Frontend"), str(ROOT_DIR)):
    if path_dir not in sys.path:
        sys.path.insert(0, path_dir)

from Test.test_Frontend import qt_test_harness

qt_test_harness.setup_qt_harness()

from models.message import Message, ROLE_BOT  # noqa: E402
from models.response import (STATUS_CLARIFY, STATUS_ERROR, STATUS_NO_EVIDENCE, STATUS_OK)  # noqa: E402
from services import api, incidencias  # noqa: E402
from Test.test_Frontend.test_conexion_simulada import BaseFrontendTestCase  # noqa: E402
from views.main_window import MainWindow  # noqa: E402


class TestServicio(BaseFrontendTestCase):

    def real(self, status, data):
        api.MODO = "real"
        return patch("services.api.call", return_value=(status, data))

    def test_rutas_y_cuerpos(self):
        casos = (
            (lambda: incidencias.escalate("c/1", "nota"), "POST", "/incidencias",
             {"conversacion_id": "c/1", "comentario": "nota"}),
            (lambda: incidencias.list_incidents("en_curso", "bomba de agua"), "GET",
             "/incidencias?limit=200&estado=en_curso&q=bomba+de+agua", None),
            (lambda: incidencias.list_incidents(), "GET", "/incidencias?limit=200", None),
            (lambda: incidencias.get_incident(7), "GET", "/incidencias/7", None),
            (lambda: incidencias.update_incident(7, "resuelta", "Aire", "Purga"), "PATCH", "/incidencias/7",
             {"estado": "resuelta", "causa": "Aire", "solucion": "Purga"}),
            (lambda: incidencias.references(), "GET", "/incidencias/referencias", None),
        )
        for llamada, metodo, ruta, cuerpo in casos:
            with self.real(200, {}) as m:
                self.assertTrue(llamada().ok, ruta)
            m.assert_called_once_with(metodo, ruta, cuerpo)

    def test_201_es_una_incidencia_nueva_y_200_una_ya_abierta(self):
        for status, nueva in ((201, True), (200, False)):
            with self.real(status, {"id": 3}):
                res = incidencias.escalate("c", "")
            self.assertEqual((res.ok, res.created, res.data), (True, nueva, {"id": 3}))

    def test_errores(self):
        with self.real(401, None):
            res = incidencias.list_incidents()
        self.assertEqual((res.ok, res.session_expired, res.error), (False, True, api.SESSION_EXPIRED))
        for status, data, texto in ((409, {"mensaje": "La incidencia ya está resuelta."}, "ya está resuelta"),
                                    (404, {"mensaje": "La incidencia no existe."}, "no existe"),
                                    (503, None, incidencias.FAILED), (200, None, incidencias.FAILED)):
            with self.real(status, data):
                res = incidencias.get_incident(1)
            self.assertFalse(res.ok, status)
            self.assertIn(texto, res.error)
        api.MODO = "real"
        with patch("services.api.call", side_effect=api.ConnectionFailed("caído")):
            self.assertEqual(incidencias.get_incident(1).error, incidencias.FAILED)

    def test_modo_simulado_de_principio_a_fin(self):
        incidencias.reset_mock()
        self.assertTrue(incidencias.escalate("demo-chat-001", "nota").created)
        self.assertFalse(incidencias.escalate("demo-chat-001", "").created)
        (una,) = incidencias.list_incidents().data["incidencias"]
        self.assertEqual(una["estado"], "abierta")
        self.assertEqual(len(incidencias.get_incident(una["id"]).data["conversacion"]), 2)
        self.assertTrue(incidencias.update_incident(una["id"], "resuelta", "Aire", "Purga").ok)
        self.assertEqual(incidencias.list_incidents("abierta").data["incidencias"], [])
        self.assertEqual(len(incidencias.list_incidents(q="purga").data["incidencias"]), 1)
        self.assertFalse(incidencias.escalate("no-existe", "").ok)


class TestEscaladoDesdeElChat(BaseFrontendTestCase):

    def setUp(self):
        super().setUp()
        incidencias.reset_mock()
        self.window = MainWindow("demo")
        self.avisos = []
        parche = patch("views.incidencias_chat.QMessageBox")
        self.caja = parche.start()
        self.addCleanup(parche.stop)

    def pedir_nota(self, texto="nota", aceptado=True):
        return patch("views.incidencias_chat.QInputDialog.getText", return_value=(texto, aceptado))

    def burbuja(self, status):
        return self.window._add_bubble(Message(ROLE_BOT, "texto", status, "t-1"))

    def boton(self, row):
        return next((w for w in row.bubble.findChildren(None) if w.objectName() == "btnEscalate"), None)

    def test_cabecera_con_los_dos_botones(self):
        self.assertEqual(self.window.incidencias.btn_escalate.text(), "Escalar a especialista")
        self.assertEqual(self.window.incidencias.btn_history.text(), "Incidencias")

    def test_se_ofrece_escalar_sin_evidencia_y_en_error(self):
        for status in (STATUS_NO_EVIDENCE, STATUS_ERROR):
            self.assertIsNotNone(self.boton(self.burbuja(status)), status)
        for status in (STATUS_OK, STATUS_CLARIFY):
            self.assertIsNone(self.boton(self.burbuja(status)), status)

    def test_escalar_la_conversacion_actual(self):
        with self.pedir_nota("ya purgado"):
            self.boton(self.burbuja(STATUS_NO_EVIDENCE)).click()
        (una,) = incidencias.list_incidents().data["incidencias"]
        self.assertEqual(una["conversacion_id"], "demo-chat-001")
        self.assertIn("ya purgado", una["resumen"])
        self.assertIn(f"nº {una['id']}", self.caja.information.call_args.args[2])
        self.assertTrue(self.window.incidencias.btn_escalate.isEnabled())

    def test_cancelar_no_escala(self):
        with self.pedir_nota(aceptado=False):
            self.window.incidencias.btn_escalate.click()
        self.assertEqual(incidencias.list_incidents().data["incidencias"], [])

    def test_no_se_escala_un_chat_sin_enviar_ni_con_respuesta_pendiente(self):
        self.window._worker = object()
        with self.pedir_nota() as nota:
            self.window.incidencias.btn_escalate.click()
            self.window._worker = None
            self.window.new_chat()
            self.window.incidencias.btn_escalate.click()
        nota.assert_not_called()
        self.assertEqual(self.caja.information.call_count, 2)
        self.assertEqual(incidencias.list_incidents().data["incidencias"], [])

    def test_sesion_caducada_cierra_la_sesion(self):
        salidas = []
        self.window.logged_out.connect(lambda: salidas.append(1))
        caducada = incidencias.IncidentResult(False, error=api.SESSION_EXPIRED, session_expired=True)
        with self.pedir_nota(), patch("services.incidencias.escalate", return_value=caducada):
            self.window.incidencias.btn_escalate.click()
        self.assertTrue(salidas)   # el doble de Qt comparte las señales entre ventanas: puede llegar repetida

    def test_error_al_escalar_se_avisa(self):
        fallo = incidencias.IncidentResult(False, error=incidencias.FAILED)
        with self.pedir_nota(), patch("services.incidencias.escalate", return_value=fallo):
            self.window.incidencias.btn_escalate.click()
        self.assertEqual(self.caja.warning.call_args.args[2], incidencias.FAILED)
        self.assertTrue(self.window.incidencias.btn_escalate.isEnabled())


if __name__ == "__main__":
    unittest.main()
