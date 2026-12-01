"""Regresiones del Bloque 3: integración Agentes ↔ Backend (CTR-003, CTR-007).

- Agentes no envía registros al Backend: Backend registra cada turno en /consulta (CTR-003).
- La auditoría técnica local (JSONL) se escribe una sola vez por trace_id.
- El historial (GET /chats/{id}) se lee una sola vez por sesión.
- El cliente de Backend solo usa rutas que el Backend expone de verdad.
"""

import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from Agents.agente1 import core
from Agents.agente1.cliente_backend import ClienteBackendAgentes
from Agents.agente1.core import Agente1, consultar_asistente

QUERY_LLM = ('{"texto_busqueda": "presion", "intencion": "especificacion", "filtros": '
             '{"version": null, "componente": null, "tipo_documento": null, "codigos": []}}')


def _cliente_espia(historial=None):
    """Cliente de Backend que no abre red y anota cada petición."""
    cliente = ClienteBackendAgentes(base_url="http://backend.invalid", timeout=0.1)
    cliente._post_http = Mock(return_value=(404, {}))
    cliente._get_http = Mock(return_value=(200, {"mensajes": historial or []}))
    return cliente


class _AuditoriaTemporal(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ruta_audit = Path(self.tmp.name) / "agente1_registros.jsonl"
        parche = patch.dict("os.environ", {"ARSOFT_AUDIT_PATH": str(self.ruta_audit)})
        parche.start()
        self.addCleanup(parche.stop)
        self.addCleanup(self.tmp.cleanup)
        getattr(core, "_trace_ids_auditados", set()).clear()

    def lineas_audit(self):
        if not self.ruta_audit.exists():
            return []
        return [json.loads(l) for l in self.ruta_audit.read_text(encoding="utf-8").splitlines() if l]


class RegistroUnicoCTR003(_AuditoriaTemporal):
    def test_core_no_envia_registros_al_backend(self):
        cliente = _cliente_espia()
        agente = Agente1(conversacion_id="c-b3-core", cliente_backend=cliente)
        agente._consultar_llm = Mock(return_value=QUERY_LLM)

        respuesta = consultar_asistente("¿Presión nominal del circuito primario?", agente)

        cliente._post_http.assert_not_called()
        self.assertFalse(hasattr(cliente, "registrar_turno"))
        trazas = [l["trace_id"] for l in self.lineas_audit()]
        self.assertEqual(trazas, [respuesta["trace_id"]])

    def test_service_no_envia_registros_al_backend(self):
        from Agents import service

        cliente = _cliente_espia()
        with patch("Agents.agente1.cliente_backend.ClienteBackendAgentes", return_value=cliente), \
                patch.object(Agente1, "_consultar_llm", return_value=QUERY_LLM):
            respuesta = service.query(service.Query(conversacion_id="c-b3-service",
                                                    pregunta="¿Presión nominal del circuito primario?"))
        service.sessions.pop("c-b3-service", None)

        cliente._post_http.assert_not_called()
        trazas = [l["trace_id"] for l in self.lineas_audit()]
        self.assertEqual(trazas, [respuesta["trace_id"]])


class AuditoriaIdempotente(_AuditoriaTemporal):
    def test_mismo_trace_id_se_escribe_una_vez(self):
        core.registrar_turno_auditoria({"trace_id": "t-dup", "estado": "respuesta"})
        core.registrar_turno_auditoria({"trace_id": "t-dup", "estado": "respuesta"})
        core.registrar_turno_auditoria({"trace_id": "t-otro", "estado": "respuesta"})
        self.assertEqual([l["trace_id"] for l in self.lineas_audit()], ["t-dup", "t-otro"])


class HistorialUnaVez(_AuditoriaTemporal):
    def test_chat_nuevo_lee_historial_una_sola_vez(self):
        from Agents import service

        cliente = _cliente_espia(historial=[])
        cid = "c-b3-historial"
        with patch("Agents.agente1.cliente_backend.ClienteBackendAgentes", return_value=cliente), \
                patch.object(Agente1, "_consultar_llm", return_value=QUERY_LLM):
            service.query(service.Query(conversacion_id=cid, pregunta="¿Presión nominal?"))
            service.query(service.Query(conversacion_id=cid, pregunta="¿Y en caliente?"))
        service.sessions.pop(cid, None)

        rutas = [c.args[0] for c in cliente._get_http.call_args_list]
        self.assertEqual(rutas, [f"/chats/{cid}"])


class RutasRealesDelBackend(unittest.TestCase):
    def test_cliente_solo_usa_rutas_expuestas_por_backend(self):
        from Backend.api.app.main import app

        expuestas = {(m, r.path) for r in app.routes for m in getattr(r, "methods", ())}
        patron = lambda p: re.compile("^" + re.sub(r"\{[^/]+\}", "[^/]+", p) + "$")
        usadas = {("POST", "/auth/login"), ("GET", "/chats/c-1"),
                  ("GET", "/consultas/mias"), ("GET", "/consultas")}
        for metodo, ruta in usadas:
            self.assertTrue(any(m == metodo and patron(p).match(ruta) for m, p in expuestas),
                            f"{metodo} {ruta} no existe en el Backend")
        for muerto in ("registrar_turno", "sincronizar_pendientes", "crear_chat", "guardar_mensaje"):
            self.assertFalse(hasattr(ClienteBackendAgentes, muerto), f"{muerto} apunta a una ruta inexistente")


class PresupuestoTemporal(unittest.TestCase):
    def agente(self, **env):
        base = {"LLM_PROVIDER": "", "LLM_BASE_URL": "", "LLM_TIMEOUT_S": "", "LLM_KEY": "",
                "OLLAMA_TIMEOUT_S": "180"}
        with patch.dict("os.environ", {**base, **env}), \
                patch("Agents.agente1.cliente_cluster.resolver_api_key", return_value=None):
            return Agente1(base_url="http://127.0.0.1:11434/v1")

    def test_legio_usa_llm_timeout_s(self):
        agente = self.agente(LLM_PROVIDER="legio", LLM_TIMEOUT_S="40")
        self.assertIsNotNone(agente.cliente_cluster)
        self.assertEqual((agente.timeout_s, agente.cliente_cluster.timeout_s), (40.0, 40.0))

    def test_legio_sin_llm_timeout_s_conserva_ollama_timeout_s(self):
        self.assertEqual(self.agente(LLM_PROVIDER="legio").timeout_s, 180.0)

    def test_ollama_ignora_llm_timeout_s(self):
        agente = self.agente(LLM_TIMEOUT_S="40")
        self.assertIsNone(agente.cliente_cluster)
        self.assertEqual(agente.timeout_s, 180.0)


class _ServidorModels:
    """Servidor local que imita GET /v1/models del clúster y anota las rutas pedidas."""

    def __init__(self, status=200, ids=("rapido", "potente")):
        from http.server import BaseHTTPRequestHandler, HTTPServer
        import threading

        rutas = self.rutas = []

        class Manejador(BaseHTTPRequestHandler):
            def do_GET(self):
                rutas.append((self.path, self.headers.get("Authorization")))
                cuerpo = json.dumps({"data": [{"id": i} for i in ids]}).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(cuerpo)))
                self.end_headers()
                self.wfile.write(cuerpo)

            do_POST = do_GET

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Manejador)
        self.url = f"http://127.0.0.1:{self.server.server_port}/v1"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()


