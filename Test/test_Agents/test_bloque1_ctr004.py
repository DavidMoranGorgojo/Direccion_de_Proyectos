"""Batería de regresión integral del Bloque 1 (A1, A2 y contrato compartido CTR-004).

Cubre la evidencia real CMP-08 / ThermoDrive HTM-240 y las incidencias 1.1–1.8:
- 1.1 Incompatibilidad de vocabularios entre A1 y A2.
- 1.2 Extracción determinista de identificadores técnicos del corpus real.
- 1.3 Distinción entre modelo del sistema, versión de vehículo, versión documental, componente y procedimiento.
- 1.4 Tratamiento unificado de listas vacías, nulos y ausencia de filtros vs filtros inválidos.
- 1.5 Evitación de filtros innecesarios o inventados por el LLM.
- 1.6 Política predeterminada incluir_obsoletos=False y coherencia con vigente_para / ingesta.
- 1.7 Validación compartida CTR-004 entre A1 y A2.
- 1.8 Diagnóstico estructurado de errores e integración sin fallback destructivo.
"""

from __future__ import annotations

import json
import unittest
from unittest.mock import Mock, patch

from Agents import service as agents_service
from Agents.agente1 import core
from Agents.Agent_2.src.clients.backend import BackendAPIClient
from Agents.Agent_2.src.core import config
from Agents.Agent_2.src.models.ctr_004 import (
    INCLUIR_OBSOLETOS_DEFAULT,
    TOP_K_MAX,
    validate_ctr004_filters,
    validate_ctr004_options,
)
from Agents.Agent_2.src.services.filter_inference import infer_version
from Agents.Agent_2.src.services.pipeline import Agent2Pipeline
from Agents.Agent_2.src.testing.backend_simulator import BackendSimulator, SimulatedSession
from Agents.Agent_2.src.testing.local_index import load_chunks


PREGUNTA_CMP08 = (
    "¿Cuál es la temperatura nominal de apertura del termostato CMP-08 "
    "del ThermoDrive HTM-240?"
)


def _crear_agente(*respuestas) -> core.Agente1:
    with patch.object(core, "OpenAI", None):
        ag = core.Agente1(conversacion_id="c-bloque1", fallback_extractivo=True)
    ag._consultar_llm = Mock(side_effect=respuestas)
    return ag


def _crear_pipeline_real_simulado():
    chunks = load_chunks(config.DEFAULT_DATASET_PATH)
    sim = BackendSimulator(chunks)
    client = BackendAPIClient(
        base_url="http://backend.local",
        model_embeddings=sim.modelo_embeddings,
        session=SimulatedSession(sim),
        timeout=2,
    )
    pipe = Agent2Pipeline(
        backend_client=client,
        embedding_client=lambda t: sim.embed_query(f"query: {t}"),
        reranker_model=None,
        require_reranker=False,
    )
    return pipe, chunks


