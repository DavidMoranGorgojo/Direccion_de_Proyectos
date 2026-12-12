"""Regresiones del bloque 2: comportamiento interno del Agente 1.

Sin red ni LLM reales: el clúster Legio, el Agente 2 y el Backend se sustituyen por dobles.
Estos tests demuestran el comportamiento del código ante cada situación; no demuestran
la calidad de la inferencia real de Legio, que debe validarse aparte con el clúster.
"""
import json
import os
import unittest
from unittest.mock import MagicMock, Mock, patch

from Agents.agente1 import core
from Agents.agente1.cliente_cluster import (
    AutenticacionClusterError, ClienteClusterLegio, ErrorHTTPClusterError, FormatoRespuestaClusterError,
    RespuestaTruncadaClusterError, RespuestaVaciaClusterError, ServicioNoDisponibleClusterError,
    TimeoutClusterError, interpretar_respuesta_chat)
from Test.test_Agents.test_integracion_pr8_pr9 import agente

# Fragmento real del corpus (Agents/Agent_2/fixtures/bbdd_sintetica_chunks.json).
ID_CMP08 = "HTM240-CAT-001@1.0_p2_cat_001_07"
TEXTO_CMP08 = ("CMP-08 — Termostato electrónico.\n"
               "Función: regular apertura de paso hacia el radiador CMP-05 según temperatura y consigna TCU.\n"
               "Valores nominales: apertura inicial 92 °C ±2.\n"
               "Posibles modos de fallo: bloqueado cerrado (→sobrecalentamiento), bloqueado abierto\n"
               "(→temperatura baja persistente), fallo eléctrico de mando.\n"
               "DTC asociados: HTM-0103 (sin respuesta), HTM-0104 (bloqueado abierto).")
PREGUNTA_CMP08 = "¿Cuál es la temperatura nominal de apertura del termostato CMP-08 del ThermoDrive HTM-240?"
QUERY_CMP08 = json.dumps({"texto_busqueda": "temperatura nominal apertura termostato CMP-08",
                          "intencion": "especificacion",
                          "filtros": {"version": None, "componente": None, "tipo_documento": None, "codigos": []}})


def evidencia_cmp08(**meta):
    return {"chunk_id": ID_CMP08, "texto": TEXTO_CMP08, "estado_documento": "vigente",
            "metadata": {"documento": "HTM240-CAT-001", "seccion": "CMP-08", "pagina": 2, "version": "1.0",
                         "versiones": ["V1.0", "V1.1", "V2.0"], "obsoleto": False, "vigente_para": [], **meta}}


def a2_cmp08(query):
    return {"estado": "suficiente", "evidencias": [evidencia_cmp08()]}


def respuesta_http(cuerpo):
    contexto = MagicMock()
    contexto.__enter__.return_value.read.return_value = json.dumps(cuerpo).encode()
    return contexto


def agente_cluster(*respuestas, timeout_s=20):
    cluster = MagicMock()
    cluster.modelo_rapido, cluster.modelo_potente, cluster.base_url = "rapido", "potente", "http://localhost:4000/v1"
    cluster.consultar.side_effect = list(respuestas)
    with patch.object(core, "OpenAI", None):
        obj = core.Agente1(conversacion_id="c-b2", timeout_s=timeout_s, cliente_cluster=cluster)
    return obj, cluster


class Bloque2Base(unittest.TestCase):
    def setUp(self):
        parche = patch.object(core, "registrar_turno_auditoria")
        parche.start()
        self.addCleanup(parche.stop)


