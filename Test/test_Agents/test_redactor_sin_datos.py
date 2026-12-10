"""El redactor responde SIN_DATOS cuando la evidencia no contesta: sin reintento ni fallback."""
import unittest

from Agents.agente1 import core
from Test.test_Agents.test_integracion_pr8_pr9 import agente, evidencia


class RedactorSinDatos(unittest.TestCase):
    def test_sin_datos_termina_como_sin_evidencia_sin_reintentar(self):
        for salida in ("SIN_DATOS", "  sin_datos\n", "SIN_DATOS."):
            with self.subTest(salida=salida):
                obj = agente(salida)
                obj.fallback_extractivo = True
                res = core.redactar_respuesta_con_verificacion("culata", [evidencia()], obj)
                self.assertEqual(res["estado"], "sin_evidencia")
                self.assertEqual(res["fuentes"], [])
                self.assertEqual(res["reintentos"], 0)
                self.assertEqual(obj._consultar_llm.call_count, 1)

    def test_respuesta_con_dato_no_se_toma_por_sin_datos(self):
        obj = agente("Valor de prueba: 20 Nm. [c_1]")
        res = core.redactar_respuesta_con_verificacion("culata", [evidencia()], obj)
        self.assertEqual(res["estado"], "respuesta")

    def test_texto_que_solo_menciona_sin_datos_sigue_verificandose(self):
        obj = agente("SIN_DATOS para el torque. Valor de prueba: 20 Nm. [c_1]", "Valor de prueba: 20 Nm. [c_1]")
        res = core.redactar_respuesta_con_verificacion("culata", [evidencia()], obj)
        self.assertEqual(res["estado"], "respuesta")
        self.assertEqual(res["reintentos"], 1)


if __name__ == "__main__":
    unittest.main()
