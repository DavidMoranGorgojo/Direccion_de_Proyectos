"""Ejecuta incidencias_qt_real.py (PySide6 real) en un intérprete aparte, fuera del doble de Qt."""

import os
import subprocess
import sys
import unittest
from pathlib import Path

GUION = Path(__file__).with_name("incidencias_qt_real.py")


class TestVentanaConQtReal(unittest.TestCase):
    def test_ventana_del_historico_y_botones(self):
        r = subprocess.run([sys.executable, str(GUION)], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=120,
                           env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONIOENCODING": "utf-8"})
        if r.returncode == 77:
            self.skipTest("PySide6 no está instalado")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
