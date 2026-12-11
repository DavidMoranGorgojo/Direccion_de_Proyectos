"""Barras de nivel de audio mientras se graba."""
import os
import subprocess
import sys
import textwrap
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]

GUION = textwrap.dedent("""
    import sys, array
    sys.path.insert(0, "Frontend")
    from PySide6.QtWidgets import QApplication
    app = QApplication([])
    from services import api
    api.call = lambda *a, **k: (200, {"chats": []})
    from components.ondas import OndasVoz, nivel_audio
    from views.main_window import MainWindow

    assert nivel_audio(b"") == 0.0
    assert nivel_audio(array.array("h", [0] * 800).tobytes()) == 0.0
    bajo = nivel_audio(array.array("h", [1000, -1000] * 400).tobytes())
    alto = nivel_audio(array.array("h", [12000, -12000] * 400).tobytes())
    assert 0 < bajo < alto <= 1.0, (bajo, alto)
    assert nivel_audio(array.array("h", [-32768] * 80).tobytes()) == 1.0

    w = MainWindow("u")
    w.show(); app.processEvents()
    w.prompt.setPlainText("texto a medias")
    w._ondas_empezar()
    ondas = w.findChild(OndasVoz)
    assert ondas.isVisible() and not w.prompt.isVisible()
    w._audio_level = 0.8
    ondas.avanzar()
    assert ondas.niveles[-1] == 0.8 and len(ondas.niveles) == ondas.BARRAS
    w._reset_microphone_button()                       # al parar, o si falla, vuelve el texto
    assert not ondas.isVisible() and w.prompt.isVisible() and not ondas.reloj.isActive()
    assert w.prompt.toPlainText() == "texto a medias"
    print("OK")
""")


class OndasAlGrabar(unittest.TestCase):
    def test_barras_en_la_barra_de_escritura(self):
        entorno = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONIOENCODING": "utf-8",
                   "ARSOFT_API_URL": ""}
        r = subprocess.run([sys.executable, "-c", GUION], env=entorno, cwd=RAIZ, capture_output=True,
                           text=True, encoding="utf-8", timeout=120)
        if "No module named 'PySide6" in r.stderr:
            self.skipTest("PySide6 no instalado")
        self.assertEqual(r.stdout.strip(), "OK", r.stderr)


if __name__ == "__main__":
    unittest.main()
