"""Cobertura sin alucinaciones: búsqueda amplia, verificador con juez y sin respaldo copiado."""
import json
import unittest
from unittest.mock import patch

from Agents import service
from Agents.agente1 import core
from Test.test_Agents.test_integracion_pr8_pr9 import agente


def ev(cid="HTM240-DTC-001@1.0_a", texto="El código HTM-0142 en V2.0 indica fallo del sensor CMP-18.",
       documento="HTM240-DTC-001", versiones=("V1.0", "V1.1", "V2.0")):
    return {"chunk_id": cid, "texto": texto, "estado_documento": "vigente",
            "metadata": {"documento": documento, "seccion": "s", "pagina": 1, "versiones": list(versiones)}}


class Guion:
    """Agente cuyo redactor y juez contestan lo que se les indica."""

    def __init__(self, borradores, veredictos):
        self.obj = agente()
        self.obj.juez = True
        self.borradores, self.veredictos, self.al_juez = list(borradores), list(veredictos), []
        self.obj._consultar_llm = lambda mensajes, *a, **k: self.borradores.pop(0)
        self.obj._consultar_cluster = self.juzgar

    def juzgar(self, mensajes, rol, deadline):
        self.al_juez.append((rol, mensajes[-1]["content"]))
        return self.veredictos.pop(0)


APROBADO = json.dumps({"no_respaldadas": []})
RECHAZADA = json.dumps({"no_respaldadas": [1]})


class VerificadorConJuez(unittest.TestCase):
    def responder(self, borradores, veredictos, evidencias, pregunta="¿Qué indica HTM-0142?"):
        guion = Guion(borradores, veredictos)
        return core.redactar_respuesta_con_verificacion(pregunta, evidencias, guion.obj), guion

    def test_una_parafrasis_aprobada_por_el_juez_se_entrega(self):
        texto = "Ese código señala una avería en el CMP-18 [HTM240-DTC-001@1.0_a]."
        res, guion = self.responder([texto], [APROBADO], [ev()])
        self.assertEqual((res["estado"], res["texto"]), ("respuesta", texto))
        self.assertEqual(guion.al_juez[0][0], "rapido")

    def test_los_datos_del_tecnico_pueden_repetirse(self):
        res, _ = self.responder(
            ["Los 5,5 A medidos están fuera del rango de 3-5 A en V1.0 [HTM240-BOL-002@1.0_a]."], [APROBADO],
            [ev("HTM240-BOL-002@1.0_a", "El rango nominal es de 3-5 A a 12V.", "HTM240-BOL-002")],
            "En un V1.0 medimos 5.5 A, ¿es correcto?")
        self.assertEqual(res["estado"], "respuesta")

    def test_una_cifra_inventada_se_rechaza_aunque_el_juez_apruebe(self):
        texto = "El sensor CMP-18 trabaja a 90 bar [HTM240-DTC-001@1.0_a]."
        res, _ = self.responder([texto, texto], [APROBADO, APROBADO], [ev()])
        self.assertEqual(res["estado"], "error_verificacion")

    def test_lo_que_rechaza_el_juez_se_indica_al_reintentar_y_no_se_entrega(self):
        texto = "El HTM-0142 no es un fallo del CMP-18 [HTM240-DTC-001@1.0_a]."
        res, guion = self.responder([texto, texto], [RECHAZADA] * 4, [ev()])
        self.assertEqual(res["estado"], "error_verificacion")
        self.assertEqual([rol for rol, _ in guion.al_juez], ["rapido", "potente"] * 2)

    def test_si_el_juez_no_contesta_bien_no_se_entrega(self):
        texto = "Fallo del sensor CMP-18 [HTM240-DTC-001@1.0_a]."
        for veredicto in (None, "vale", "{}", '{"no_respaldadas": "ninguna"}'):
            with self.subTest(veredicto=veredicto):
                res, _ = self.responder([texto, texto], [veredicto] * 4, [ev()])
                self.assertEqual(res["estado"], "error_verificacion")


