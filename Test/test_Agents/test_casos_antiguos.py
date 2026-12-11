"""Un caso antiguo siempre se presenta como tal."""
import unittest

from Agents.agente1 import core
from Test.test_Agents.test_integracion_pr8_pr9 import agente, evidencia

NORMA = "HTM240-DTC-001@1.0_3"
CASO = "HTM240-HIS-001@1.0_7"


class CasosAntiguos(unittest.TestCase):
    def test_frase_apoyada_solo_en_un_caso_lo_dice(self):
        texto = (f"El código indica fallo del PTC. [{NORMA}]\n"
                 f"- La causa fue un relé soldado. [{CASO}]")
        self.assertEqual(core._marcar_casos_antiguos(texto),
                         f"El código indica fallo del PTC. [{NORMA}]\n"
                         f"- En un caso anterior: La causa fue un relé soldado. [{CASO}]")

    def test_la_palabra_caso_no_basta_para_darlo_por_avisado(self):
        for frase in ("En casos de colmatación severa se activan dos testigos.",
                      "En el caso de que persista, sustituya el módulo.",
                      "En un caso de colmatación se activa el testigo."):
            with self.subTest(frase=frase):
                self.assertEqual(core._marcar_casos_antiguos(f"{frase} [{CASO}]"),
                                 f"En un caso anterior: {frase} [{CASO}]")

    def test_en_la_misma_linea_solo_se_marca_la_frase_del_caso(self):
        texto = f"Revise el relé [{NORMA}]. La causa fue un relé soldado [{CASO}]."
        self.assertEqual(core._marcar_casos_antiguos(texto),
                         f"Revise el relé [{NORMA}]. En un caso anterior: La causa fue un relé soldado [{CASO}].")

    def test_no_se_toca_lo_ya_dicho_ni_lo_que_apoya_una_norma(self):
        for texto in (f"Un caso anterior halló una microfisura. [{CASO}]",
                      f"HTM-CASO-021 halló una microfisura. [{CASO}]",
                      f"En casos anteriores tardó 22 minutos. [{CASO}]",
                      f"Otro caso diagnosticó una fuga interna. [{CASO}]",
                      f"La causa es un relé abierto. [{NORMA}, {CASO}]",
                      f"La causa es un relé abierto. [{NORMA}]"):
            with self.subTest(texto=texto):
                self.assertEqual(core._marcar_casos_antiguos(texto), texto)

    def test_la_respuesta_entregada_sale_marcada(self):
        res = core.redactar_respuesta_con_verificacion(
            "culata", [evidencia(CASO)], agente(f"Valor de prueba: 20 Nm. [{CASO}]"))
        self.assertEqual(res["estado"], "respuesta")
        self.assertEqual(res["texto"], f"En un caso anterior: Valor de prueba: 20 Nm. [{CASO}]")


if __name__ == "__main__":
    unittest.main()