class DisponibilidadLegio(unittest.TestCase):
    def comprobar(self, servidor, **kw):
        from Agents.agente1.cliente_cluster import comprobar_disponibilidad_legio
        return comprobar_disponibilidad_legio(base_url=servidor.url, api_key="clave-de-prueba", **kw)

    def test_operativo_sin_inferencia(self):
        with _ServidorModels() as srv:
            self.assertEqual(self.comprobar(srv), {"ok": True, "estado": "operativo"})
        self.assertEqual(srv.rutas, [("/v1/models", "Bearer clave-de-prueba")])

    def test_clave_rechazada(self):
        with _ServidorModels(status=401) as srv:
            self.assertEqual(self.comprobar(srv)["estado"], "sin_autorizacion")

    def test_rol_no_publicado(self):
        with _ServidorModels(ids=("rapido",)) as srv:
            self.assertEqual(self.comprobar(srv)["estado"], "modelo_no_encontrado")

    def test_servidor_sin_listado_de_modelos(self):
        with _ServidorModels(status=404) as srv:
            self.assertEqual(self.comprobar(srv), {"ok": True, "estado": "alcanzable"})

    def test_error_del_servidor(self):
        with _ServidorModels(status=502) as srv:
            self.assertEqual(self.comprobar(srv)["estado"], "no_disponible")

    def test_sin_clave_y_sin_tunel(self):
        from Agents.agente1.cliente_cluster import comprobar_disponibilidad_legio
        with patch("Agents.agente1.cliente_cluster.resolver_api_key", return_value=None):
            self.assertEqual(comprobar_disponibilidad_legio(base_url="http://127.0.0.1:9/v1")["estado"],
                             "sin_credenciales")
        self.assertEqual(comprobar_disponibilidad_legio(base_url="http://127.0.0.1:9/v1", api_key="k",
                                                        timeout_s=0.2)["estado"], "tunel_inactivo")