class SinAlegarSilencioSobreLaParada(unittest.TestCase):
    """Con tres testigos se contestó «no se indica una condición de parada inmediata» y el documento
    mandaba parar, en un apartado que no se había recuperado. Esa frase no se puede comprobar y
    suena a permiso para seguir: se quita y se entrega el resto."""
    responder = VerificadorConJuez.responder
    CITA = " [HTM240-DTC-001@1.0_a]."
    BASE = "Con tres testigos activos se exige un diagnóstico completo según HTM240-PRC-012"
    EVIDENCIAS = [ev(texto="Con tres testigos activos se exige un diagnóstico completo según HTM240-PRC-012. "
                           "Con TES-04 y TES-08 no siempre se exige detención inmediata.")]

    def entregar(self, frase):
        res, _ = self.responder([self.BASE + self.CITA + "\n\n" + frase + self.CITA], [APROBADO],
                                self.EVIDENCIAS, "tres testigos, TES-04 y TES-08")
        self.assertEqual(res["estado"], "respuesta")
        self.assertIn("diagnóstico completo", res["texto"])
        return res["texto"]

    def test_se_quita_la_frase_y_se_entrega_el_resto(self):
        for frase in ("No se indica en la documentación una condición de parada inmediata para esta combinación",
                      "La documentación no especifica que haya que detener el vehículo",
                      "No hay ninguna condición de parada para esta combinación",
                      "Una parada inmediata no se menciona en la documentación"):
            with self.subTest(frase=frase):
                texto = self.entregar(frase)
                self.assertNotIn("parada", texto)
                self.assertNotIn("detener", texto)

    def test_se_conserva_lo_que_el_fragmento_dice_sobre_detenerse(self):
        frase = "Con TES-04 y TES-08 no siempre se exige detención inmediata"
        self.assertIn(frase, self.entregar(frase))

    def test_no_obstante_no_borra_una_orden_de_parada(self):
        frase = "Pulse la parada; no obstante, el manual indica que la batería debe desconectarse [A1]."
        self.assertEqual(core._sin_silencio_sobre_parada(frase), frase)

    def test_si_solo_quedaba_esa_frase_es_sin_evidencia_y_no_fallo_del_modelo(self):
        res, _ = self.responder(["No se indica la parada de emergencia en la documentación" + self.CITA],
                                [], self.EVIDENCIAS, "tres testigos")
        self.assertEqual(res["estado"], "sin_evidencia")


class HuecosDelVerificador(unittest.TestCase):
    """Formas en que una frase sin respaldo llegaba al técnico."""
    PREGUNTA = "par de apriete y batería"

    def comprobar(self, texto, evidencia, **meta):
        e = ev("A1", evidencia)
        e["metadata"].update(meta)
        vistas = []
        ok = core.verificar_respaldo_extractivo(texto, [e], self.PREGUNTA, vistas)
        return ok, " | ".join(frase for frase, _ in vistas)

    def test_una_orden_pegada_a_no_indicado_se_somete_al_juez(self):
        for frase, orden in (
                ("No indicado en la documentación el sentido de giro; apague el motor de inmediato", "apague el motor"),
                ("Apague el motor, pero no indicado en la documentación el sentido de giro", "Apague el motor"),
                ("Verifique la versión del vehículo y desconecte la batería antes de tocar el sistema",
                 "desconecte la batería")):
            with self.subTest(frase=frase):
                _, al_juez = self.comprobar(f"{frase}. El par es 25 N·m [A1].", "Par: 25 N·m.")
                self.assertIn(orden, al_juez)

    def test_declarar_una_ausencia_o_pedir_la_version_sigue_sin_juzgarse(self):
        for frase in ("No indicado en la documentación cada cuánto debe sustituirse",
                      "No se indica en la documentación el intervalo de sustitución ni el par de apriete",
                      "Confirme la versión de su vehículo para aplicar el criterio correcto"):
            with self.subTest(frase=frase):
                ok, al_juez = self.comprobar(f"El par es 25 N·m [A1]. {frase}.", "Par: 25 N·m.")
                self.assertTrue(ok)
                self.assertNotIn(frase[:20], al_juez)

    def test_no_se_dispensa_lo_que_el_fragmento_no_dispensa(self):
        evidencia = "Desconecte siempre la batería antes de cualquier intervención."
        for frase in ("No es necesario desconectar la batería", "No hace falta desconectar la batería",
                      "Se puede intervenir sin necesidad de desconectar la batería"):
            with self.subTest(frase=frase):
                self.assertFalse(self.comprobar(f"{frase} [A1].", evidencia)[0])

    def test_si_el_fragmento_dispensa_se_acepta(self):
        self.assertTrue(self.comprobar("No es necesario purgar el circuito [A1].",
                                       "Tras esta intervención no es necesario purgar el circuito.")[0])

    def test_no_es_necesariamente_no_es_una_dispensa(self):
        self.assertTrue(self.comprobar("No es necesariamente una avería, puede ser normal en frío [A1].",
                                       "Con temperatura baja la calefacción puede tardar; es normal en frío.")[0])

    def test_el_numero_de_pagina_no_respalda_un_valor(self):
        self.assertFalse(self.comprobar("El par de apriete es 47 N·m [A1].", "Par de apriete: 25 N·m.", pagina=47)[0])
        self.assertTrue(self.comprobar("Figura en la página 47: par de 25 N·m [A1].", "Par de apriete: 25 N·m.",
                                       pagina=47)[0])

