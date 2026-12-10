"""El clasificador está escrito para el HTM-240, no para un taller genérico."""
import json
import re
import unittest

from Agents.agente1 import core


class PromptClasificador(unittest.TestCase):
    def test_no_invita_a_preguntar_por_el_vehiculo(self):
        prompt = core.SYSTEM_PROMPT_AGENTE1
        for ajeno in ("Golf", "motorización necesitas", "par de apriete de la culata"):
            self.assertNotIn(ajeno, prompt)
        self.assertIn("HTM-240", prompt)
        for version in ("V1.0", "V1.1", "V2.0"):
            self.assertIn(version, prompt)

    def test_los_ejemplos_cumplen_el_contrato(self):
        ejemplos = re.findall(r"Respuesta:\n(\{.*?\n\})", core.SYSTEM_PROMPT_AGENTE1, re.DOTALL)
        self.assertGreaterEqual(len(ejemplos), 2)
        for ejemplo in ejemplos:
            query = json.loads(ejemplo)
            query.update(trace_id="t-1", conversacion_id="c-1", pregunta_original="p",
                         opciones={"top_k": 3, "incluir_obsoletos": True})
            valido, error, _ = core.validar_esquema_query_json(query)
            self.assertTrue(valido, error)


if __name__ == "__main__":
    unittest.main()
