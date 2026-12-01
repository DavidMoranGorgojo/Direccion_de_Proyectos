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


if __name__ == "__main__":
    unittest.main()