class SegundaOpinionDelJuez(unittest.TestCase):
    """El modelo rápido rechazaba conclusiones correctas («Hay avería» tras comparar con el rango).
    Lo que rechaza se revisa con el potente; solo se descarta lo que rechazan los dos."""
    responder = VerificadorConJuez.responder
    TEXTO = ("El rango nominal es de 3-5 A [HTM240-DTC-001@1.0_a]. "
             "Los 5,5 A medidos lo superan, así que hay avería [HTM240-DTC-001@1.0_a].")
    EVIDENCIAS = [ev(texto="El rango nominal de la bomba es de 3-5 A. Fuera de rango indica avería.")]
    PREGUNTA = "Mido 5,5 A en la bomba, ¿es correcto?"

    def test_lo_rechazado_por_el_rapido_y_aprobado_por_el_potente_se_entrega(self):
        res, guion = self.responder([self.TEXTO], [json.dumps({"no_respaldadas": [2]}), APROBADO],
                                    self.EVIDENCIAS, self.PREGUNTA)
        self.assertEqual(res["estado"], "respuesta")
        self.assertEqual([rol for rol, _ in guion.al_juez], ["rapido", "potente"])

    def test_si_el_rapido_aprueba_no_se_consulta_al_potente(self):
        res, guion = self.responder([self.TEXTO], [APROBADO], self.EVIDENCIAS, self.PREGUNTA)
        self.assertEqual(res["estado"], "respuesta")
        self.assertEqual([rol for rol, _ in guion.al_juez], ["rapido"])

    def test_solo_se_descarta_lo_que_rechazan_los_dos(self):
        uno, dos = json.dumps({"no_respaldadas": [1, 2]}), json.dumps({"no_respaldadas": [2]})
        res, guion = self.responder([self.TEXTO, self.TEXTO], [uno, dos, uno, dos], self.EVIDENCIAS, self.PREGUNTA)
        self.assertEqual(res["estado"], "error_verificacion")
        self.assertEqual(len(guion.al_juez), 4)

    def test_al_reintentar_solo_se_senalan_las_frases_que_rechazan_los_dos(self):
        uno, dos = json.dumps({"no_respaldadas": [1, 2]}), json.dumps({"no_respaldadas": [2]})
        vistos = []
        guion = Guion([], [uno, dos, APROBADO])
        borradores = [self.TEXTO, self.TEXTO]
        guion.obj._consultar_llm = lambda m, *a, **k: vistos.append(m[-1]["content"]) or borradores.pop(0)
        res = core.redactar_respuesta_con_verificacion(self.PREGUNTA, self.EVIDENCIAS, guion.obj)
        self.assertEqual(res["estado"], "respuesta")
        self.assertIn("hay avería", vistos[1])
        self.assertNotIn("Frase sin respaldo (corrígela o elimínala): El rango nominal", vistos[1])

    def test_si_el_rapido_no_da_veredicto_decide_el_potente(self):
        res, guion = self.responder([self.TEXTO], ["no sé", APROBADO], self.EVIDENCIAS, self.PREGUNTA)
        self.assertEqual(res["estado"], "respuesta")
        self.assertEqual([rol for rol, _ in guion.al_juez], ["rapido", "potente"])

    def test_citas_seguidas_cuentan_juntas(self):
        otra = ev("HTM240-BOL-003@1.0_a", "En V2.0 la presión se fusiona en el CMP-18.", "HTM240-BOL-003")
        res, _ = self.responder(["HTM-0142 y presión fusionada en CMP-18 [HTM240-DTC-001@1.0_a] [HTM240-BOL-003@1.0_a]."],
                                [APROBADO], [ev(), otra])
        self.assertEqual(res["estado"], "respuesta")

    def test_decir_que_la_documentacion_no_lo_indica_no_se_rechaza(self):
        res, _ = self.responder(
            ["Fallo del sensor CMP-18 [HTM240-DTC-001@1.0_a]. La documentación no indica un precio [HTM240-DTC-001@1.0_a]."],
            [APROBADO], [ev()])
        self.assertEqual(res["estado"], "respuesta")

    def test_sin_datos_es_sin_evidencia(self):
        res, _ = self.responder(["SIN_DATOS"], [], [ev()])
        self.assertEqual(res["estado"], "sin_evidencia")
        self.assertIn("SIN_DATOS", core.PROMPT_REDACTOR_TECNICO)


