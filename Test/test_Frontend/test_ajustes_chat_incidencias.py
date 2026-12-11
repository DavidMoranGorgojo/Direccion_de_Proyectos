"""Criticidad con nombres coloquiales, voto fijo, citas numeradas en incidencias y casos con formato."""
import os
import subprocess
import sys
import textwrap
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ / "Frontend"))

from models.criticality import MUY_ALTA, clasificar  # noqa: E402


def nivel(texto):
    c = clasificar(texto)
    return c.nivel if c else None


class TestigoPorSuNombreColoquial(unittest.TestCase):
    def test_testigo_rojo_del_motor_es_muy_alta(self):
        for texto in ("Tengo el testigo rojo del motor parpadeando",
                      "Tengo la luz roja del motor parpadeando",
                      "Se me ha encendido el de la batería y el rojo del motor está parpadeando, ¿llego?"):
            with self.subTest(texto=texto):
                self.assertEqual(nivel(texto), MUY_ALTA)

    def test_lo_que_no_es_un_testigo_no_se_clasifica(self):
        for texto in ("Veo líquido rojo debajo del motor", "Se ve el líquido rojo del motor goteando",
                      "¿Cómo purgo el circuito del motor?", "¿Cada cuánto se cambia el filtro de la batería?",
                      "El ventilador del motor no para"):
            with self.subTest(texto=texto):
                self.assertIsNone(nivel(texto))


GUION = textwrap.dedent("""
    import sys
    sys.path.insert(0, "Frontend")
    from PySide6.QtWidgets import QApplication, QTextEdit
    app = QApplication([])
    from services import api
    api.call = lambda *a, **k: (200, {"incidencias": [], "total": 0})
    from components.chat_message import ChatMessage
    from models.message import Message, ROLE_BOT
    from models.response import STATUS_OK
    from views import incidencias as v

    # voto: una vez puesto no se cambia; si falla (vuelve a None) se puede reintentar
    w = ChatMessage(Message(ROLE_BOT, "Texto.", STATUS_OK, "t-1"))
    assert w.btn_up.isEnabled() and w.btn_down.isEnabled()
    w.set_rating(True); w.set_rating_enabled(True)
    assert not w.btn_up.isEnabled() and not w.btn_down.isEnabled() and w.btn_up.isChecked()
    w.set_rating(None); w.set_rating_enabled(True)
    assert w.btn_up.isEnabled() and w.btn_down.isEnabled()
    ya = ChatMessage(Message(ROLE_BOT, "Texto.", STATUS_OK, "t-2", rating=False))
    assert not ya.btn_up.isEnabled() and ya.btn_down.isChecked()

    # incidencia: las citas salen como número, igual que en el chat
    item = {"id": 1, "estado": "abierta", "resumen": "r", "creada_en": "2026-12-11T10:00:00Z",
            "conversacion": [{"role": "assistant", "contenido": "Dato [HTM240-A@1.0_x_01_ab].",
                              "fuentes": [{"chunk_id": "HTM240-A@1.0_x_01_ab", "documento": "HTM240-A",
                                           "seccion": "s", "pagina": 2}]}]}
    texto = v.describe(item)
    assert "Dato [1]." in texto and "[1] HTM240-A §s, pág. 2" in texto and "@1.0" not in texto, texto

    # casos del manual: título destacado y apartados con sangría, sin interpretar el corpus como HTML
    ventana = v.IncidentsWindow()
    ventana._show_references({"casos": [{"seccion": "HTM-CASO-004 — <b>x</b>", "pagina": 3, "texto":
        "HTM-CASO-004 — <b>x</b>\\r\\n• Condiciones ambientales: 10 C\\r\\n• Descripción del usuario: no calienta\\r\\nel coche"}]})
    html, plano = ventana.detail.toHtml(), ventana.detail.toPlainText()
    assert "margin-left:28px" in html and "color:#7dd3fc" in html, html[:2000]
    assert "<b>x</b>" in plano and "Condiciones ambientales: 10 C" in plano, plano
    assert "no calienta el coche" in plano, plano
    assert plano.count("HTM-CASO-004") == 1, plano
    ventana.close()
    print("OK")
""")


class VentanasConQtReal(unittest.TestCase):
    def test_voto_citas_y_casos(self):
        entorno = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONIOENCODING": "utf-8"}
        r = subprocess.run([sys.executable, "-c", GUION], env=entorno, cwd=RAIZ, capture_output=True,
                           text=True, encoding="utf-8", timeout=120)
        if "No module named 'PySide6" in r.stderr:
            self.skipTest("PySide6 no instalado")
        self.assertEqual(r.stdout.strip(), "OK", r.stderr)


class ResumenRecortado(unittest.TestCase):
    def test_la_consulta_larga_acaba_en_puntos_suspensivos(self):
        # en otro proceso: importar aquí el Backend cambiaba el estado de sus propios tests
        guion = textwrap.dedent("""
            from Backend.api.app.incidencias import resumir
            m = [{"role": "user", "content": "x", "contenido": "palabra " * 60}, {"role": "user", "contenido": "corta"}]
            l = resumir(m, "").split("\\n")
            assert l[0].endswith("palabra…"), l[0]
            assert len(l[0]) <= len("Consulta inicial: ") + 301
            assert l[1] == "Última pregunta: corta", l[1]
            print("OK")
        """)
        entorno = {**os.environ, "PYTHONIOENCODING": "utf-8",
                   "PYTHONPATH": f"{RAIZ}{os.pathsep}{RAIZ / 'shared'}"}
        r = subprocess.run([sys.executable, "-c", guion], env=entorno, cwd=RAIZ, capture_output=True,
                           text=True, encoding="utf-8", timeout=120)
        self.assertEqual(r.stdout.strip(), "OK", r.stderr)


if __name__ == "__main__":
    unittest.main()
