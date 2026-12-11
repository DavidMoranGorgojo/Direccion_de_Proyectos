"""«Tengo tres testigos encendidos» → repregunta → «el de batería…»: la búsqueda del segundo turno
perdía lo de los tres testigos y no traía el apartado que manda detener el vehículo."""
import json
import unittest

from Test.test_Agents.test_integracion_pr8_pr9 import agente


def consulta(texto):
    return json.dumps({"texto_busqueda": texto, "intencion": "diagnostico",
                       "filtros": {"version": None, "componente": None, "tipo_documento": None, "codigos": []}})


class BusquedaTrasRepregunta(unittest.TestCase):
    def setUp(self):
        self.obj = agente()
        self.obj.cliente_cluster = None
        self.salidas = []
        self.obj._consultar_llm = lambda *a, **k: self.salidas.pop(0)

    def preguntar(self, texto, salida):
        self.salidas.append(salida)
        res = self.obj.procesar_consulta(texto)
        if res["estado"] == "aclaracion":
            self.obj.pedir_aclaracion(texto, res["mensaje"])
        return res

    def busqueda(self, res):
        return res["query_json"]["texto_busqueda"]

    def test_la_respuesta_a_una_repregunta_arrastra_lo_que_se_dijo(self):
        self.preguntar("Tengo tres testigos encendidos a la vez", "¿Qué testigos son?")
        res = self.preguntar("el de batería y el de avería general", consulta("testigos batería avería general"))
        self.assertIn("tres testigos encendidos", self.busqueda(res))
        self.assertIn("avería general", self.busqueda(res))

    def test_sin_repregunta_no_se_arrastra_nada(self):
        self.preguntar("¿Cada cuánto se cambia el refrigerante?", consulta("intervalo refrigerante"))
        res = self.preguntar("¿Cómo pruebo el electroventilador?", consulta("prueba electroventilador"))
        self.assertEqual(self.busqueda(res), "prueba electroventilador")



class RepreguntaDelEjemplo(unittest.TestCase):
    """El modelo copiaba la pregunta del ejemplo del prompt («¿De qué zona o componente viene el
    ruido…?») ante consultas que no hablaban de ningún ruido, como tres testigos encendidos."""
    EJEMPLO = "¿De qué zona o componente viene el ruido, o hay algún testigo encendido?"

    def repregunta(self, texto):
        obj = agente()
        obj.cliente_cluster = None
        obj._consultar_llm = lambda *a, **k: self.EJEMPLO
        return obj.procesar_consulta(texto)["mensaje"]

    def test_sin_ruido_no_se_pregunta_por_el_ruido(self):
        self.assertNotIn("ruido", self.repregunta("Tengo tres testigos encendidos a la vez"))

    def test_si_habla_de_un_ruido_se_mantiene(self):
        for texto in ("Hace un ruido raro", "Suena algo debajo del capó"):
            with self.subTest(texto=texto):
                self.assertEqual(self.repregunta(texto), self.EJEMPLO)


if __name__ == "__main__":
    unittest.main()
