"""El redactor recibe suficientes fragmentos: con 3, el documento correcto se quedaba fuera."""
import json
import unittest
from pathlib import Path

from Agents.agente1 import core
from Test.test_Agents.test_integracion_pr8_pr9 import agente

RAIZ = Path(__file__).resolve().parents[2]


class FragmentosPedidos(unittest.TestCase):
    def test_pide_doce_aunque_el_modelo_proponga_otra_cosa(self):
        for opciones in (None, {"top_k": 3, "incluir_obsoletos": True}):
            with self.subTest(opciones=opciones):
                salida = {"texto_busqueda": "bomba CMP-02", "intencion": "diagnostico",
                          "filtros": {"version": None, "componente": None, "tipo_documento": None, "codigos": []}}
                if opciones:
                    salida["opciones"] = opciones
                res = agente(json.dumps(salida)).procesar_consulta("bomba CMP-02 no gira")
                self.assertEqual(res["query_json"]["opciones"]["top_k"], 12)


class UmbralDelReranker(unittest.TestCase):
    """El despliegue no descarta por puntuación: fichas exactas puntuaban 0,097 y se perdían."""

    def test_la_imagen_y_el_arranque_lo_configuran(self):
        definicion = (RAIZ / "Agents/apptainer/agentes.def").read_text(encoding="utf-8")
        self.assertIn('export AGENT2_RERANK_THRESHOLD="${AGENT2_RERANK_THRESHOLD:-0.0}"', definicion)
        arranque = (RAIZ / "apptainer/start-all.sh").read_text(encoding="utf-8")
        self.assertRegex(arranque, r'AGENT_VARS="[^"]*AGENT2_RERANK_THRESHOLD')


if __name__ == "__main__":
    unittest.main()