class SaludAgentes(unittest.TestCase):
    def setUp(self):
        from Agents import service
        self.service = service
        service._modelos_a2_verificados = False

    def salud(self):
        resp = self.service.health()
        if isinstance(resp, dict):
            return 200, resp
        return resp.status_code, json.loads(resp.body)

    def test_legio_configurado_no_consulta_ollama(self):
        with patch.dict("os.environ", {"LLM_PROVIDER": "legio"}), \
                patch.object(self.service, "USE_REAL_AGENT2", False), \
                patch.object(self.service, "comprobar_disponibilidad_legio",
                             return_value={"ok": True, "estado": "operativo"}), \
                patch.object(self.service.httpx, "get") as ollama:
            codigo, cuerpo = self.salud()
        ollama.assert_not_called()
        self.assertEqual(codigo, 200)
        self.assertEqual((cuerpo["proveedor"], cuerpo["llm"], cuerpo["recuperacion"]),
                         ("legio", "operativo", "mock"))

    def test_legio_caido_devuelve_503(self):
        with patch.dict("os.environ", {"LLM_PROVIDER": "legio"}), \
                patch.object(self.service, "USE_REAL_AGENT2", False), \
                patch.object(self.service, "comprobar_disponibilidad_legio",
                             return_value={"ok": False, "estado": "tunel_inactivo"}):
            codigo, cuerpo = self.salud()
        self.assertEqual(codigo, 503)
        self.assertEqual(cuerpo["llm"], "tunel_inactivo")

    def test_ollama_operativo_y_caido(self):
        import httpx
        modelos = Mock(json=Mock(return_value={"data": [{"id": self.service.MODELO_LLM}]}),
                       raise_for_status=Mock())
        with patch.dict("os.environ", {"LLM_PROVIDER": "", "LLM_BASE_URL": ""}), \
                patch.object(self.service, "OLLAMA_URL", "http://127.0.0.1:11434/v1"), \
                patch.object(self.service, "USE_REAL_AGENT2", False):
            with patch.object(self.service.httpx, "get", return_value=modelos):
                self.assertEqual(self.salud()[0], 200)
            with patch.object(self.service.httpx, "get", side_effect=httpx.ConnectError("x")):
                codigo, cuerpo = self.salud()
        self.assertEqual((codigo, cuerpo["proveedor"], cuerpo["llm"]), (503, "ollama", "no_disponible"))

    def test_agente2_infiere_solo_hasta_verificar_modelos(self):
        llamadas = []

        def readiness(load_models=True):
            llamadas.append(load_models)
            return {"status": "ok" if load_models else "partial", "indice": "v1", "codigo_error": ""}

        with patch.object(self.service, "USE_REAL_AGENT2", True), \
                patch.object(self.service, "recuperar_evidencias", Mock()), \
                patch.object(self.service, "check_readiness", side_effect=readiness, create=True), \
                patch.object(self.service, "_salud_llm", return_value=("legio", {"ok": True, "estado": "operativo"})):
            resultados = [self.salud() for _ in range(3)]
        self.assertEqual(llamadas, [True, False, False])
        self.assertEqual([c for c, _ in resultados], [200, 200, 200])
        self.assertEqual(resultados[-1][1]["indice"], "v1")

    def test_agente2_sin_indice_devuelve_503(self):
        with patch.object(self.service, "USE_REAL_AGENT2", True), \
                patch.object(self.service, "recuperar_evidencias", Mock()), \
                patch.object(self.service, "check_readiness", create=True,
                             return_value={"status": "unavailable", "codigo_error": "indice_no_disponible"}), \
                patch.object(self.service, "_salud_llm", return_value=("legio", {"ok": True, "estado": "operativo"})):
            codigo, cuerpo = self.salud()
        self.assertEqual((codigo, cuerpo["agente2"], cuerpo["codigo_error"]),
                         (503, "unavailable", "indice_no_disponible"))


if __name__ == "__main__":
    unittest.main()
