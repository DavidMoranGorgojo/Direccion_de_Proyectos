"""Visor de fuentes con Qt real: se abre desde la lista de fuentes y salta entre frases.

test_conexion_simulada.py sustituye PySide6 por un shim en el mismo proceso; si es el caso,
este módulo se relanza en un proceso aparte (como test_sesion_caducada_ui.py).
"""
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

RAIZ = Path(__file__).resolve().parents[2]
QT_CON_SHIM = "PySide6.QtCore" in sys.modules and not hasattr(sys.modules["PySide6.QtCore"], "__file__")

try:
    import pymupdf
except ImportError:
    pymupdf = None

if not QT_CON_SHIM and pymupdf:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    sys.path.insert(0, str(RAIZ / "Frontend"))
    sys.path.insert(0, str(Path(__file__).parent))
    from PySide6.QtWidgets import QApplication

    from components.chat_message import ChatMessage
    from components.source_card import SourceCard
    from models.message import Message
    from models.source import Source
    from services import documentos
    from test_resaltado import pdf
    from views import visor_fuentes

    _app = QApplication.instance() or QApplication([])


@unittest.skipIf(QT_CON_SHIM or not pymupdf, "Qt sustituido por el shim o falta pymupdf")
class Visor(unittest.TestCase):
    TEXTO = ("Se realiza siempre con el motor frío [1].\n\n"
             "Un nivel bajo persistente debe investigarse antes de continuar [1].")

    def abrir(self, fuente, resultado):
        with patch.object(documentos, "descargar", return_value=resultado):
            visor = visor_fuentes.abrir_visor(None, fuente, self.TEXTO, 1)
            self.addCleanup(visor.close)
            visor.worker.wait(5000)
        _app.processEvents()
        return visor

    def fuente(self, **kw):
        return Source("HTM240-MNT-001", "2. Verificación de niveles de refrigerante con el motor detenido",
                      1, **kw)

    def test_documento_entero_y_salto_entre_frases(self):
        v = self.abrir(self.fuente(), documentos.Descarga(True, pdf().tobytes()))
        self.assertEqual(len(v.paginas), 2)
        self.assertEqual(v.posicion.text(), "Frase 1 de 2")
        v.btn_siguiente.click()
        self.assertEqual(v.posicion.text(), "Frase 2 de 2")
        v.btn_siguiente.click()
        self.assertEqual(v.posicion.text(), "Frase 1 de 2")
        v.btn_anterior.click()
        self.assertEqual(v.posicion.text(), "Frase 2 de 2")
        self.assertTrue(v.aviso_obsoleto.isHidden())

    def test_se_abre_ya_desplazado_a_la_frase_y_se_lee(self):
        self.TEXTO = "Un nivel bajo persistente debe investigarse antes de continuar [1]."
        with patch.object(documentos, "descargar",
                          return_value=documentos.Descarga(True, pdf().tobytes())):
            v = visor_fuentes.abrir_visor(None, self.fuente(), self.TEXTO, 1)
            self.addCleanup(v.close)
            v.resize(500, 220)
            v.worker.wait(5000)
        for _ in range(20):
            _app.processEvents()
        barra = v.scroll.verticalScrollBar()
        al_abrir = barra.value()
        v._desplazar()
        self.assertEqual(al_abrir, barra.value())
        self.assertGreater(al_abrir, 0)
        self.assertEqual(v.objectName(), "visorFuentes")

    def test_avisa_si_esta_sustituido_o_la_version_no_coincide(self):
        v = self.abrir(self.fuente(obsoleto=True), documentos.Descarga(True, pdf().tobytes()))
        self.assertFalse(v.aviso_obsoleto.isHidden())
        self.assertIn("sustituido", v.aviso_obsoleto.text())
        v = self.abrir(self.fuente(chunk_id="HTM240-MNT-001@2.0_x"),
                       documentos.Descarga(True, pdf().tobytes()))
        self.assertFalse(v.aviso_version.isHidden())

    def test_error_de_descarga_se_muestra(self):
        v = self.abrir(self.fuente(), documentos.Descarga(False, error=documentos.NO_DISPONIBLE))
        self.assertEqual(v.estado.text(), documentos.NO_DISPONIBLE)
        self.assertFalse(v.btn_siguiente.isEnabled())

    def test_pdf_ilegible(self):
        v = self.abrir(self.fuente(), documentos.Descarga(True, b"%PDF-roto"))
        self.assertEqual(v.estado.text(), visor_fuentes.ILEGIBLE)

    def test_se_abre_desde_la_lista_de_fuentes(self):
        fuentes = [self.fuente(), Source("HTM240-BOL-001", "Documento completo", 1)]
        fila = ChatMessage(Message("assistant", "Dato [2].", sources=fuentes))
        tarjetas = fila.findChildren(SourceCard)
        with patch.object(visor_fuentes, "abrir_visor") as abrir:
            tarjetas[1].btn_ver.click()
        self.assertEqual(abrir.call_args.args[1:], (fuentes[1], "Dato [2].", 2))


@unittest.skipUnless(QT_CON_SHIM and pymupdf, "Qt real en este proceso: se ejecuta directamente")
class VisorEnProcesoAparte(unittest.TestCase):
    def test_visor_con_qt_real(self):
        env = {**os.environ, "QT_QPA_PLATFORM": "offscreen"}
        env["PYTHONPATH"] = os.pathsep.join(
            [str(RAIZ / "shared"), str(RAIZ), str(RAIZ / "Frontend"), env.get("PYTHONPATH", "")])
        r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(Path(__file__))],
                           cwd=RAIZ, env=env, capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-1000:])


if __name__ == "__main__":
    unittest.main()
