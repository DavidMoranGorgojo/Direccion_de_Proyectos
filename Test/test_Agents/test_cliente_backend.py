#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
=============================================================================
ARSOFT — Reto IA Automoción | Sistema ThermoDrive HTM-240
Batería de Pruebas Automatizadas para el Cliente de Backend (A1-08)
Contratos: CTR-003 (lectura del registro), CTR-005 (login) y CTR-007 (historial)
=============================================================================
Responsable: Marco Barranco (Agente 1)

Backend escribe el registro y los mensajes en POST /consulta; Agentes solo los lee.
Los datos se siembran en el simulador con el mismo formato que devuelve Backend.
"""

import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

# Asegurar importación desde la raíz del repositorio
REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from Agents.agente1.cliente_backend import ClienteBackendAgentes
from Agents.agente1.simulador_backend import ServidorSimuladorBackend, ESTADO_GLOBAL

QUERY_LLM = ('{"texto_busqueda": "presion", "intencion": "especificacion", "filtros": '
             '{"version": null, "componente": null, "tipo_documento": null, "codigos": []}}')


class TestClienteBackendAgentes(unittest.TestCase):
    """Suite de pruebas unitarias y de integración para el Cliente de Backend."""

    TEST_PORT = 8098
    TEST_URL = f"http://127.0.0.1:{TEST_PORT}"

    @classmethod
    def setUpClass(cls):
        cls.simulador = ServidorSimuladorBackend(port=cls.TEST_PORT)
        cls.simulador.start()
        time.sleep(0.1)

    @classmethod
    def tearDownClass(cls):
        cls.simulador.stop()

    def setUp(self):
        ESTADO_GLOBAL.reset()
        ClienteBackendAgentes._fallos_por_host.clear()
        self.cliente = ClienteBackendAgentes(base_url=self.TEST_URL, timeout=1.0)

    def _sembrar_chat(self, cid, *turnos):
        mensajes = []
        for i, contenido in enumerate(turnos):
            mensajes.append({"role": "user" if i % 2 == 0 else "assistant", "contenido": contenido,
                             "trace_id": f"t-{cid}-{i // 2}"})
        ESTADO_GLOBAL.sembrar_chat(cid, mensajes)

    # ------------------------------------------------------------------ CTR-007
    def test_01_historial_chat_completo(self):
        """GET /chats/{id} devuelve los mensajes con el formato de Backend (role/contenido)."""
        self._sembrar_chat("c-hist", "¿Par de apriete de culata?", "Fase 1 a 40 Nm [chunk_01].")

        historial = self.cliente.obtener_historial("c-hist")
        self.assertEqual(len(historial), 2)
        self.assertEqual(historial[0]["role"], "user")
        self.assertEqual(historial[1]["role"], "assistant")
        self.assertEqual(historial[1]["trace_id"], "t-c-hist-0")

    def test_02_historial_limite_mensajes(self):
        """El parámetro limit restringe el número de mensajes devueltos en el historial."""
        self._sembrar_chat("c-largo", *[f"Mensaje {i}" for i in range(6)])

        hist_3 = self.cliente.obtener_historial("c-largo", limit=3)
        self.assertEqual(len(hist_3), 3)
        self.assertEqual(hist_3[-1]["contenido"], "Mensaje 5")

    def test_03_historial_inexistente_devuelve_lista_vacia(self):
        self.assertEqual(self.cliente.obtener_historial("no-existe"), [])

    def test_04_historial_backend_503_o_caido_no_bloquea(self):
        """Un 503 o un Backend caído devuelven [] sin lanzar excepciones."""
        self._sembrar_chat("c-503", "p", "r")
        ESTADO_GLOBAL.simular_503 = True
        self.assertEqual(self.cliente.obtener_historial("c-503"), [])
        ESTADO_GLOBAL.simular_503 = False

        caido = ClienteBackendAgentes(base_url="http://127.0.0.1:9997", timeout=0.3)
        self.assertEqual(caido.obtener_historial("c-503"), [])

    # ------------------------------------------------------------------ CTR-005
    def test_05_login_exitoso_y_almacenamiento_token(self):
        """Verifica que login autentica contra CTR-005 y almacena el JWT en el cliente."""
        resp = self.cliente.login("admin", "admin123")
        self.assertEqual(resp["estado"], "autenticado")
        self.assertIn("simulated-jwt-token-admin", self.cliente.token_auth)
        self.assertEqual(self.cliente._headers()["Authorization"], f"Bearer {self.cliente.token_auth}")

    def test_06_login_credenciales_invalidas_lanza_error(self):
        """Verifica que credenciales incorrectas lanzan PermissionError."""
        with self.assertRaises(PermissionError):
            self.cliente.login("admin", "password_incorrecta")

    # ------------------------------------------------------------------ CTR-003
    def test_07_obtener_consultas_mias_ctr003(self):
        """GET /consultas/mias devuelve el registro que escribió Backend."""
        ESTADO_GLOBAL.sembrar_registro({"trace_id": "t-mias-01", "estado": "respuesta"})
        consultas = self.cliente.obtener_consultas_mias()
        self.assertEqual([c["trace_id"] for c in consultas], ["t-mias-01"])

    def test_08_obtener_todas_consultas_admin_ctr003(self):
        """GET /consultas (admin) filtra por estado."""
        ESTADO_GLOBAL.sembrar_registro({"trace_id": "t-admin-01", "estado": "respuesta"})
        ESTADO_GLOBAL.sembrar_registro({"trace_id": "t-admin-02", "estado": "error"})
        todas = self.cliente.obtener_todas_consultas(estado="respuesta")
        self.assertEqual([c["trace_id"] for c in todas], ["t-admin-01"])

    # ------------------------------------------------------- Integración Agente 1
    def test_09_restaurar_memoria_agente1_desde_backend_ctr007(self):
        """Agente1 reconstruye su historial desde el Backend (CTR-007)."""
        from Agents.agente1.core import Agente1

        self._sembrar_chat("c-multi", "¿Cada cuántos km se cambia el refrigerante?",
                           "Cada 60.000 km [chunk_ref_01].")
        agente = Agente1(conversacion_id="c-multi")
        self.assertEqual(len(agente.historial), 0)

        cargados = agente.restaurar_memoria_desde_backend(cliente_backend=self.cliente)
        self.assertEqual(cargados, 2)
        self.assertEqual(agente.historial[0], {"role": "user",
                                               "content": "¿Cada cuántos km se cambia el refrigerante?"})
        self.assertEqual(agente.historial[1], {"role": "assistant",
                                               "content": "Cada 60.000 km [chunk_ref_01]."})
        self.assertTrue(agente._memoria_restaurada)

    def test_10_integracion_automatica_restaurar_memoria_en_core(self):
        """consultar_asistente restaura la memoria desde Backend si la sesión no lo hizo."""
        from unittest.mock import Mock
        from Agents.agente1.core import Agente1, consultar_asistente

        self._sembrar_chat("c-core", "¿Cuál es la presión nominal?", "La presión nominal es de 1.2 bar [c1].")
        agente = Agente1(conversacion_id="c-core", cliente_backend=self.cliente)
        agente._consultar_llm = Mock(return_value=QUERY_LLM)

        with patch("Agents.agente1.core.registrar_turno_auditoria"):
            consultar_asistente("¿Y en caliente?", agente)
        self.assertTrue(agente._memoria_restaurada)

    def test_11_service_restaura_memoria_sin_enviar_registros(self):
        """service.get_session restaura memoria; query no hace ningún POST al Backend."""
        from Agents.service import get_session, query, Query, sessions

        cid = "c-service"
        self._sembrar_chat(cid, "Pregunta previa", "Respuesta previa [c1].")

        with patch("Agents.agente1.cliente_backend.ClienteBackendAgentes", return_value=self.cliente), \
                patch("Agents.agente1.core.registrar_turno_auditoria"):
            session = get_session(cid)
            self.assertIs(session.agent.cliente_backend, self.cliente)
            self.assertEqual(len(session.agent.historial), 2)

            with patch.object(session.agent, "_consultar_llm", return_value=QUERY_LLM), \
                    patch.object(self.cliente, "_post_http") as post:
                resp = query(Query(conversacion_id=cid, pregunta="Consulta desde service"))
                self.assertIn("trace_id", resp)
                post.assert_not_called()
        sessions.pop(cid, None)


if __name__ == "__main__":
    unittest.main()
