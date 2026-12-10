"""La conversación completa (ventana limitada) llega al modelo; solo un reinicio explícito la olvida."""
import json
import unittest
import unittest.mock

from Agents.agente1 import core
from Test.test_Agents.test_integracion_pr8_pr9 import agente, consulta

Q1 = json.dumps(consulta(texto_busqueda="HTM-0142 significado"))
Q2 = json.dumps(consulta(texto_busqueda="circuito del CMP-04"))


def enviados(obj, n):
    """Mensajes (sin el system) que recibió el modelo en su llamada número n."""
    return obj._consultar_llm.call_args_list[n].args[0][1:]


def responder(obj, pregunta, **kw):
    res = obj.procesar_consulta(pregunta, **kw)
    # Lo que hace el servicio al terminar un turno que no es aclaración: cierra y recuerda.
    obj.finalizar_consulta()
    if res["estado"] == "valida":
        obj.recordar_intercambio(pregunta, "respuesta verificada")
    return res


class MemoriaDeConversacion(unittest.TestCase):
    def test_el_modelo_recibe_los_turnos_anteriores_tras_una_respuesta(self):
        obj = agente(Q1, Q2)
        responder(obj, "¿Qué significa el HTM-0142?")
        responder(obj, "¿Y en qué circuito está?")
        previos = [m["content"] for m in enviados(obj, 1)]
        self.assertIn("¿Qué significa el HTM-0142?", previos)
        self.assertEqual(previos[-1], "¿Y en qué circuito está?")
        self.assertEqual(enviados(obj, 1)[1]["role"], "assistant")

    def test_nueva_consulta_explicita_olvida_la_conversacion(self):
        obj = agente(Q1, Q2)
        responder(obj, "¿Qué significa el HTM-0142?")
        responder(obj, "Pregunta distinta", nueva_consulta=True)
        self.assertEqual([m["content"] for m in enviados(obj, 1)], ["Pregunta distinta"])

    def test_marcador_natural_olvida_la_conversacion(self):
        obj = agente(Q1, Q2)
        responder(obj, "¿Qué significa el HTM-0142?")
        responder(obj, "Gracias, ahora otra duda: ¿qué aceite lleva?")
        self.assertEqual(len(enviados(obj, 1)), 1)

    def test_reset_olvida_la_conversacion(self):
        obj = agente(Q1, Q2)
        responder(obj, "¿Qué significa el HTM-0142?")
        obj.reset()
        responder(obj, "otra")
        self.assertEqual(len(enviados(obj, 1)), 1)

    def test_la_ventana_esta_limitada(self):
        obj = agente(*[Q1] * 10)
        obj.max_turnos = 2
        for i in range(8):
            responder(obj, f"pregunta {i}")
        self.assertLessEqual(len(obj.historial), 4)
        self.assertEqual(obj.historial[-2]["content"], "pregunta 7")

    def test_dos_aclaraciones_sin_resolver_empiezan_de_cero(self):
        obj = agente("¿Qué vehículo?", "¿Qué motor?", "¿Qué versión?")
        for _ in range(3):
            core.consultar_asistente("respuesta incompleta", obj)
        self.assertEqual(obj.historial, [])

    def test_memoria_restaurada_del_backend_llega_al_modelo(self):
        obj = agente(Q2)
        backend = type("B", (), {"obtener_historial": lambda s, cid, limit=6: [
            {"role": "user", "contenido": "¿Qué significa el HTM-0142?"},
            {"role": "assistant", "contenido": "Precalentamiento no completado."}]})()
        obj.restaurar_memoria_desde_backend(backend)
        responder(obj, "¿Y en qué circuito está?")
        previos = [m["content"] for m in enviados(obj, 0)]
        self.assertEqual(previos[0], "¿Qué significa el HTM-0142?")


class VersionSueltaTrasUnaRespuesta(unittest.TestCase):
    def test_solo_la_version_repite_la_ultima_consulta_sin_llamar_al_modelo(self):
        obj = agente(Q1)  # una única respuesta: una segunda llamada al modelo fallaría
        responder(obj, "Tengo el código de avería HTM-0142")
        res = responder(obj, "Es la versión V1.1")
        self.assertEqual(res["estado"], "valida")
        self.assertEqual(res["query_json"]["filtros"]["version"], "V1.1")
        self.assertEqual(res["query_json"]["texto_busqueda"], "HTM-0142 significado")
        self.assertEqual(obj._consultar_llm.call_count, 1)

    def test_sin_consulta_previa_la_version_sola_va_al_modelo(self):
        obj = agente("¿Sobre qué componente?")
        res = responder(obj, "Es la versión V1.1")
        self.assertEqual(res["estado"], "aclaracion")
        self.assertEqual(obj._consultar_llm.call_count, 1)

    def test_tras_olvidar_la_conversacion_ya_no_hay_consulta_que_repetir(self):
        obj = agente(Q1, "¿Sobre qué componente?")
        responder(obj, "Tengo el código de avería HTM-0142")
        obj.reset()
        res = responder(obj, "Es la versión V1.1")
        self.assertEqual(res["estado"], "aclaracion")


class VentanaDeContexto(unittest.TestCase):
    def test_redactor_y_juez_ven_mas_que_los_dos_ultimos_intercambios(self):
        obj = agente()
        for i in range(6):
            obj.recordar_intercambio(f"pregunta {i}", f"respuesta {i}")
        bloque, del_tecnico = core._conversacion_previa(obj)
        self.assertIn("pregunta 0", bloque)
        self.assertIn("pregunta 0", del_tecnico)

    def test_una_respuesta_con_un_procedimiento_se_recuerda_entera(self):
        obj = agente()
        pasos = "Paso del procedimiento. " * 45 + "Par final del actuador."
        obj.recordar_intercambio("¿Cómo se sustituye?", pasos)
        self.assertEqual(obj.historial[-1]["content"], pasos)

    def test_tras_reiniciar_se_pide_al_backend_la_ventana_completa(self):
        pedido = {}
        backend = type("B", (), {"obtener_historial": lambda s, cid, limit=None: pedido.update(limit=limit) or []})()
        obj = agente()
        obj.restaurar_memoria_desde_backend(backend)
        self.assertEqual(pedido["limit"], obj.max_turnos * 2)

    def test_si_la_respuesta_no_se_verifica_se_conserva_lo_que_dijo_el_tecnico(self):
        obj = agente("¿De qué componente?", Q1)
        core.consultar_asistente("Se calienta", obj)
        evidencia = {"estado": "suficiente", "evidencias": [
            {"chunk_id": "MAN-001@2.0_01", "texto": "Texto.", "metadata": {"documento": "MAN-001", "pagina": 1}}]}
        fallo = {"estado": "error_verificacion", "texto": "No verificada.", "fuentes": []}
        with unittest.mock.patch.object(core, "resolver_evidencias", return_value=fallo):
            core.consultar_asistente("El motor", obj, lambda q: evidencia)
        del_tecnico = [m["content"] for m in obj.historial if m["role"] == "user"]
        self.assertEqual(del_tecnico, ["Se calienta", "El motor"])
        self.assertFalse(obj.consulta_pendiente)


if __name__ == "__main__":
    unittest.main()