class Resolucion(unittest.TestCase):
    def resolver(self, pregunta, evidencias, version=None):
        guion = Guion(["SIN_DATOS"], [])
        vistos = []
        guion.obj._consultar_llm = lambda m, *a, **k: vistos.append(m[-1]["content"]) or "SIN_DATOS"
        res = core.resolver_evidencias(pregunta, {"estado": "suficiente", "evidencias": evidencias},
                                       guion.obj, version=version)
        return res, (vistos[0] if vistos else "")

    def test_un_boletin_que_habla_de_otra_version_llega_al_redactor(self):
        boletin = ev("HTM240-BOL-002@1.0_a", "En V1.0 se mantiene 3-5 A.", "HTM240-BOL-002", ("V1.1", "V2.0"))
        _, visto = self.resolver("bomba en V1.0", [ev(), boletin], "V1.0")
        self.assertIn("HTM240-BOL-002@1.0_a", visto)
        self.assertIn("V1.1, V2.0", visto)

    def test_distintas_ediciones_no_piden_aclaracion_al_redactor_con_juez(self):
        a = ev(versiones=("V1.0",)); a["metadata"]["version"] = "1.0"
        b = ev("HTM240-MAN-001@2.0_a", "Otro texto.", "HTM240-MAN-001", ("V2.0",)); b["metadata"]["version"] = "2.0"
        res, visto = self.resolver("bomba auxiliar", [a, b])
        self.assertNotEqual(res["estado"], "aclaracion")
        self.assertTrue(visto)


class Busqueda(unittest.TestCase):
    def consultar(self, pregunta, version=None, codigos=(), respuestas=None):
        enviadas = []
        respuestas = respuestas or [{"estado": "sin_evidencia", "evidencias": []}] * 2
        cola = list(respuestas)
        query = {"trace_id": "t-1", "texto_busqueda": pregunta, "pregunta_original": pregunta,
                 "filtros": {"version": version, "componente": None, "tipo_documento": None, "codigos": list(codigos)},
                 "opciones": {"top_k": 12, "incluir_obsoletos": True}}
        with patch.object(service, "recuperar_evidencias", lambda q: enviadas.append(q) or cola.pop(0)):
            res = service.consultar_agente2_real(query)
        return enviadas, res

    def test_no_filtra_por_codigos_ni_componentes_inferidos(self):
        enviadas, _ = self.consultar("avería HTM-0142", codigos=["HTM-0142"])
        self.assertEqual(enviadas[0]["filtros"]["codigos"], [])
        self.assertEqual(enviadas[0]["opciones"]["inferir_filtros"], ["version"])
        self.assertEqual(len(enviadas), 1)

    def test_con_version_suma_los_boletines_sin_filtro_de_version(self):
        principal = {"estado": "suficiente", "evidencias": [ev("a")]}
        boletines = {"estado": "suficiente", "evidencias": [ev("a"), ev("b", documento="HTM240-BOL-002")]}
        enviadas, res = self.consultar("bomba en V1.0", "V1.0", respuestas=[principal, boletines])
        self.assertIsNone(enviadas[1]["filtros"]["version"])
        self.assertEqual(enviadas[1]["filtros"]["tipo_documento"], "boletin")
        self.assertEqual([e["chunk_id"] for e in res["evidencias"]], ["a", "b"])

    def test_si_se_habla_de_testigos_se_traen_los_criterios_de_parada(self):
        principal = {"estado": "suficiente", "evidencias": [ev("a")]}
        criterios = {"estado": "suficiente", "evidencias": [ev("a"), ev("parar", documento="HTM240-ADV-001")]}
        enviadas, res = self.consultar("tengo encendidos tres testigos", respuestas=[principal, criterios])
        self.assertIn("detener el vehículo", enviadas[1]["texto_busqueda"])
        self.assertEqual([e["chunk_id"] for e in res["evidencias"]], ["a", "parar"])

    def test_la_version_de_un_documento_no_es_la_del_vehiculo(self):
        enviadas, _ = self.consultar("¿Qué fija HTM240-PRC-003 versión 1.0?", "V1.0")
        self.assertIsNone(enviadas[0]["filtros"]["version"])
        self.assertEqual(enviadas[0]["opciones"]["inferir_filtros"], [])
        self.assertEqual(len(enviadas), 1)

    def test_las_ambiguedades_del_indice_las_resuelve_el_redactor(self):
        for campo in ("componente", "version"):
            _, res = self.consultar("bomba", respuestas=[{"estado": "ambiguo", "campo_ambiguo": campo,
                                                          "evidencias": [ev()]}])
            self.assertEqual((res["estado"], res.get("campo_ambiguo")), ("suficiente", None))


