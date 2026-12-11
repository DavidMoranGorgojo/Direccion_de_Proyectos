"""El verificador no toma por dato lo que es formato (rutas de apartado, números de lista)
y el clasificador no falla por escribir «null» donde no hay códigos."""
import json
import unittest

from Agents.agente1 import core
from Test.test_Agents.test_integracion_pr8_pr9 import agente

EV = {"chunk_id": "c_1", "texto": "4.6 Calefacción insuficiente: comprobar el calentador PTC. HTM240-DIA-001.",
      "metadata": {"documento": "HTM240-DIA-001", "seccion": "4.6"}}


def respaldada(texto, pregunta="calefacción"):
    return core.verificar_respaldo_extractivo(texto, [EV], pregunta)


class FormatoQueNoEsDato(unittest.TestCase):
    def test_ruta_de_apartado_no_es_mayor_que(self):
        self.assertTrue(respaldada("Seguir HTM240-DIA-001 > 4.6 y comprobar el calentador PTC. [c_1]"))

    def test_numero_de_lista_suelto_no_es_una_afirmacion(self):
        self.assertTrue(respaldada("Comprobar el calentador PTC. [c_1] 1. [c_1]"))
        self.assertTrue(respaldada("Comprobar el calentador PTC. [c_1] 2. [c_1]"))

    def test_un_mayor_que_de_verdad_se_sigue_exigiendo(self):
        self.assertFalse(respaldada("Comprobar el calentador PTC si supera > 95 grados. [c_1]"))
        self.assertFalse(respaldada("Comprobar el calentador PTC si el apartado > 4.6 lo pide. [c_1]"))

    def test_una_cifra_ajena_se_sigue_rechazando(self):
        self.assertFalse(respaldada("Seguir HTM240-DIA-001 > 4.9 y comprobar el calentador PTC. [c_1]"))
        self.assertFalse(respaldada("Son 7. [c_1]"))


class CodigosNulos(unittest.TestCase):
    def test_codigos_null_es_ninguno(self):
        salida = json.dumps({"texto_busqueda": "purgado CIR-03", "intencion": "mantenimiento",
                             "filtros": {"version": None, "componente": None, "tipo_documento": None,
                                         "codigos": None}})
        res = agente(salida).procesar_consulta("Al acabar, ¿qué compruebo?")
        self.assertEqual(res["estado"], "valida", res)
        self.assertEqual(res["query_json"]["filtros"]["codigos"], [])


if __name__ == "__main__":
    unittest.main()
