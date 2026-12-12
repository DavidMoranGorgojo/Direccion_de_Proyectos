"""Ventana del histórico con PySide6 real (sin pantalla).

No la recoge pytest directamente: el resto de pruebas de Frontend sustituye PySide6 por un doble en
sys.modules, así que test_incidencias_ventana.py la ejecuta en un intérprete aparte.
"""

from __future__ import annotations
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
sys.path[:0] = [str(ROOT_DIR / "Frontend"), str(ROOT_DIR)]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["ARSOFT_MODO"] = "simulado"
os.environ.pop("ARSOFT_API_URL", None)

try:
    from PySide6.QtWidgets import QApplication
except ImportError:
    sys.exit(77)

APP = QApplication.instance() or QApplication([])

from models.message import Message, ROLE_BOT  # noqa: E402
from services import api, incidencias  # noqa: E402
from views.incidencias import IncidentsWindow  # noqa: E402
from views.main_window import MainWindow  # noqa: E402


class _Sincrono(unittest.TestCase):
    def setUp(self):
        incidencias.reset_mock()
        # El hilo de red se ejecuta en el propio test: las señales llegan al momento
        parche = patch.object(incidencias.IncidentWorker, "start", incidencias.IncidentWorker.run)
        parche.start()
        self.addCleanup(parche.stop)


class TestVentanaHistorico(_Sincrono):
    def setUp(self):
        super().setUp()
        incidencias.escalate("demo-chat-001", "nota del técnico")
        self.caducada = []
        self.win = IncidentsWindow(on_session_expired=lambda: self.caducada.append(1))
        self.win.show()

    def tearDown(self):
        self.win.close()

    def elegir(self, fila=0):
        self.win.list.setCurrentRow(fila)

    def test_lista_y_detalle(self):
        self.assertEqual(self.win.list.count(), 1)
        self.assertIn("abierta", self.win.list.item(0).text())
        self.assertFalse(self.win.form.isVisible())
        self.elegir()
        texto = self.win.detail.toPlainText()
        for trozo in ("nota del técnico", "¿Qué hago si sube la temperatura?", "Comprueba el nivel"):
            self.assertIn(trozo, texto)
        self.assertTrue(self.win.form.isVisible())

    def test_filtro_y_busqueda(self):
        self.win.state.setCurrentIndex(self.win.state.findData("resuelta"))
        self.assertEqual(self.win.list.count(), 0)
        self.assertIn("No hay incidencias", self.win.status.text())
        self.win.state.setCurrentIndex(0)
        self.win.search.setText("no está en ninguna parte")
        self.win.search.returnPressed.emit()
        self.assertEqual(self.win.list.count(), 0)
        self.win.search.setText("temperatura")
        self.win.search.returnPressed.emit()
        self.assertEqual(self.win.list.count(), 1)

    def test_en_curso_y_resolver_con_causa_y_solucion(self):
        self.elegir()
        self.win.btn_progress.click()
        self.assertIn("en curso", self.win.list.item(0).text())
        self.win.btn_resolve.click()                       # sin causa ni solución no se envía
        self.assertIn("causa", self.win.status.text())
        self.assertEqual(incidencias.get_incident(1).data["estado"], "en_curso")
        self.win.cause.setPlainText("Aire en el circuito")
        self.win.solution.setPlainText("Purgar")
        self.win.btn_resolve.click()
        self.assertEqual(incidencias.get_incident(1).data["estado"], "resuelta")
        self.assertIn("Aire en el circuito", self.win.detail.toPlainText())
        self.assertFalse(self.win.form.isVisible())

    def test_un_error_al_resolver_conserva_lo_escrito(self):
        self.elegir()
        self.win.cause.setPlainText("Aire")
        self.win.solution.setPlainText("Purga")
        fallo = incidencias.IncidentResult(False, error=incidencias.FAILED)
        with patch("services.incidencias.update_incident", return_value=fallo):
            self.win.btn_resolve.click()
        self.assertEqual(self.win.status.text(), incidencias.FAILED)
        self.assertEqual(self.win.cause.toPlainText(), "Aire")
        self.assertTrue(self.win.btn_resolve.isEnabled())

    def test_casos_del_manual(self):
        casos = incidencias.IncidentResult(True, {"casos": [{"seccion": "Caso 1", "pagina": 1, "texto": "Ruido"}]})
        with patch("services.incidencias.references", return_value=casos):
            self.win.btn_manual.click()
        self.assertIn("Ruido", self.win.detail.toPlainText())
        self.assertIn("HTM240-HIS-001", self.win.detail.toPlainText())
        self.assertFalse(self.win.form.isVisible())

    def test_sesion_caducada(self):
        caducada = incidencias.IncidentResult(False, error=api.SESSION_EXPIRED, session_expired=True)
        with patch("services.incidencias.list_incidents", return_value=caducada):
            self.win.reload()
        self.assertEqual(self.caducada, [1])


class TestVentanaPrincipal(_Sincrono):
    def test_botones_en_la_interfaz_real(self):
        with patch.object(api.HistoryWorker, "start", api.HistoryWorker.run):
            window = MainWindow("demo")
        window.resize(1100, 720)
        window.show()
        for boton in (window.incidencias.btn_escalate, window.incidencias.btn_history):
            self.assertTrue(boton.isVisible())
        row = window._add_bubble(Message(ROLE_BOT, "Sin datos", "sin_evidencia", "t-1"))
        self.assertIsNotNone(row.bubble.findChild(type(window.incidencias.btn_escalate), "btnEscalate"))
        window.incidencias.btn_history.click()
        self.assertTrue(window.incidencias.history.isVisible())
        history = window.incidencias.history
        window.close()
        self.assertFalse(history.isVisible())              # se cierra con la ventana principal


if __name__ == "__main__":
    unittest.main()