class TestBloque1CTR004(unittest.TestCase):
    def setUp(self):
        parche = patch.object(core, "registrar_turno_auditoria")
        self.auditoria = parche.start()
        self.addCleanup(parche.stop)

    # ------------------------------------------------------------------
    # Evidencia real end-to-end A1 -> A2: CMP-08 / ThermoDrive HTM-240
    # ------------------------------------------------------------------
    def test_e2e_cmp08_htm240_sanea_borrador_defectuoso_y_recupera_92c(self):
        """La pregunta real de CMP-08/HTM-240 produce un JSON compatible con A2 y recupera 92 °C ±2."""
        pipe, _ = _crear_pipeline_real_simulado()
        borrador_defectuoso = {
            "texto_busqueda": "temperatura nominal apertura termostato CMP-08 ThermoDrive HTM-240",
            "intencion": "especificacion",
            "filtros": {
                "version": "HTM-240",
                "componente": "termostato",
                "tipo_documento": "ficha_tecnica",
                "codigos": [],
            },
            "opciones": {
                "top_k": 3,
                "incluir_obsoletos": True,
            },
        }
        redaccion_ok = (
            "La temperatura nominal de apertura inicial del termostato CMP-08 es de 92 °C ±2 "
            "[HTM240-CAT-001@1.0_p2_cat_001_07]."
        )
        ag = _crear_agente(json.dumps(borrador_defectuoso), redaccion_ok)

        res_a1 = ag.procesar_consulta(PREGUNTA_CMP08)
        self.assertEqual(res_a1["estado"], "valida")
        qj = res_a1["query_json"]
        self.assertEqual(qj["texto_preprocesado"], qj["texto_busqueda"])
        self.assertIsNone(qj["filtros"]["version"])
        self.assertIsNone(qj["filtros"]["componente"])
        self.assertIsNone(qj["filtros"]["tipo_documento"])
        self.assertEqual(qj["filtros"]["codigos"], ["CMP-08"])
        self.assertFalse(qj["opciones"]["incluir_obsoletos"])
        self.assertIn("termostato", qj["texto_preprocesado"].lower())

        res_a2 = pipe.procesar_consulta(qj)
        self.assertEqual(res_a2["estado"], "suficiente")
        docs = {ev["metadatos"]["documento"] for ev in res_a2["resultados"]}
        self.assertIn("HTM240-CAT-001", docs)
        self.assertIn("HTM240-MAN-001", docs)
        textos = "\n".join(ev["texto"] for ev in res_a2["resultados"])
        self.assertIn("92 °C", textos)

        # Turno completo A1 -> A2 -> redactor
        ag_turno = _crear_agente(json.dumps(borrador_defectuoso), redaccion_ok)
        final = core.consultar_asistente(PREGUNTA_CMP08, ag_turno, agente2=pipe.procesar_consulta)
        self.assertEqual(final["estado"], "respuesta")
        self.assertIn("92 °C", final["texto"])
        self.assertTrue(final["fuentes"])

    # ------------------------------------------------------------------
    # 1.1 Incompatibilidad de vocabularios A1 <-> A2
    # ------------------------------------------------------------------
    def test_1_1_vocabulario_canonico_compartido_rechaza_y_normaliza(self):
        for comp_no_canonico in ("termostato", "culata", "encendido / inyección"):
            with self.subTest(invalido=comp_no_canonico):
                ok, err, _ = core.validar_esquema_query_json({
                    "texto_busqueda": "consulta tecnica",
                    "intencion": "especificacion",
                    "filtros": {"componente": comp_no_canonico},
                })
                self.assertFalse(ok)
                self.assertIn("componente", err)
                with self.assertRaises(ValueError):
                    validate_ctr004_filters({"componente": comp_no_canonico})

        for entrada, esperado in (
            ("motor", "motor"),
            ("bateria", "bateria"),
            ("batería", "bateria"),
            ("electrónica de potencia", "electronica_potencia"),
            ("electronica_potencia", "electronica_potencia"),
        ):
            with self.subTest(valido=entrada):
                ok, err, data = core.validar_esquema_query_json({
                    "texto_busqueda": "consulta tecnica",
                    "intencion": "especificacion",
                    "filtros": {"componente": entrada},
                })
                self.assertTrue(ok, msg=err)
                self.assertEqual(data["filtros"]["componente"], esperado)
                self.assertEqual(validate_ctr004_filters({"componente": entrada})["componente"], esperado)

    # ------------------------------------------------------------------
    # 1.2 Extracción determinista de identificadores técnicos
    # ------------------------------------------------------------------
    def test_1_2_extraccion_identificadores_corpus_real(self):
        casos = [
            (PREGUNTA_CMP08, ["CMP-08"]),
            ("Revisa cmp 17-b y CIR-01 con TES-01", ["CMP-17-B", "CIR-01", "TES-01"]),
            ("Consultar prc 003, BOL-002, HTM240-CAT-001 y htm240-man-001", ["PRC-003", "BOL-002", "HTM240-CAT-001", "HTM240-MAN-001"]),
            ("Fallo dtc-001 con htm 0103 y p0301 ref 123", ["DTC-001", "HTM-0103", "P0301", "REF-123"]),
            ("Nivel de refrigerante del día 15 en Clase C 2019 motor V6", []),
        ]
        for texto, esperados in casos:
            with self.subTest(texto=texto):
                prep = core.PreprocesadorAutomocion.procesar(texto)
                self.assertEqual(prep["codigos_detectados"], esperados)

    # ------------------------------------------------------------------
    # 1.3 Distinción modelo, versión vehículo, versión doc, componente, proc
    # ------------------------------------------------------------------
    def test_1_3_separacion_modelo_versiones_y_entidades(self):
        prep_modelo = core.PreprocesadorAutomocion.procesar(PREGUNTA_CMP08)
        self.assertEqual(prep_modelo["entidades"]["modelos_sistema"], ["HTM-240"])
        self.assertEqual(prep_modelo["entidades"]["componentes_id"], ["CMP-08"])
        self.assertEqual(prep_modelo["versiones_detectadas"], [])
        self.assertNotIn("HTM-240", prep_modelo["codigos_detectados"])

        prep_doc = core.PreprocesadorAutomocion.procesar(
            "Compara HTM240-PRC-003@1.0 y PRC-003 v1.0 para la versión 2.0 en circuito CIR-02"
        )
        self.assertEqual(prep_doc["entidades"]["versiones_documento"], ["1.0"])
        self.assertEqual(prep_doc["versiones_detectadas"], ["V2.0"])
        self.assertEqual(prep_doc["entidades"]["circuitos_id"], ["CIR-02"])
        self.assertIn("HTM240-PRC-003", prep_doc["entidades"]["procedimientos_id"])
        self.assertIn("PRC-003", prep_doc["entidades"]["procedimientos_id"])

        self.assertIsNone(infer_version("HTM240-PRC-003@1.0"))
        self.assertIsNone(infer_version("PRC-003 v1.0"))
        self.assertEqual(infer_version("PRC-003 v1.0 para vehículo V1.1"), "V1.1")

        # Si el LLM introduce una versión documental o código en filtros.version, A1 lo sanea
        ag = _crear_agente(json.dumps({
            "texto_busqueda": "HTM240-PRC-003 corriente bomba",
            "intencion": "procedimiento",
            "filtros": {"version": "1.0", "componente": "CMP-08", "tipo_documento": None, "codigos": ["HTM-240"]},
        }))
        res = ag.procesar_consulta("¿Qué indica HTM240-PRC-003@1.0 sobre CMP-08 en el ThermoDrive HTM-240?")
        self.assertEqual(res["estado"], "valida")
        self.assertIsNone(res["query_json"]["filtros"]["version"])
        self.assertIsNone(res["query_json"]["filtros"]["componente"])
        self.assertEqual(res["query_json"]["filtros"]["codigos"], ["HTM240-PRC-003", "CMP-08"])

    # ------------------------------------------------------------------
    # 1.4 Listas vacías y nulos vs filtros explícitos inválidos
    # ------------------------------------------------------------------
    def test_1_4_listas_vacias_unificadas_y_rechazo_invalidos(self):
        pipe, _ = _crear_pipeline_real_simulado()
        for query in (
            {"texto_busqueda": "termostato CMP-08", "intencion": "especificacion", "filtros": {"codigos": [], "tipo_documento": [], "version": None, "componente": None}},
            {"texto_preprocesado": "termostato CMP-08", "intencion": "especificacion", "filtros": {}},
        ):
            ok, err, validado = core.validar_esquema_query_json(query)
            self.assertTrue(ok, msg=err)
            res_a2 = pipe.procesar_consulta(validado)
            self.assertNotEqual(res_a2.get("codigo_error"), "entrada_invalida")

        for filtro_invalido in (
            {"codigos": [""]},
            {"codigos": ["HTM-240"]},
            {"tipo_documento": ""},
            {"tipo_documento": ["invalido"]},
            {"componente": "termostato"},
            {"version": "HTM-240"},
            {"version": "V9"},
        ):
            with self.subTest(filtro=filtro_invalido):
                ok, _, _ = core.validar_esquema_query_json({
                    "texto_busqueda": "consulta",
                    "intencion": "especificacion",
                    "filtros": filtro_invalido,
                })
                self.assertFalse(ok)
                res_a2 = pipe.procesar_consulta({
                    "texto_preprocesado": "consulta",
                    "filtros": filtro_invalido,
                })
                self.assertEqual(res_a2["estado"], "error")
                self.assertEqual(res_a2["codigo_error"], "entrada_invalida")

    # ------------------------------------------------------------------
    # 1.5 No inventar filtros ni destruir filtros explícitos válidos
    # ------------------------------------------------------------------
    def test_1_5_no_inventa_filtros_pero_respeta_explicitos(self):
        ag1 = _crear_agente(json.dumps({
            "texto_busqueda": "presion circuito primario",
            "intencion": "especificacion",
            "filtros": {"version": "V1.0", "componente": "refrigeracion", "tipo_documento": "manual", "codigos": []},
        }))
        res1 = ag1.procesar_consulta("¿Cuál es la presión del circuito primario?")
        self.assertEqual(res1["filtros"] if "filtros" in res1 else res1["query_json"]["filtros"], {
            "version": None, "componente": None, "tipo_documento": None, "codigos": [],
        })

        ag2 = _crear_agente(json.dumps({
            "texto_busqueda": "boletin corriente bateria V1.1 BOL-002",
            "intencion": "otro",
            "filtros": {"version": "V1.1", "componente": "bateria", "tipo_documento": "boletin", "codigos": []},
        }))
        res2 = ag2.procesar_consulta("Según el boletín BOL-002 de la batería en versión V1.1")
        self.assertEqual(res2["query_json"]["filtros"], {
            "version": "V1.1", "componente": "bateria", "tipo_documento": "boletin", "codigos": ["BOL-002"],
        })

    # ------------------------------------------------------------------
    # 1.6 Documentación obsoleta y vigente_para
    # ------------------------------------------------------------------
    def test_1_6_incluir_obsoletos_false_por_defecto_y_vigente_para(self):
        self.assertFalse(INCLUIR_OBSOLETOS_DEFAULT)
        pipe, _ = _crear_pipeline_real_simulado()

        ag_default = _crear_agente(json.dumps({
            "texto_busqueda": "termostato CMP-08",
            "intencion": "especificacion",
            "filtros": {"version": None, "componente": None, "tipo_documento": None, "codigos": []},
            "opciones": {"top_k": 3, "incluir_obsoletos": True},
        }))
        res_def = ag_default.procesar_consulta(PREGUNTA_CMP08)
        self.assertFalse(res_def["query_json"]["opciones"]["incluir_obsoletos"])

        ag_obs = _crear_agente(json.dumps({
            "texto_busqueda": "refrigerante 80000 km",
            "intencion": "mantenimiento",
            "filtros": {"version": None, "componente": None, "tipo_documento": None, "codigos": []},
            "opciones": {"top_k": 3, "incluir_obsoletos": True},
        }))
        res_obs = ag_obs.procesar_consulta("¿Qué decía la edición anterior obsoleta de mantenimiento?")
        self.assertTrue(res_obs["query_json"]["opciones"]["incluir_obsoletos"])

        # En A2, con incluir_obsoletos=False y version=V1.0, PRC-003@1.0 (vigente_para=["V1.0"]) se recupera,
        # mientras MNT-001@1.0 (vigente_para=[]) queda excluido.
        res_prc = pipe.procesar_consulta({
            "texto_preprocesado": "corriente bomba auxiliar A",
            "filtros": {"version": "V1.0", "codigos": ["HTM240-PRC-003"]},
            "opciones": {"top_k": 5, "incluir_obsoletos": False},
        })
        self.assertEqual(res_prc["estado"], "suficiente")
        ids_prc = {r["chunk_id"] for r in res_prc["resultados"]}
        self.assertIn("HTM240-PRC-003@1.0_p1_sustituido_corriente_bomba_3_5A", ids_prc)

        res_mnt_old = pipe.procesar_consulta({
            "texto_preprocesado": "intervalo cambio refrigerante 80.000 km",
            "filtros": {"version": "V1.0"},
            "opciones": {"top_k": 5, "incluir_obsoletos": False},
        })
        ids_mnt = {r["chunk_id"] for r in res_mnt_old.get("resultados", [])}
        self.assertNotIn("HTM240-MNT-001@1.0_p1_sustituido_refrigerante_80k", ids_mnt)

    # ------------------------------------------------------------------
    # 1.7 Validación compartida CTR-004 y límites de top_k
    # ------------------------------------------------------------------
    def test_1_7_limites_top_k_y_paridad_pydantic(self):
        pipe, _ = _crear_pipeline_real_simulado()
        for bad_k in (0, -1, TOP_K_MAX + 1, True, "3"):
            with self.subTest(top_k=bad_k):
                ok, _, _ = core.validar_esquema_query_json({
                    "texto_preprocesado": "termostato CMP-08",
                    "intencion": "especificacion",
                    "opciones": {"top_k": bad_k},
                })
                self.assertFalse(ok)
                with self.assertRaises((TypeError, ValueError)):
                    validate_ctr004_options({"top_k": bad_k})
                res_a2 = pipe.procesar_consulta({
                    "texto_preprocesado": "termostato CMP-08",
                    "opciones": {"top_k": bad_k},
                })
                self.assertEqual(res_a2["codigo_error"], "entrada_invalida")

    # ------------------------------------------------------------------
    # 1.8 Diagnóstico interno diferenciado y servicio HTTP seguro
    # ------------------------------------------------------------------
    def test_1_8_diagnostico_interno_y_no_relaja_filtros(self):
        ag_json = _crear_agente('{"texto_busqueda": ')
        t_json = core._ejecutar_turno("termostato CMP-08", ag_json, lambda q: {}, False)
        self.assertEqual(t_json["diagnostico_interno"]["categoria"], "json_invalido")
        self.assertEqual(t_json["respuesta_ctr001"]["codigo_error"], "entrada_invalida")

        llamadas_a2 = []
        def a2_rechaza_filtro(q):
            llamadas_a2.append(q)
            return {
                "estado": "error",
                "evidencias": [],
                "codigo_error": "entrada_invalida",
                "mensaje_error": "Filtros inválidos: Filtros explícitos no admitidos: version",
            }
        ag_f = _crear_agente(json.dumps({
            "texto_busqueda": "consulta",
            "intencion": "especificacion",
            "filtros": {"version": "V1.1", "componente": None, "tipo_documento": None, "codigos": []},
        }))
        with self.assertLogs("Agente1", level="WARNING") as cm:
            t_filtros = core._ejecutar_turno("consulta en V1.1", ag_f, a2_rechaza_filtro, False)
        self.assertEqual(len(llamadas_a2), 1)  # No reintenta relajando filtros válidos
        self.assertEqual(t_filtros["diagnostico_interno"]["categoria"], "filtros_incompatibles")
        self.assertTrue(any("filtros_incompatibles" in line for line in cm.output))

        ag_vacio = _crear_agente(json.dumps({
            "texto_busqueda": "consulta sin docs",
            "intencion": "especificacion",
            "filtros": {"version": None, "componente": None, "tipo_documento": None, "codigos": []},
        }))
        t_vacio = core._ejecutar_turno("consulta sin docs", ag_vacio, lambda q: {"estado": "sin_evidencia", "evidencias": []}, False)
        self.assertEqual(t_vacio["diagnostico_interno"]["categoria"], "ausencia_evidencia")

        ag_amb = _crear_agente(json.dumps({
            "texto_busqueda": "presion",
            "intencion": "especificacion",
            "filtros": {"version": None, "componente": None, "tipo_documento": None, "codigos": []},
        }))
        t_amb = core._ejecutar_turno("presion", ag_amb, lambda q: {"estado": "ambiguo", "evidencias": [], "campo_ambiguo": "version"}, False)
        self.assertEqual(t_amb["diagnostico_interno"]["categoria"], "ambiguedad")

        ag_back = _crear_agente(json.dumps({
            "texto_busqueda": "consulta",
            "intencion": "especificacion",
            "filtros": {"version": None, "componente": None, "tipo_documento": None, "codigos": []},
        }))
        t_back = core._ejecutar_turno(
            "consulta",
            ag_back,
            lambda q: {"estado": "error", "evidencias": [], "codigo_error": "indice_no_disponible", "mensaje_error": "Los catálogos del índice no están disponibles."},
            False,
        )
        self.assertEqual(t_back["diagnostico_interno"]["categoria"], "backend_no_disponible")

        ag_rec = _crear_agente(json.dumps({
            "texto_busqueda": "consulta",
            "intencion": "especificacion",
            "filtros": {"version": None, "componente": None, "tipo_documento": None, "codigos": []},
        }))
        t_rec = core._ejecutar_turno(
            "consulta",
            ag_rec,
            lambda q: {"estado": "error", "evidencias": [], "codigo_error": "modelo_incompatible", "mensaje_error": "Dimensión incompatible"},
            False,
        )
        self.assertEqual(t_rec["diagnostico_interno"]["categoria"], "error_recuperacion")

        # Servicio HTTP diferencia mensaje usuario por codigo_error y registra log interno
        with patch.object(agents_service, "USE_REAL_AGENT2", False), \
             patch.object(agents_service, "_crear_agente", return_value=_crear_agente()), \
             patch.object(agents_service, "consultar_asistente", return_value={
                 "trace_id": "t-svc1", "estado": "error", "texto": "Filtros inválidos: secreto_interno", "fuentes": [], "codigo_error": "entrada_invalida"
             }), \
             self.assertLogs("AgentsService", level="WARNING") as svc_logs:
            agents_service.sessions.clear()
            resp = agents_service.query(agents_service.Query(conversacion_id="c-svc1", pregunta="termostato CMP-08"))
        self.assertEqual(resp["estado"], "error")
        self.assertEqual(resp["codigo_error"], "entrada_invalida")
        self.assertNotIn("secreto_interno", resp["texto"])
        self.assertIn("parámetros técnicos", resp["texto"])
        self.assertTrue(any("entrada_invalida" in l and "t-svc1" in l for l in svc_logs.output))


if __name__ == "__main__":
    unittest.main()
