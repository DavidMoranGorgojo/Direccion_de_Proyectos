"""Las citas largas agotaban los 512 tokens y el modelo rápido a veces no contestaba."""
import time
import unittest
from unittest.mock import Mock

from Agents.agente1 import core
from Agents.agente1.cliente_cluster import RespuestaVaciaClusterError
from Test.test_Agents.test_precision import Guion, APROBADO, ev
from Test.test_Agents.test_integracion_pr8_pr9 import agente

ID = "HTM240-DTC-001@1.0_a"
ID2 = "HTM240-BOL-003@1.0_b"


class AliasDeCita(unittest.TestCase):
    def test_el_redactor_cita_con_alias_y_se_entrega_el_identificador(self):
        guion = Guion([], [APROBADO])
        vistos = []
        guion.obj._consultar_llm = lambda m, *a, **k: vistos.append(m[-1]["content"]) or \
            "Fallo del sensor CMP-18 [E1]. El sensor CMP-18 falla [E1, E2]."
        otra = ev(ID2, "El sensor CMP-18 falla en V2.0.", "HTM240-BOL-003")
        res = core.redactar_respuesta_con_verificacion("¿Qué indica HTM-0142?", [ev(), otra], guion.obj)
        self.assertIn("Cita como [E1]", vistos[0])
        self.assertIn("Cita como [E2]", vistos[0])
        self.assertEqual(res["estado"], "respuesta")
        self.assertEqual(res["texto"], f"Fallo del sensor CMP-18 [{ID}]. El sensor CMP-18 falla [{ID}, {ID2}].")
        self.assertEqual(res["fuentes"], [ID, ID2])

    def test_un_alias_que_no_existe_es_una_cita_falsa(self):
        guion = Guion(["Fallo del CMP-18 [E7].", "Fallo del CMP-18 [E7]."], [])
        res = core.redactar_respuesta_con_verificacion("¿Qué indica?", [ev()], guion.obj)
        self.assertEqual(res["estado"], "error_verificacion")


class ReintentoDelRapido(unittest.TestCase):
    def test_si_el_rapido_contesta_vacio_reintenta_con_el_potente(self):
        obj = agente()
        obj.cliente_cluster = Mock()
        obj.cliente_cluster.consultar.side_effect = [RespuestaVaciaClusterError("solo razonamiento"), "INVALIDA"]
        salida = obj._consultar_cluster([{"role": "user", "content": "x"}], "rapido", time.monotonic() + 20)
        self.assertEqual(salida, "INVALIDA")
        self.assertEqual([c.kwargs["rol"] for c in obj.cliente_cluster.consultar.call_args_list], ["rapido", "potente"])


if __name__ == "__main__":
    unittest.main()