class Despliegue(unittest.TestCase):
    def test_el_servicio_no_copia_fragmentos_si_no_se_pide(self):
        self.assertFalse(service.FALLBACK_EXTRACTIVO)

    def test_doce_fragmentos(self):
        self.assertEqual(core.FRAGMENTOS_POR_CONSULTA, 12)


class RechazosDeRespuestasCorrectas(unittest.TestCase):
    responder = VerificadorConJuez.responder

    """Observadas con el clúster: respuestas correctas que se descartaban."""

    CITA = "[HTM240-BOL-002@1.0_a]"
    EVIDENCIA = ("HTM240-BOL-002@1.0_a", "El rango nominal es de 3-5 A a 12V.", "HTM240-BOL-002")

    def test_rango_escrito_con_guion_tipografico(self):
        res, _ = self.responder([f"El rango de la bomba CMP‑02 es de 3‑5 A {self.CITA}."], [APROBADO],
                                [ev(self.EVIDENCIA[0], "La bomba CMP-02 tiene un rango de 3-5 A.", self.EVIDENCIA[2])])
        self.assertEqual(res["estado"], "respuesta")

    def test_pedir_un_dato_al_tecnico_no_necesita_cita(self):
        res, _ = self.responder(
            [f"El rango es de 3-5 A {self.CITA}. Confirme la versión del vehículo para aplicar el rango."],
            [APROBADO], [ev(*self.EVIDENCIA)])
        self.assertEqual(res["estado"], "respuesta")

    def test_una_peticion_con_datos_sin_cita_se_rechaza(self):
        texto = f"El rango es de 3-5 A {self.CITA}. Indique si la presión supera 90 bar."
        res, _ = self.responder([texto, texto], [APROBADO, APROBADO], [ev(*self.EVIDENCIA)])
        self.assertEqual(res["estado"], "error_verificacion")


class AvisoDeSustituido(unittest.TestCase):
    responder = VerificadorConJuez.responder

    def test_citar_documentacion_sustituida_se_avisa(self):
        vieja = ev("HTM240-MNT-001@1.0_a", "El refrigerante se cambia cada 80.000 km.", "HTM240-MNT-001")
        vieja["estado_documento"] = "sustituido"
        res, _ = self.responder(["La versión sustituida indicaba 80.000 km [HTM240-MNT-001@1.0_a]."],
                                [APROBADO], [vieja, ev()])
        self.assertTrue(res["texto"].startswith("AVISO"))
        res, _ = self.responder(["Fallo del sensor CMP-18 [HTM240-DTC-001@1.0_a]."], [APROBADO], [vieja, ev()])
        self.assertFalse(res["texto"].startswith("AVISO"))


if __name__ == "__main__":
    unittest.main()
