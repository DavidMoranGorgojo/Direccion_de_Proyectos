"""Modo guiado: unidad de la medida, casillas visibles y diálogos en español y legibles."""
import os
import subprocess
import sys
import textwrap
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]

GUION = textwrap.dedent("""
    import sys
    sys.path.insert(0, "Frontend")          # en la raíz hay otro main.py
    from PySide6.QtWidgets import QApplication, QDialogButtonBox
    app = QApplication([])
    import main
    from views import procedure_window as pw

    assert pw.medida_con_unidad("11", "l/min") == "11 l/min"
    assert pw.medida_con_unidad(" 11 l/min ", "l/min") == "11 l/min"   # no se repite
    assert pw.medida_con_unidad("", "bar") == ""                        # sin número no hay medida
    assert pw.medida_con_unidad("OK", "") == "OK"
    assert pw.medida_con_unidad("10.7", "l/min") == "10,7 l/min"        # decimal con coma
    assert pw.medida_con_unidad("1.35", "bar") == "1,35 bar"
    assert pw.medida_con_unidad("10,7", "") == "10,7"
    for sin_tocar in ("1.500", "V2.0", "1.2.3", "MIN."):                # millares, versiones, texto
        assert pw.medida_con_unidad(sin_tocar, "") == sin_tocar, sin_tocar
    assert "l/min" in pw.UNIDADES and "bar" in pw.UNIDADES

    assert "QCheckBox::indicator:checked" in pw.ESTILO and "check.svg" in pw.ESTILO
    from pathlib import Path
    from paths import icon
    assert Path(icon("check.svg")).is_file()
    assert "QTreeView" in pw.ESTILO, "la lista de carpetas del diálogo de exportar sin fondo oscuro"

    main.traducir(app)
    caja = QDialogButtonBox(QDialogButtonBox.Cancel)
    texto = caja.button(QDialogButtonBox.Cancel).text()
    assert texto.replace("&", "") == "Cancelar", texto
    print("OK")
""")


class AjustesModoGuiado(unittest.TestCase):
    def test_unidades_casillas_y_dialogos(self):
        entorno = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONIOENCODING": "utf-8",
                   "PYTHONPATH": str(RAIZ / "Frontend")}
        r = subprocess.run([sys.executable, "-c", GUION], env=entorno, capture_output=True, text=True,
                           encoding="utf-8", timeout=120, cwd=RAIZ)
        if "No module named 'PySide6" in r.stderr:
            self.skipTest("PySide6 no instalado")
        self.assertEqual(r.stdout.strip(), "OK", r.stderr)


if __name__ == "__main__":
    unittest.main()
