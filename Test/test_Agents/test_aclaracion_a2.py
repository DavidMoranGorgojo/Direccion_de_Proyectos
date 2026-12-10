"""La aclaración que sale de un estado «ambiguo» del Agente 2 enumera opciones del campo preguntado."""
import unittest

from Agents.agente1 import core
from Test.test_Agents.test_integracion_pr8_pr9 import agente, evidencia


def ev(cid, version, componente):
    e = evidencia(cid, version)
    e["metadata"]["componente"] = componente
    return e


class AclaracionAgente2(unittest.TestCase):
    def pedir(self, campo, evidencias):
        return core.resolver_evidencias("pregunta", {"estado": "ambiguo", "campo_ambiguo": campo,
                                                      "evidencias": evidencias}, agente())

    def test_ambiguedad_de_componente_lista_componentes_no_versiones(self):
        res = self.pedir("componente", [ev("c_1", "V1.0", "motor"), ev("c_2", "V1.1", "bateria")])
        self.assertEqual(res["estado"], "aclaracion")
        self.assertEqual(res["campo_aclaracion"], "componente")
        self.assertIn("(bateria, motor)", res["texto"])
        self.assertNotIn("V1.0", res["texto"])

    def test_ambiguedad_de_version_sigue_listando_versiones(self):
        res = self.pedir("version", [ev("c_1", "V1.0", "motor"), ev("c_2", "V2.0", "motor")])
        self.assertIn("(V1.0, V2.0)", res["texto"])

    def test_sin_componentes_informados_no_pone_parentesis(self):
        res = self.pedir("componente", [evidencia("c_1", "V1.0")])
        self.assertEqual(res["texto"], "¿Qué componente necesitas consultar?")


if __name__ == "__main__":
    unittest.main()
