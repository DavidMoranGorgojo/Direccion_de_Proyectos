"""En pantalla, las citas son números que remiten a la lista de fuentes, no identificadores."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "Frontend"))

from models.message import Message, numerar_citas  # noqa: E402
from models.source import Source  # noqa: E402

A = "HTM240-MAN-001@2.0_1-objetivo-del-sistema_01_0ab3e132"
B = "HTM240-BOL-002@1.0_documento-completo_01_552aa69b"
FUENTES = [Source("HTM240-MAN-001", "1", 1, chunk_id=A), Source("HTM240-BOL-002", "doc", 1, chunk_id=B)]


class CitasNumeradas(unittest.TestCase):
    def test_cada_identificador_pasa_a_su_numero_de_fuente(self):
        texto = f"Rango 3-5 A [{B}]. Tres circuitos [{A}, {B}]."
        self.assertEqual(numerar_citas(texto, FUENTES), "Rango 3-5 A [2]. Tres circuitos [1, 2].")

    def test_citas_seguidas_a_la_misma_fuente_no_se_repiten(self):
        self.assertEqual(numerar_citas(f"Dato [{A}] [{A}].", FUENTES), "Dato [1].")

    def test_lo_que_no_es_una_cita_conocida_se_deja(self):
        texto = "Ver [nota] y [OTRO@1.0_x]."
        self.assertEqual(numerar_citas(texto, FUENTES), texto)

    def test_el_historial_tambien_se_numera(self):
        m = Message.from_dict({"role": "assistant", "estado": "respuesta", "contenido": f"Dato [{B}].",
                               "fuentes": [s.to_dict() for s in FUENTES]})
        self.assertEqual(m.text, "Dato [2].")


if __name__ == "__main__":
    unittest.main()
