"""Preguntas que nombran varias versiones (comparaciones): se responden, no se repregunta la versión."""
import json
import unittest
from unittest.mock import patch

from Agents.agente1 import core
from Test.test_Agents.test_integracion_pr8_pr9 import agente, consulta, evidencia

COMPARACION = "¿Qué potencia tiene el calentador PTC CMP-12 en un vehículo V1.0 frente a uno V2.0?"
QUERY = json.dumps(consulta(texto_busqueda="potencia calentador PTC CMP-12",
                            filtros={"version": "V1.0", "componente": None, "tipo_documento": None, "codigos": []}))


def dos_versiones():
    return [evidencia("c_1", "V1.0", texto="Potencia de 3 kW."),
            evidencia("c_2", "V2.0", texto="Potencia de 5 kW.")]


class VariasVersiones(unittest.TestCase):
    def test_consulta_con_dos_versiones_es_valida_sin_filtro_de_version(self):
        res = agente(QUERY).procesar_consulta(COMPARACION)
        self.assertEqual(res["estado"], "valida")
        filtros = res["query_json"]["filtros"]
        self.assertIsNone(filtros["version"])
        for v in ("V1.0", "V2.0"):
            self.assertIn(v, res["query_json"]["texto_busqueda"])

    def test_una_sola_version_sigue_filtrando(self):
        res = agente(QUERY).procesar_consulta("¿Qué potencia tiene el CMP-12 en V2.0?")
        self.assertEqual(res["query_json"]["filtros"]["version"], "V2.0")

    def test_evidencias_de_versiones_distintas_se_responden_si_se_nombraron(self):
        obj = agente("Potencia de 3 kW. [c_1]\nPotencia de 5 kW. [c_2]")
        res = core.resolver_evidencias(COMPARACION, {"estado": "suficiente", "evidencias": dos_versiones()}, obj)
        self.assertEqual(res["estado"], "respuesta")
        self.assertEqual(sorted(res["fuentes"]), ["c_1", "c_2"])

    def test_sin_versiones_en_la_pregunta_se_sigue_pidiendo_version(self):
        obj = agente()
        res = core.resolver_evidencias("¿Qué potencia tiene el CMP-12?",
                                       {"estado": "suficiente", "evidencias": dos_versiones()}, obj)
        self.assertEqual(res["estado"], "aclaracion")
        self.assertEqual(res["campo_aclaracion"], "version")
        obj._consultar_llm.assert_not_called()


if __name__ == "__main__":
    unittest.main()
