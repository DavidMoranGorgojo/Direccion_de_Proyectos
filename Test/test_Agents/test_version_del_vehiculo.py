"""La versión del vehículo solo puede salir de lo que ha dicho el técnico (puntos 1.3 y 1.5 de la PR #79)."""
import json
import unittest
from unittest.mock import patch

from Agents import service
from Test.test_Agents.test_integracion_pr8_pr9 import agente


def salida(texto, version=None):
    return json.dumps({"texto_busqueda": texto, "intencion": "otro",
                       "filtros": {"version": version, "componente": None, "tipo_documento": None, "codigos": []}})


class VersionInventada(unittest.TestCase):
    def preguntar(self, obj, pregunta, version):
        obj.cliente_cluster = None
        obj._consultar_llm = lambda *a, **k: salida(pregunta, version)
        return obj.procesar_consulta(pregunta)["query_json"]["filtros"]["version"]

    def test_se_descarta_la_que_nadie_ha_dicho(self):
        self.assertIsNone(self.preguntar(agente(), "¿Cuál es la presión del circuito del motor?", "V1.0"))

    def test_se_conserva_la_dicha_ahora(self):
        for pregunta in ("Corriente de la bomba en V1.1", "Corriente de la bomba en la versión 1.1"):
            with self.subTest(pregunta=pregunta):
                self.assertEqual(self.preguntar(agente(), pregunta, "V1.1"), "V1.1")

    def test_se_conserva_la_dicha_antes_en_la_conversacion(self):
        obj = agente()
        obj.recordar_intercambio("Es la versión V1.1", "De acuerdo.")
        self.assertEqual(self.preguntar(obj, "¿Y qué compruebo primero?", "V1.1"), "V1.1")


class VersionDeUnDocumento(unittest.TestCase):
    def test_nombrar_un_documento_sin_prefijo_no_filtra_por_version_de_vehiculo(self):
        enviadas = []
        query = {"texto_busqueda": "PRC-003 v1.0 bomba", "pregunta_original": "¿Qué dice el PRC-003 v1.0?",
                 "filtros": {"version": "V1.0", "componente": None, "tipo_documento": None, "codigos": []}}
        with patch.object(service, "recuperar_evidencias",
                          lambda q: enviadas.append(q) or {"estado": "suficiente", "evidencias": []}):
            service.consultar_agente2_real(query)
        self.assertIsNone(enviadas[0]["filtros"]["version"])
        self.assertEqual(enviadas[0]["opciones"]["inferir_filtros"], [])


if __name__ == "__main__":
    unittest.main()