# --------------------------------------------------------------------------- 2.1 y 2.2
class RespuestasLegio(unittest.TestCase):
    """Interpretación común de la respuesta (SDK y HTTP nativo)."""

    def test_content_vacio_con_razonamiento_es_respuesta_vacia(self):
        datos = {"choices": [{"message": {"content": "", "reasoning_content": "pienso..."}, "finish_reason": "stop"}]}
        with self.assertRaises(RespuestaVaciaClusterError) as ctx:
            interpretar_respuesta_chat(datos)
        self.assertTrue(ctx.exception.con_razonamiento)

    def test_finish_reason_length_es_truncada_aunque_haya_texto(self):
        datos = {"choices": [{"message": {"content": '{"texto_busqueda": "ter'}, "finish_reason": "length"}],
                 "usage": {"completion_tokens": 512}}
        with self.assertRaises(RespuestaTruncadaClusterError) as ctx:
            interpretar_respuesta_chat(datos)
        self.assertEqual(ctx.exception.parcial, '{"texto_busqueda": "ter')
        self.assertEqual(ctx.exception.uso["completion_tokens"], 512)

    def test_content_como_lista_de_partes(self):
        datos = {"choices": [{"message": {"content": [{"type": "text", "text": "Hola "}, {"type": "text", "text": "mundo"}]},
                              "finish_reason": "stop"}]}
        self.assertEqual(interpretar_respuesta_chat(datos), "Hola mundo")

    def test_formatos_inesperados(self):
        for datos in (None, {}, {"choices": []}, {"choices": [{}]}, {"choices": ["x"]}):
            with self.subTest(datos=datos), self.assertRaises(FormatoRespuestaClusterError):
                interpretar_respuesta_chat(datos)

    @patch("Agents.agente1.cliente_cluster.OpenAI", None)
    @patch("urllib.request.urlopen")
    def test_http_nativo_codigos_http_tipados(self, urlopen):
        import urllib.error
        casos = [(503, ServicioNoDisponibleClusterError, True), (429, ServicioNoDisponibleClusterError, True),
                 (400, ErrorHTTPClusterError, False), (404, ErrorHTTPClusterError, False),
                 (401, AutenticacionClusterError, False)]
        cliente = ClienteClusterLegio(api_key="clave-de-prueba")
        for codigo, clase, transitorio in casos:
            with self.subTest(codigo=codigo):
                urlopen.side_effect = urllib.error.HTTPError("http://x", codigo, "err", {}, None)
                with self.assertRaises(clase) as ctx:
                    cliente.consultar([{"role": "user", "content": "x"}])
                self.assertEqual(ctx.exception.transitorio, transitorio)

    @patch("Agents.agente1.cliente_cluster.OpenAI", None)
    @patch("urllib.request.urlopen")
    def test_http_nativo_cuerpo_no_json(self, urlopen):
        contexto = MagicMock()
        contexto.__enter__.return_value.read.return_value = b"<html>error</html>"
        urlopen.return_value = contexto
        with self.assertRaises(FormatoRespuestaClusterError):
            ClienteClusterLegio(api_key="clave-de-prueba").consultar([{"role": "user", "content": "x"}])

    @patch("Agents.agente1.cliente_cluster.OpenAI", None)
    @patch("urllib.request.urlopen")
    def test_http_nativo_respuesta_vacia_no_devuelve_cadena_vacia(self, urlopen):
        urlopen.return_value = respuesta_http({"choices": [{"message": {"content": ""}, "finish_reason": "stop"}]})
        with self.assertRaises(RespuestaVaciaClusterError):
            ClienteClusterLegio(api_key="clave-de-prueba").consultar([{"role": "user", "content": "x"}])

    def test_sdk_vacio_no_repite_la_peticion_por_http(self):
        cliente = ClienteClusterLegio(api_key="clave-de-prueba")
        sdk = Mock()
        resp = Mock()
        resp.model_dump.return_value = {"choices": [{"message": {"content": None, "reasoning_content": "..."},
                                                     "finish_reason": "length"}]}
        sdk.chat.completions.create.return_value = resp
        cliente._sdk_client = sdk
        with patch("urllib.request.urlopen") as urlopen, self.assertRaises(RespuestaTruncadaClusterError):
            cliente.consultar([{"role": "user", "content": "x"}], rol="potente")
        urlopen.assert_not_called()
        sdk.chat.completions.create.assert_called_once()

    def test_sdk_error_con_status_code_se_tipifica(self):
        cliente = ClienteClusterLegio(api_key="clave-de-prueba")
        error = Exception("Service Unavailable")
        error.status_code = 503
        cliente._sdk_client = Mock()
        cliente._sdk_client.chat.completions.create.side_effect = error
        with patch("urllib.request.urlopen") as urlopen, self.assertRaises(ServicioNoDisponibleClusterError):
            cliente.consultar([{"role": "user", "content": "x"}])
        urlopen.assert_not_called()

    @patch("Agents.agente1.cliente_cluster.OpenAI", None)
    @patch("urllib.request.urlopen")
    def test_max_tokens_no_supera_el_limite_autorizado(self, urlopen):
        urlopen.return_value = respuesta_http({"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]})
        ClienteClusterLegio(api_key="clave-de-prueba").consultar([{"role": "user", "content": "x"}], max_tokens=4096)
        self.assertEqual(json.loads(urlopen.call_args.args[0].data)["max_tokens"], 512)


# --------------------------------------------------------------------------- 2.3 y 2.4
class ReintentosAcotados(Bloque2Base):
    def test_respuesta_vacia_del_potente_reintenta_una_vez_con_rapido(self):
        obj, cluster = agente_cluster(RespuestaVaciaClusterError("vacía", con_razonamiento=True),
                                      f"La apertura inicial del termostato CMP-08 es 92 °C ± 2 °C [{ID_CMP08}].")
        res = core.redactar_respuesta_con_verificacion(PREGUNTA_CMP08, [evidencia_cmp08()], obj)
        self.assertEqual(res["estado"], "respuesta")
        roles = [c.kwargs["rol"] for c in cluster.consultar.call_args_list]
        self.assertEqual(roles, ["potente", "rapido"])
        self.assertEqual(obj.reintentos_llm, 1)

    def test_fallos_no_transitorios_no_se_reintentan(self):
        for error in (AutenticacionClusterError("401"), TimeoutClusterError("t"), ErrorHTTPClusterError("400", 400),
                      FormatoRespuestaClusterError("x")):
            with self.subTest(error=type(error).__name__):
                obj, cluster = agente_cluster(error, "no se usa")
                res = core.redactar_respuesta_con_verificacion(PREGUNTA_CMP08, [evidencia_cmp08()], obj)
                self.assertEqual(res["estado"], "error")
                self.assertEqual(cluster.consultar.call_count, 1)
                self.assertEqual(res["diagnostico_llm"]["tipo"], error.tipo)

    def test_como_mucho_un_reintento(self):
        obj, cluster = agente_cluster(ServicioNoDisponibleClusterError("503", 503),
                                      ServicioNoDisponibleClusterError("503", 503), "no se usa")
        res = core.redactar_respuesta_con_verificacion(PREGUNTA_CMP08, [evidencia_cmp08()], obj)
        self.assertEqual(res["estado"], "error")
        self.assertEqual(cluster.consultar.call_count, 2)
        self.assertEqual(res["codigo_error"], "modelo_no_disponible")

    def test_sin_presupuesto_suficiente_no_se_reintenta(self):
        obj, cluster = agente_cluster(RespuestaVaciaClusterError("vacía"), "no se usa", timeout_s=2)
        core.redactar_respuesta_con_verificacion(PREGUNTA_CMP08, [evidencia_cmp08()], obj)
        self.assertEqual(cluster.consultar.call_count, 1)

    def test_timeout_del_redactor_se_informa_como_tiempo_agotado(self):
        obj, _ = agente_cluster(QUERY_CMP08, TimeoutClusterError("t"))
        res = core.consultar_asistente(PREGUNTA_CMP08, obj, a2_cmp08)
        self.assertEqual(res["estado"], "error")
        self.assertEqual(res["codigo_error"], "tiempo_agotado")
        self.assertEqual(res["fuentes"], [])

    def test_error_de_clasificacion_diferencia_la_causa(self):
        obj, _ = agente_cluster(AutenticacionClusterError("401"))
        res = obj.procesar_consulta(PREGUNTA_CMP08)
        self.assertEqual(res["estado"], "error")
        self.assertEqual(res["codigo_error"], "modelo_no_disponible")
        self.assertEqual(res["diagnostico_llm"]["tipo"], "autenticacion")
        self.assertIn("clave", res["mensaje"])

    def test_recuperacion_del_agente2_no_consume_presupuesto_del_redactor(self):
        reloj = [1000.0]
        obj, cluster = agente_cluster(QUERY_CMP08, f"Apertura inicial 92 °C ±2 [{ID_CMP08}].", timeout_s=10)

        def a2_lento(query):
            reloj[0] += 30          # recuperación de 30 s (CPU, reranker)
            return a2_cmp08(query)

        with patch.object(core.time, "monotonic", side_effect=lambda: reloj[0]):
            res = core.consultar_asistente(PREGUNTA_CMP08, obj, a2_lento)
        self.assertEqual(res["estado"], "respuesta")
        self.assertEqual(cluster.consultar.call_count, 2)
        self.assertGreater(cluster.consultar.call_args_list[1].kwargs["timeout_s"], 9)

    def test_clasificacion_rapido_y_redaccion_potente(self):
        obj, cluster = agente_cluster(QUERY_CMP08, f"Apertura inicial 92 °C ±2 [{ID_CMP08}].")
        core.consultar_asistente(PREGUNTA_CMP08, obj, a2_cmp08)
        self.assertEqual([c.kwargs["rol"] for c in cluster.consultar.call_args_list], ["rapido", "potente"])


# --------------------------------------------------------------------------- 2.5
class VerificadorEquivalencias(unittest.TestCase):
    def setUp(self):
        self.ev = [evidencia_cmp08()]

    def aceptado(self, texto):
        return core.verificar_respaldo_extractivo(texto, self.ev)

    def test_equivalencias_de_unidades_y_parafrasis_fieles(self):
        for texto in (f"92 C +/-2 [{ID_CMP08}]",
                      f"La temperatura nominal de apertura es 92 °C ± 2 °C [{ID_CMP08}].",
                      f"Temperatura nominal de apertura de 92 grados Celsius, con una tolerancia de dos grados [{ID_CMP08}].",
                      f"El termostato CMP-08 abre inicialmente a 92 ºC ±2 [{ID_CMP08}]."):
            with self.subTest(texto=texto):
                self.assertTrue(self.aceptado(texto))

    def test_cifras_codigos_y_negaciones_incorrectas_se_rechazan(self):
        for texto in (f"La temperatura nominal de apertura es 93 °C ± 2 °C [{ID_CMP08}].",
                      f"La temperatura nominal de apertura es 92 °C ± 3 °C [{ID_CMP08}].",
                      f"El termostato CMP-09 abre a 92 °C ±2 [{ID_CMP08}].",
                      f"El termostato no abre a 92 °C ±2 [{ID_CMP08}].",
                      f"Apertura inicial 92 °C ±2 [c_inventado].",
                      f"Apertura inicial 92 °C ±2. Sustituir cada 60.000 km [{ID_CMP08}].",
                      f"Apertura inicial 92 °C ±2 [{ID_CMP08}]. Se recomienda revisar la bomba."):
            with self.subTest(texto=texto):
                self.assertFalse(self.aceptado(texto))

    def test_afirmacion_sin_evidencia_aunque_cite_un_id_real(self):
        self.assertFalse(self.aceptado(f"La presión máxima del circuito es de 2,5 bar [{ID_CMP08}]."))

    def test_sintesis_de_varias_evidencias(self):
        otra = {"chunk_id": "HTM240-MAN-001@1.1_p5_man_001_03", "texto": "Valores de servicio del termostato CMP-08: apertura completa a 102 °C.",
                "metadata": {"documento": "HTM240-MAN-001", "seccion": "5.2", "pagina": 5, "versiones": ["V1.1"], "obsoleto": False}}
        texto = (f"El termostato CMP-08 inicia la apertura a 92 °C ±2 y abre completamente a 102 °C "
                 f"[{ID_CMP08}, {otra['chunk_id']}].")
        self.assertTrue(core.verificar_respaldo_extractivo(texto, self.ev + [otra]))
        # Citar una fuente que no aporta nada a la frase sigue siendo un error.
        ajena = {**otra, "texto": "La versión aplicable es V1.1."}
        self.assertFalse(core.verificar_respaldo_extractivo(
            f"Apertura inicial 92 °C ±2 [{ID_CMP08}, {otra['chunk_id']}].", self.ev + [ajena]))

    def test_referencia_a_la_fuente_con_metadatos_reales(self):
        self.assertTrue(self.aceptado(
            f"Apertura inicial 92 °C ±2 [{ID_CMP08}].\nFuente: HTM240-CAT-001, sección CMP-08, página 2 [{ID_CMP08}]."))
        self.assertFalse(self.aceptado(
            f"Apertura inicial 92 °C ±2 [{ID_CMP08}].\nFuente: HTM240-CAT-001, página 7 [{ID_CMP08}]."))

    def test_dato_no_indicado_no_cuenta_como_afirmacion(self):
        texto = f"Apertura inicial 92 °C ±2 [{ID_CMP08}]. La apertura completa no está indicada en la documentación."
        self.assertTrue(self.aceptado(texto))
        self.assertFalse(self.aceptado("El dato no está indicado en la documentación."))

    def test_respuesta_cmp08_parafraseada_llega_al_tecnico(self):
        obj = agente(f"La temperatura nominal de apertura del termostato CMP-08 es 92 °C ± 2 °C [{ID_CMP08}].")
        res = core.redactar_respuesta_con_verificacion(PREGUNTA_CMP08, self.ev, obj)
        self.assertEqual(res["estado"], "respuesta")
        self.assertIn("92 °C ± 2 °C", res["texto"])
        self.assertEqual(res["reintentos"], 0)


# --------------------------------------------------------------------------- 2.6
class Citas(Bloque2Base):
    def test_fuentes_corresponden_a_fragmentos_recuperados(self):
        obj = agente(QUERY_CMP08, f"Apertura inicial 92 °C ±2 [{ID_CMP08}].")
        res = core.consultar_asistente(PREGUNTA_CMP08, obj, a2_cmp08)
        self.assertEqual(res["estado"], "respuesta")
        self.assertEqual(res["fuentes"], [{"chunk_id": ID_CMP08, "documento": "HTM240-CAT-001", "seccion": "CMP-08",
                                           "pagina": 2, "versiones": ["V1.0", "V1.1", "V2.0"], "obsoleto": False}])

    def test_edicion_del_documento_no_se_presenta_como_version_del_vehiculo(self):
        ev = evidencia_cmp08()
        del ev["metadata"]["versiones"]
        obj = agente(QUERY_CMP08, f"Apertura inicial 92 °C ±2 [{ID_CMP08}].")
        res = core.consultar_asistente(PREGUNTA_CMP08, obj, lambda q: {"estado": "suficiente", "evidencias": [ev]})
        self.assertEqual(res["fuentes"][0]["versiones"], [])

    def test_prompt_del_redactor_lleva_documento_seccion_y_pagina(self):
        obj = agente(f"Apertura inicial 92 °C ±2 [{ID_CMP08}].")
        core.redactar_respuesta_con_verificacion(PREGUNTA_CMP08, [evidencia_cmp08()], obj)
        contenido = obj._consultar_llm.call_args.args[0][1]["content"]
        self.assertIn(f"EVIDENCIA [{ID_CMP08}] (Doc: HTM240-CAT-001, Sección: CMP-08, Pág: 2)", contenido)
        self.assertNotIn("Fuentes consultadas", obj._consultar_llm.call_args.args[0][0]["content"])


# --------------------------------------------------------------------------- 2.7
class SaludosYCapacidades(Bloque2Base):
    def test_saludos_y_capacidades_sin_llm_ni_busqueda(self):
        casos = {"Hola, buenos días": "saludo", "¿Qué puedes hacer?": "capacidades", "Hola, ¿qué puedes hacer?": "capacidades",
                 "Muchas gracias": "gracias", "Adiós": "despedida", "buenas tardes!": "saludo"}
        for texto, clase in casos.items():
            with self.subTest(texto=texto):
                obj = agente()
                a2 = Mock()
                res = core.consultar_asistente(texto, obj, a2)
                self.assertEqual(res["estado"], "aclaracion")
                self.assertEqual(res["texto"], core.RESPUESTAS_SOCIALES[clase])
                self.assertEqual(res["fuentes"], [])
                obj._consultar_llm.assert_not_called()
                a2.assert_not_called()

    def test_saludo_con_consulta_tecnica_sigue_siendo_consulta(self):
        self.assertIsNone(core.detectar_conversacional("Hola, ¿a qué temperatura abre el termostato CMP-08?"))
        self.assertIsNone(core.detectar_conversacional("Holanda"))

    def test_temas_ajenos_siguen_fuera_de_ambito(self):
        self.assertEqual(core.consultar_asistente("receta de paella", agente("INVALIDA"))["estado"], "fuera_de_ambito")

    def test_saludo_no_altera_una_aclaracion_pendiente(self):
        obj = agente("¿De qué componente?", QUERY_CMP08, f"Apertura inicial 92 °C ±2 [{ID_CMP08}].")
        core.consultar_asistente("temperatura de apertura", obj, a2_cmp08)
        core.consultar_asistente("Gracias", obj, a2_cmp08)
        self.assertTrue(obj.consulta_pendiente)
        self.assertEqual(core.consultar_asistente("del termostato CMP-08", obj, a2_cmp08)["estado"], "respuesta")


# --------------------------------------------------------------------------- 2.8
class MemoriaConversacional(Bloque2Base):
    def test_pregunta_de_seguimiento_conserva_el_contexto(self):
        respuesta_1 = f"La temperatura nominal de apertura es 92 °C [{ID_CMP08}]."
        obj = agente(QUERY_CMP08, respuesta_1, QUERY_CMP08, f"La tolerancia es ±2 [{ID_CMP08}].")
        self.assertEqual(core.consultar_asistente(PREGUNTA_CMP08, obj, a2_cmp08)["estado"], "respuesta")
        res = core.consultar_asistente("¿Y cuál es su tolerancia?", obj, a2_cmp08)
        self.assertEqual(res["estado"], "respuesta")
        mensajes = obj._consultar_llm.call_args_list[2].args[0]
        contenidos = [m["content"] for m in mensajes]
        self.assertIn(PREGUNTA_CMP08, contenidos)
        self.assertIn(respuesta_1, contenidos)
        self.assertIn("seguimiento", mensajes[0]["content"])
        self.assertEqual(contenidos[-1], "¿Y cuál es su tolerancia?")

    def test_memoria_restaurada_desde_backend_no_se_borra_y_se_lee_una_vez(self):
        backend = Mock()
        backend.obtener_historial.return_value = [{"role": "user", "contenido": PREGUNTA_CMP08},
                                                  {"role": "assistant", "contenido": "Apertura inicial 92 °C ±2."}]
        obj = agente(QUERY_CMP08, f"La tolerancia es ±2 [{ID_CMP08}].", QUERY_CMP08, f"Apertura inicial 92 °C ±2 [{ID_CMP08}].")
        obj.cliente_backend = backend
        core.consultar_asistente("¿Y su tolerancia?", obj, a2_cmp08)
        contenidos = [m["content"] for m in obj._consultar_llm.call_args_list[0].args[0]]
        self.assertIn(PREGUNTA_CMP08, contenidos)
        core.consultar_asistente("¿Y la apertura?", obj, a2_cmp08)
        backend.obtener_historial.assert_called_once()

    def test_conversaciones_distintas_no_comparten_memoria(self):
        a = agente(QUERY_CMP08, f"Apertura inicial 92 °C ±2 [{ID_CMP08}].")
        b = agente("INVALIDA")
        b.conversacion_id = "c-otra"
        core.consultar_asistente(PREGUNTA_CMP08, a, a2_cmp08)
        core.consultar_asistente("receta de paella", b)
        self.assertNotIn(PREGUNTA_CMP08, json.dumps(b._consultar_llm.call_args.args[0], ensure_ascii=False))

    def test_cambio_de_tema_explicito_olvida_la_conversacion(self):
        obj = agente(QUERY_CMP08, f"Apertura inicial 92 °C ±2 [{ID_CMP08}].", "INVALIDA")
        core.consultar_asistente(PREGUNTA_CMP08, obj, a2_cmp08)
        core.consultar_asistente("Nueva consulta: receta de paella", obj)
        self.assertNotIn(PREGUNTA_CMP08, json.dumps(obj._consultar_llm.call_args.args[0], ensure_ascii=False))

    def test_turno_fallido_no_entra_en_la_memoria(self):
        obj = agente(QUERY_CMP08, f"Apertura inicial 92 °C ±2 [{ID_CMP08}].", None)
        core.consultar_asistente(PREGUNTA_CMP08, obj, a2_cmp08)
        antes = list(obj.historial)
        self.assertEqual(core.consultar_asistente("pregunta que falla", obj, a2_cmp08)["estado"], "error")
        self.assertEqual(obj.historial, antes)

    def test_respuestas_largas_se_recortan_en_memoria(self):
        obj = agente()
        obj.recordar_intercambio("pregunta", "x" * 5000)
        self.assertLessEqual(len(obj.historial[-1]["content"]), core.MAX_CARACTERES_MEMORIA + 4)


# --------------------------------------------------------------------------- 2.9
class AclaracionesSucesivas(Bloque2Base):
    def test_datos_aportados_en_varios_turnos_se_acumulan(self):
        obj = agente("¿De qué componente?", "¿Qué dato necesitas del termostato?", QUERY_CMP08,
                     f"Apertura inicial 92 °C ±2 [{ID_CMP08}].")
        core.consultar_asistente("temperatura", obj, a2_cmp08)
        core.consultar_asistente("el termostato CMP-08", obj, a2_cmp08)
        self.assertEqual(core.consultar_asistente("la de apertura", obj, a2_cmp08)["estado"], "respuesta")
        contenidos = [m["content"] for m in obj._consultar_llm.call_args_list[2].args[0]]
        for dato in ("temperatura", "el termostato CMP-08", "¿De qué componente?", "¿Qué dato necesitas del termostato?"):
            self.assertIn(dato, contenidos)

    def test_respuesta_de_version_en_frase_reutiliza_la_consulta(self):
        recibidas = []

        def a2(q):
            recibidas.append(q)
            if len(recibidas) == 1:
                return {"estado": "ambiguo", "evidencias": [], "campo_ambiguo": "version"}
            return {"estado": "suficiente", "evidencias": [evidencia_cmp08()]}

        obj = agente(QUERY_CMP08, f"Apertura inicial 92 °C ±2 [{ID_CMP08}].")
        self.assertEqual(core.consultar_asistente(PREGUNTA_CMP08, obj, a2)["estado"], "aclaracion")
        self.assertEqual(core.consultar_asistente("Es para la versión V1.1 del vehículo", obj, a2)["estado"], "respuesta")
        self.assertEqual(recibidas[1]["filtros"]["version"], "V1.1")
        self.assertEqual(recibidas[1]["texto_busqueda"], recibidas[0]["texto_busqueda"])
        self.assertEqual(obj._consultar_llm.call_count, 2)   # la versión no pasa por el clasificador

    def test_tras_el_limite_la_conversacion_no_queda_bloqueada(self):
        obj = agente("¿Qué vehículo?", "¿Qué motor?", "¿Qué versión?", QUERY_CMP08, f"Apertura inicial 92 °C ±2 [{ID_CMP08}].")
        estados = [core.consultar_asistente("dato incompleto", obj)["estado"] for _ in range(3)]
        self.assertEqual(estados, ["aclaracion", "aclaracion", "sin_evidencia"])
        self.assertFalse(obj.consulta_pendiente)
        self.assertEqual(core.consultar_asistente(PREGUNTA_CMP08, obj, a2_cmp08)["estado"], "respuesta")
        self.assertNotIn("dato incompleto", json.dumps(obj._consultar_llm.call_args_list[3].args[0], ensure_ascii=False))


# --------------------------------------------------------------------------- 2.10
class ComponentesInexistentes(Bloque2Base):
    def test_cmp_inexistente_se_responde_sin_aclaracion(self):
        obj = agente()
        obj.proveedor_catalogo_componentes = lambda: {f"CMP-{n:02d}" for n in range(1, 27)}
        a2 = Mock()
        res = core.consultar_asistente("¿Cuál es la temperatura de apertura del CMP-999?", obj, a2)
        self.assertEqual(res["estado"], "sin_evidencia")
        self.assertIn("CMP-999", res["texto"])
        obj._consultar_llm.assert_not_called()
        a2.assert_not_called()

    def test_cmp_existente_sigue_el_flujo_normal(self):
        obj = agente(QUERY_CMP08, f"Apertura inicial 92 °C ±2 [{ID_CMP08}].")
        obj.proveedor_catalogo_componentes = lambda: {"CMP-08"}
        self.assertEqual(core.consultar_asistente(PREGUNTA_CMP08, obj, a2_cmp08)["estado"], "respuesta")

    def test_catalogo_no_disponible_no_bloquea(self):
        for proveedor in (Mock(side_effect=ConnectionError("caído")), lambda: None, lambda: set()):
            with self.subTest(proveedor=proveedor):
                obj = agente(QUERY_CMP08, f"Apertura inicial 92 °C ±2 [{ID_CMP08}].")
                obj.proveedor_catalogo_componentes = proveedor
                self.assertEqual(core.consultar_asistente(PREGUNTA_CMP08, obj, a2_cmp08)["estado"], "respuesta")


class ServicioCatalogo(unittest.TestCase):
    def test_service_lee_el_catalogo_una_vez_y_tolera_fallos(self):
        try:
            from Agents import service
        except ImportError as exc:
            self.skipTest(f"service no importable: {exc}")
        self.addCleanup(service._catalogo_componentes.update, codigos=None, leido=0.0, fallo=None)
        service._catalogo_componentes.update(codigos=None, leido=0.0, fallo=None)
        cliente = Mock()
        cliente.get_catalogo.return_value = {"contenido": [{"codigo": "CMP-08", "nombre": "Termostato"}]}
        with patch("Agents.Agent_2.src.clients.backend.BackendAPIClient", return_value=cliente):
            self.assertEqual(service.codigos_componentes_catalogo(), {"CMP-08"})
            self.assertEqual(service.codigos_componentes_catalogo(), {"CMP-08"})
        cliente.get_catalogo.assert_called_once_with("componentes")
        # Backend caído: devuelve None y no vuelve a intentarlo en cada consulta.
        service._catalogo_componentes.update(codigos=None, leido=0.0, fallo=None)
        with patch("Agents.Agent_2.src.clients.backend.BackendAPIClient", side_effect=RuntimeError("sin backend")) as clase:
            self.assertIsNone(service.codigos_componentes_catalogo())
            self.assertIsNone(service.codigos_componentes_catalogo())
        self.assertEqual(clase.call_count, 1)


if __name__ == "__main__":
    unittest.main()
