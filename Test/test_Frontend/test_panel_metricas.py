"""Panel de métricas del administrador: petición, rol de la sesión, acceso y vista.

El acceso se prueba con el arnés de PySide6, como el resto del Frontend. La vista usa widgets que el
arnés no tiene (QDateEdit, QTableWidget…), así que se prueba con el PySide6 real en un proceso aparte.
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

from services import api, auth, metricas, session  # noqa: E402
from Test.test_Frontend.test_conexion_simulada import BaseFrontendTestCase  # noqa: E402
from views import metricas_acceso  # noqa: E402
from views.main_window import MainWindow  # noqa: E402

DATOS = {
    "desde": "2026-12-01", "hasta": "2026-12-10", "zona": "Europe/Madrid", "total": 4,
    "por_estado": {"respuesta": 3, "sin_evidencia": 1, "aclaracion": 0, "fuera_de_ambito": 0, "error": 0},
    "latencia_ms": {"mediana": 7700.0, "p95": 16000.0},
    "valoraciones": {"total": 3, "utiles": 2, "porcentaje_utiles": 66.7},
    "por_dia": [{"fecha": "2026-12-01", "total": 4, "respondidas": 3}],
    "documentos": [{"documento": "HTM240-MNT-001", "version": "1.1", "citas": 3}],
    "sin_respuesta": [{"creado_en": "2026-12-01T10:00:00Z", "pregunta": "<b>¿Par de apriete?</b>",
                       "estado": "sin_evidencia", "codigo_error": ""}],
    "tokens": {"consultas_con_dato": 2, "rapido": {"entrada": 300, "salida": 30},
               "potente": {"entrada": 900, "salida": 120},
               "por_dia": [{"fecha": "2026-12-01", "rapido_entrada": 100, "rapido_salida": 10,
                            "potente_entrada": 300, "potente_salida": 40},
                           {"fecha": "2026-12-02", "rapido_entrada": 200, "rapido_salida": 20,
                            "potente_entrada": 600, "potente_salida": 80}]},
    "negativas": [{"creado_en": "2026-12-01T11:00:00Z", "pregunta": "¿Par?", "motivo": "incompleta",
                   "respuesta": "Aprieta [HTM240-PRC-001@1.0_a_01_ab] bien."},
                  {"creado_en": "2026-12-02T11:00:00Z", "pregunta": "¿Otra?", "motivo": "", "respuesta": "No."}],
}


class TestPeticion(BaseFrontendTestCase):
    def test_envia_el_rango_de_fechas(self):
        with patch("services.api.call", return_value=(200, DATOS)) as m:
            res = metricas.fetch_metrics("2026-12-01", "2026-12-10")
        m.assert_called_once_with("GET", "/metricas?desde=2026-12-01&hasta=2026-12-10")
        self.assertTrue(res.ok)
        self.assertEqual(res.datos, DATOS)

    def test_errores(self):
        casos = {401: metricas.api.SESSION_EXPIRED, 403: metricas.SOLO_ADMIN, 422: metricas.RANGO_INVALIDO,
                 503: metricas.NO_DISPONIBLE, 404: metricas.NO_DISPONIBLE}
        for status, mensaje in casos.items():
            with patch("services.api.call", return_value=(status, None)):
                res = metricas.fetch_metrics("2026-12-01", "2026-12-10")
            self.assertEqual((res.ok, res.error, res.session_expired), (False, mensaje, status == 401), status)
        with patch("services.api.call", return_value=(200, {"total": 1})):
            self.assertFalse(metricas.fetch_metrics("2026-12-01", "2026-12-10").ok)
        with patch("services.api.call", side_effect=api.ConnectionFailed()):
            self.assertFalse(metricas.fetch_metrics("2026-12-01", "2026-12-10").ok)


class TestRolEnLaSesion(BaseFrontendTestCase):
    def test_el_login_devuelve_el_rol_y_la_sesion_lo_guarda(self):
        respuesta = {"estado": "autenticado", "token": "t",
                     "usuario": {"id": "1", "nombre_usuario": "admin", "rol": "admin"}}
        with patch("services.api.call", return_value=(200, respuesta)):
            res = auth.login("admin", "x")
        self.assertEqual(res.rol, "admin")
        session.start(res.user, res.token, res.user_id, res.rol)
        self.assertEqual(session.rol, "admin")
        session.clear()
        self.assertEqual(session.rol, "")

    def test_main_pasa_el_rol_a_la_sesion(self):
        fuente = (ROOT_DIR / "Frontend" / "main.py").read_text(encoding="utf-8")
        self.assertIn("session.start(res.user, res.token, res.user_id, res.rol)", fuente)


class TestAcceso(BaseFrontendTestCase):
    def boton(self, rol):
        session.start("u", "t", "1", rol)
        ventana = MainWindow("u")
        return ventana, ventana.findChild(metricas_acceso.QPushButton, "btnMetricas")

    def test_solo_el_admin_ve_el_boton(self):
        self.assertIsNone(self.boton("usuario")[1])
        self.assertIsNone(self.boton("")[1])
        self.assertIsNotNone(self.boton("admin")[1])


GUION = textwrap.dedent("""
    import json, sys
    from PySide6.QtWidgets import QApplication, QTableWidget, QLabel, QPushButton
    from PySide6.QtCore import QDate, Qt
    app = QApplication([])
    from services import api
    pedidas, respuestas = [], [(200, json.loads(sys.argv[1])), (401, None)]
    def falsa(metodo, ruta, cuerpo=None):
        pedidas.append(ruta)
        return respuestas[min(len(pedidas), 2) - 1]
    api.call = falsa
    from views.metricas_window import PanelMetricas

    panel = PanelMetricas()
    def esperar():
        for worker in list(PanelMetricas.en_curso):
            worker.wait()
        for _ in range(3):
            app.processEvents()
    esperar()
    texto = lambda n: panel.findChild(QLabel, n).text()
    def filas(nombre):
        t = panel.findChild(QTableWidget, nombre)
        return [[t.item(f, c).text() for c in range(t.columnCount()) if t.item(f, c)]
                for f in range(t.rowCount())]
    hoy = QDate.currentDate()
    assert pedidas == [f"/metricas?desde={hoy.addDays(-29).toString(Qt.ISODate)}&hasta={hoy.toString(Qt.ISODate)}"], pedidas
    assert texto("valorTotal") == "4", texto("valorTotal")
    assert texto("valorMediana") == "7,7 s" and texto("valorP95") == "16,0 s"
    assert texto("valorUtiles") == "66,7 %" and "2 de 3" in texto("detalleUtiles")
    assert filas("tablaEstados")[0] == ["Respondidas", "3", "75,0 %"], filas("tablaEstados")
    assert [f[0] for f in filas("tablaEstados")] == ["Respondidas", "Sin evidencia", "Aclaración",
                                                      "Fuera de ámbito", "Error"]
    assert filas("tablaDias") == [["01/12/2026", "4", "3"]], filas("tablaDias")
    assert filas("tablaDocumentos") == [["HTM240-MNT-001", "1.1", "3"]]
    sin = filas("tablaSinRespuesta")
    assert sin[0][1:] == ["Sin evidencia", "<b>¿Par de apriete?</b>"], sin

    from PySide6.QtWidgets import QPlainTextEdit
    negativas = panel.findChild(QTableWidget, "tablaNegativas")
    detalle = panel.findChild(QPlainTextEdit, "detalleNegativa")
    assert [f[1:] for f in filas("tablaNegativas")] == [["¿Otra?", "—"], ["¿Par?", "incompleta"]], filas("tablaNegativas")
    negativas.selectRow(1)                           # la más antigua: lo más reciente va arriba
    texto_detalle = detalle.toPlainText()
    for trozo in ("¿Par?", "incompleta", "Aprieta bien."):
        assert trozo in texto_detalle, texto_detalle
    assert "HTM240-PRC-001" not in texto_detalle

    from PySide6.QtCharts import QBarCategoryAxis, QChartView, QPieSeries, QStackedBarSeries
    assert texto("valorTokensTotal") == "1.350", texto("valorTokensTotal")
    assert texto("valorTokensMedia") == "675" and texto("valorTokensDato") == "2 de 4", (
        texto("valorTokensMedia"), texto("valorTokensDato"))
    barras = panel.findChild(QChartView, "graficaTokensDia").chart()
    serie = [s for s in barras.series() if isinstance(s, QStackedBarSeries)][0]
    sets = {b.label(): [b.at(i) for i in range(b.count())] for b in serie.barSets()}
    assert sets == {"Modelo rápido": [110.0, 220.0], "Modelo potente": [340.0, 680.0]}, sets
    eje = [a for a in barras.axes() if isinstance(a, QBarCategoryAxis)][0]
    assert eje.categories() == ["01/12", "02/12"], eje.categories()
    queso = panel.findChild(QChartView, "quesoTokens").chart().series()[0]
    assert isinstance(queso, QPieSeries)
    assert [(r.label(), r.value()) for r in queso.slices()] == [
        ("24,4 %", 330.0), ("75,6 %", 1020.0)], [(r.label(), r.value()) for r in queso.slices()]
    nombres = [m.label() for m in panel.findChild(QChartView, "quesoTokens").chart().legend().markers(queso)]
    assert nombres == ["Modelo rápido", "Modelo potente"], nombres
    assert all(r.isLabelVisible() for r in queso.slices())

    boton = panel.findChild(QPushButton, "btnActualizarMetricas")
    desde, hasta = panel.desde, panel.hasta
    desde.setDate(hoy); hasta.setDate(hoy.addDays(-1)); boton.click()
    assert len(pedidas) == 1 and "posterior" in texto("estadoMetricas")  # rango invertido: no se pide

    caducadas = []
    panel.session_expired.connect(caducadas.append)
    hasta.setDate(hoy); boton.click(); esperar()
    assert caducadas == [api.SESSION_EXPIRED], caducadas
    print("OK")
""")


class TestVista(unittest.TestCase):
    def test_panel_con_qt_real(self):
        import json
        entorno = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONIOENCODING": "utf-8",
                   "PYTHONPATH": str(ROOT_DIR / "Frontend")}
        r = subprocess.run([sys.executable, "-c", GUION, json.dumps(DATOS)], env=entorno,
                           capture_output=True, text=True, encoding="utf-8", timeout=120)
        if "No module named 'PySide6" in r.stderr:
            self.skipTest("PySide6 no está instalado")
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "OK"), r.stderr)


if __name__ == "__main__":
    unittest.main()
