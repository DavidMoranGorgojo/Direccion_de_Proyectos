"""El respaldo extractivo prioriza el fragmento que contiene los códigos citados en la pregunta."""
import unittest

from Agents.agente1 import core

ARQUITECTURA = (
    "2. Arquitectura funcional\n"
    "El sistema se organiza en tres circuitos térmicos independientes pero interconectables:\n"
    "• CIR-01 — Circuito térmico del motor de combustión: refrigera el bloque motor.\n"
    "• CIR-02 — Circuito térmico de la batería de alta tensión: mantiene el pack en su ventana óptima.\n"
    "• CIR-03 — Circuito de refrigeración de la electrónica de potencia: protege el inversor.\n"
    "La TCU supervisa el sistema térmico completo y la función de cada componente."
)
FICHA_CMP04 = (
    "CMP-04 — Valvula distribuidora de refrigerante de 4 vias\n"
    "• Función: Redirigir flujo entre circuitos segun modo de operacion\n"
    "• Circuito / ubicación funcional: Interconexión entre circuitos"
)


def ev(cid, texto):
    return {"chunk_id": cid, "texto": texto,
            "metadata": {"documento": cid.split("@")[0], "pagina": 1, "version": "1.0", "obsoleto": False}}


class RespaldoExtractivoConCodigos(unittest.TestCase):
    def test_gana_la_ficha_del_codigo_citado_aunque_otro_fragmento_solape_mas_palabras(self):
        evidencias = [ev("MAN-001@2.0_arq", ARQUITECTURA), ev("CAT-001@1.0_cmp04", FICHA_CMP04)]
        texto = core.redaccion_extractiva(
            "¿Qué componente es el CMP-04 y qué función desempeña en el sistema térmico?", evidencias)
        self.assertIn("[CAT-001@1.0_cmp04]", texto)
        self.assertNotIn("MAN-001@2.0_arq", texto)
        self.assertTrue(core.verificar_respaldo_extractivo(texto, evidencias))

    def test_sin_codigos_en_la_pregunta_se_mantiene_el_criterio_de_palabras(self):
        evidencias = [ev("MAN-001@2.0_arq", ARQUITECTURA), ev("CAT-001@1.0_cmp04", FICHA_CMP04)]
        texto = core.redaccion_extractiva("¿Cuántos circuitos térmicos independientes tiene el sistema?", evidencias)
        self.assertIn("[MAN-001@2.0_arq]", texto)

    def test_codigo_no_presente_en_ningun_fragmento_no_cambia_el_resultado(self):
        evidencias = [ev("MAN-001@2.0_arq", ARQUITECTURA)]
        texto = core.redaccion_extractiva("¿Qué función tiene el CMP-99 en el sistema térmico?", evidencias)
        self.assertIn("[MAN-001@2.0_arq]", texto)


if __name__ == "__main__":
    unittest.main()
