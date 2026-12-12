"""La numeración de una lista no es una cifra que haya que respaldar con la evidencia."""
import unittest

from Agents.agente1 import core

PASOS = {"chunk_id": "DIA-001@1.1_41", "metadata": {"documento": "DIA-001"},
         "texto": "Comprobar el nivel de refrigerante.\nVerificar el funcionamiento del electroventilador."}


class RespaldoDeListasNumeradas(unittest.TestCase):
    def test_los_numeros_de_los_pasos_no_hacen_rechazar_la_respuesta(self):
        texto = ("7. Comprobar el nivel de refrigerante [DIA-001@1.1_41].\n"
                 "8. Verificar el funcionamiento del electroventilador [DIA-001@1.1_41].")
        self.assertTrue(core.verificar_respaldo_extractivo(texto, [PASOS]))

    def test_una_cifra_sin_respaldo_dentro_de_un_paso_se_sigue_rechazando(self):
        texto = "7. Comprobar el nivel de refrigerante cada 15 minutos [DIA-001@1.1_41]."
        self.assertFalse(core.verificar_respaldo_extractivo(texto, [PASOS]))


if __name__ == "__main__":
    unittest.main()
