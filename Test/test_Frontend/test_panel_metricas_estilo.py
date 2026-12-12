"""Panel de métricas: ventana ampliable, colores por valor y estado, y orden por fecha.

Con el PySide6 real en un proceso aparte, como en test_panel_metricas.py.
"""
import json
import os
import subprocess
import sys
import textwrap
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
DATOS = {
    "total": 4, "por_estado": {"respuesta": 3, "error": 1},
    "latencia_ms": {"mediana": 7700.0, "p95": 26000.0},
    "valoraciones": {"total": 2, "utiles": 1, "porcentaje_utiles": 50.0},
    "por_dia": [{"fecha": "2026-11-30", "total": 1, "respondidas": 1},
                {"fecha": "2026-12-01", "total": 3, "respondidas": 2}],
    "documentos": [],
    "sin_respuesta": [{"creado_en": "2026-12-01T10:00:00Z", "pregunta": "b", "estado": "error"},
                      {"creado_en": "2026-11-30T10:00:00Z", "pregunta": "a", "estado": "sin_evidencia"}],
}

GUION = textwrap.dedent("""
    import json, sys
    from PySide6.QtWidgets import QApplication, QTableWidget, QFrame
    from PySide6.QtCore import Qt
    app = QApplication([])
    from services import api
    api.call = lambda *a, **k: (200, json.loads(sys.argv[1]))
    from views.metricas_window import PanelMetricas, nivel_mediana, nivel_p95, nivel_utiles

    assert [nivel_mediana(v) for v in (8000, 8001, 15001, None)] == ["bien", "regular", "mal", "neutro"]
    assert [nivel_p95(v) for v in (15000, 25000, 25001)] == ["bien", "regular", "mal"]
    assert [nivel_utiles(v) for v in (49.9, 50, 75, 75.1, None)] == ["mal", "regular", "regular", "bien", "neutro"]

    panel = PanelMetricas()
    for worker in list(PanelMetricas.en_curso):
        worker.wait()
    for _ in range(3):
        app.processEvents()

    assert panel.windowFlags() & Qt.WindowMaximizeButtonHint, "no se puede maximizar"
    niveles = {n: panel.findChild(QFrame, f"cifra{n}").property("nivel")
               for n in ("Total", "Mediana", "P95", "Utiles")}
    assert niveles == {"Total": "total", "Mediana": "bien", "P95": "mal", "Utiles": "regular"}, niveles

    t = panel.findChild(QTableWidget, "tablaEstados")
    color = lambda f: t.item(f, 0).background().color().name()
    assert len({color(f) for f in range(5)}) == 5, "cada estado con su color"
    assert t.item(0, 0).font().bold() and not t.item(4, 0).font().bold()

    for nombre, inicial in (("tablaDias", ["30/11/2026", "01/12/2026"]), ("tablaSinRespuesta", None)):
        t = panel.findChild(QTableWidget, nombre)
        primera = lambda: [t.item(f, 0).text()[:10] for f in range(t.rowCount())]
        antes = primera()
        assert inicial is None or antes == inicial, antes
        assert t.horizontalHeader().isSortIndicatorShown()
        t.horizontalHeader().sectionClicked.emit(0)
        assert primera() == antes[::-1], (nombre, antes, primera())  # por fecha, no por texto
        t.horizontalHeader().sectionClicked.emit(1)                   # otra columna no ordena
        assert primera() == antes[::-1]
        t.horizontalHeader().sectionClicked.emit(0)
        assert primera() == antes
    print("OK")
""")


class PanelEstilo(unittest.TestCase):
    def test_colores_orden_y_tamano(self):
        entorno = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONIOENCODING": "utf-8",
                   "PYTHONPATH": str(RAIZ / "Frontend")}
        r = subprocess.run([sys.executable, "-c", GUION, json.dumps(DATOS)], env=entorno,
                           capture_output=True, text=True, encoding="utf-8", timeout=120)
        if "No module named 'PySide6" in r.stderr:
            self.skipTest("PySide6 no instalado")
        self.assertEqual(r.stdout.strip(), "OK", r.stderr)


if __name__ == "__main__":
    unittest.main()
