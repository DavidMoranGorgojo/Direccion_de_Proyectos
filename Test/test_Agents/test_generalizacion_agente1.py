"""Fallos hallados con preguntas nuevas: «no indicado» rechazado y razonamiento mostrado al técnico."""
import unittest

from Agents.agente1 import core
from Test.test_Agents.test_integracion_pr8_pr9 import agente, evidencia

class DatoQueNoEstaEnLaDocumentacion(unittest.TestCase):
    def test_declarar_que_no_esta_indicado_no_es_un_fallo_de_verificacion(self):
        obj = agente("El par de apriete no está indicado en la documentación [E1].")
        res = core.redactar_respuesta_con_verificacion("¿Qué par de apriete lleva?", [evidencia()], obj)
        self.assertEqual(res["estado"], "sin_evidencia")
        self.assertEqual(res["texto"], "No indicado en la documentación disponible.")
        self.assertEqual(res["fuentes"], [])

    def test_las_cifras_que_ya_trae_la_pregunta_no_cambian_nada(self):
        obj = agente("El par de la válvula de cuatro vías no está indicado en la documentación [E1].")
        res = core.redactar_respuesta_con_verificacion("¿Qué par lleva la válvula de cuatro vías?", [evidencia()], obj)
        self.assertEqual(res["estado"], "sin_evidencia")


class SalidaDelClasificador(unittest.TestCase):
    def test_el_razonamiento_del_modelo_no_llega_al_tecnico(self):
        obj = agente("We need INCOMPLETA.\n\n¿En qué circuito está la fuga?")
        res = obj.procesar_consulta("no veo ninguna fuga")
        self.assertEqual(res["estado"], "aclaracion")
        self.assertEqual(res["mensaje"], "¿En qué circuito está la fuga?")

    def test_una_salida_que_no_es_pregunta_ni_json_busca_con_lo_que_dijo_el_tecnico(self):
        obj = agente("We need to ask for more details")
        obj.recordar_intercambio("El nivel de refrigerante está bajo", "Revise las fugas.")
        res = obj.procesar_consulta("no veo ninguna por fuera")
        self.assertEqual(res["estado"], "valida")
        busqueda = res["query_json"]["texto_busqueda"]
        self.assertIn("no veo ninguna por fuera", busqueda)
        self.assertIn("El nivel de refrigerante está bajo", busqueda)


if __name__ == "__main__":
    unittest.main()
