"""Servicio HTTP de Agentes con recuperación real o simulación explícita."""

import asyncio
import os
import time
from collections import OrderedDict
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field
from threading import Lock
from typing import Annotated
from uuid import uuid4

import httpx
from arsoft_http import (GENERIC_ERROR, invalid_question, service_token_configured,
                         valid_service_token)
from fastapi import Depends, FastAPI, Header, HTTPException, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .agente1.core import Agente1, MODELO_LLM, OLLAMA_URL, consultar_asistente, simulador_agente_2

try:
    from .Agent_2.src.services.pipeline import recuperar_evidencias
    from .Agent_2.src.services.runtime import check_readiness
except ImportError:
    recuperar_evidencias = None

USE_REAL_AGENT2 = os.getenv("USE_REAL_AGENT2", "0").lower() in ("1", "true", "yes")
FALLBACK_EXTRACTIVO = os.getenv("ARSOFT_FALLBACK_EXTRACTIVO", "1").lower() in ("1", "true", "yes")


CATALOGO_TTL_SECONDS = 300
CATALOGO_REINTENTO_SECONDS = 60
_catalogo_componentes: dict = {"codigos": None, "leido": 0.0, "fallo": None}
_catalogo_lock = Lock()


def codigos_componentes_catalogo() -> set | None:
    """Códigos CMP del catálogo de componentes del índice activo (CTR-002), cacheados 5 min.

    Devuelve None si el catálogo no se puede leer: el Agente 1 no bloquea la consulta y
    deja que decida el Agente 2.
    """
    ahora = time.monotonic()
    with _catalogo_lock:
        if _catalogo_componentes["codigos"] is not None and ahora - _catalogo_componentes["leido"] < CATALOGO_TTL_SECONDS:
            return _catalogo_componentes["codigos"]
        fallo = _catalogo_componentes.get("fallo")
        if fallo is not None and ahora - fallo < CATALOGO_REINTENTO_SECONDS:
            return None   # tras un fallo no se reintenta en cada consulta
    try:
        from .Agent_2.src.clients.backend import BackendAPIClient
        from .Agent_2.src.core import config as config_a2
        cliente = BackendAPIClient(base_url=config_a2.BACKEND_BASE_URL, model_embeddings=config_a2.EMBEDDINGS_MODEL,
                                   timeout=config_a2.REQUEST_TIMEOUT, connect_timeout=config_a2.CONNECT_TIMEOUT)
        contenido = cliente.get_catalogo("componentes").get("contenido") or []
        codigos = {str(c.get("codigo")).strip().upper() for c in contenido if isinstance(c, dict) and c.get("codigo")}
    except Exception:
        codigos = set()
    with _catalogo_lock:
        if not codigos:
            _catalogo_componentes["fallo"] = ahora
            return None
        _catalogo_componentes.update(codigos=codigos, leido=ahora, fallo=None)
    return codigos


def _crear_agente(cid: str) -> Agente1:
    """Construye un Agente1 con fallback extractivo configurable y memoria restaurada."""
    agent = Agente1(conversacion_id=cid, fallback_extractivo=FALLBACK_EXTRACTIVO)
    if USE_REAL_AGENT2 and recuperar_evidencias is not None:
        agent.proveedor_catalogo_componentes = codigos_componentes_catalogo
    # CTR-007: Restauración automática de memoria desde Backend si existen turnos previos
    with suppress(Exception):
        from .agente1.cliente_backend import ClienteBackendAgentes
        agent.cliente_backend = ClienteBackendAgentes()
        agent.restaurar_memoria_desde_backend(agent.cliente_backend)
    return agent

SESSION_TTL_SECONDS = 1800
MAX_SESSIONS = 1024


@dataclass
class Session:
    agent: Agente1
    lock: Lock = field(default_factory=Lock)
    touched: float = field(default_factory=time.monotonic)
    requests: int = 0
    discard_after_request: bool = False


sessions: OrderedDict[str, Session] = OrderedDict()
lock = Lock()


def service_access(authorization: Annotated[str, Header()] = "") -> None:
    if not service_token_configured():
        raise HTTPException(503, detail={"codigo": "servicio_no_disponible",
                                         "mensaje": "El token de servicio no está configurado."})
    if not valid_service_token(authorization):
        raise HTTPException(401, detail={"codigo": "acceso_denegado",
                                         "mensaje": "Se requiere un Bearer de servicio válido."})


def prune_sessions() -> None:
    cutoff = time.monotonic() - SESSION_TTL_SECONDS
    with lock:
        for cid, session in list(sessions.items()):
            if session.requests == 0 and session.touched < cutoff:
                sessions.pop(cid, None)


async def cleanup_sessions() -> None:
    while True:
        await asyncio.sleep(60)
        prune_sessions()


@asynccontextmanager
async def lifespan(app: FastAPI):
    task = asyncio.create_task(cleanup_sessions())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


app = FastAPI(title="ARSOFT Agentes", dependencies=[Depends(service_access)], lifespan=lifespan)


class Query(BaseModel):
    conversacion_id: str = Field(min_length=1, max_length=128)
    pregunta: str


def get_session(cid: str) -> Session:
    now = time.monotonic()
    with lock:
        current = sessions.get(cid)
        if current is not None and current.requests == 0 and current.touched < now - SESSION_TTL_SECONDS:
            sessions.pop(cid, None)
            current = None
        if current is None:
            if len(sessions) >= MAX_SESSIONS:
                available_id = next((old_id for old_id, old_session in sessions.items()
                                     if old_session.requests == 0), None)
                if available_id is None:
                    raise HTTPException(503, "Capacidad de conversaciones ocupada.")
                sessions.pop(available_id)
            agent = _crear_agente(cid)
            current = Session(agent)
            sessions[cid] = current
        current.requests += 1
        sessions.move_to_end(cid)
        return current

@app.get("/health")
def liveness():
    """Comprueba que el proceso HTTP de Agentes está operativo, sin probar modelos externos."""
    return {"status": "ok"}


@app.post("/agentes/consulta")
def query(data: Query):
    cid = data.conversacion_id
    if invalid_question(data.pregunta):
        return {"trace_id": uuid4().hex, "estado": "error", "texto": "La pregunta no es válida.",
                "fuentes": [], "codigo_error": "entrada_invalida"}

    current = get_session(cid)
    try:
        with current.lock:
            with lock:
                if current.discard_after_request:
                    current.agent = _crear_agente(cid)
                    current.discard_after_request = False

            # Separación estricta entre servicio real y simulador (B11):
            if USE_REAL_AGENT2:
                if recuperar_evidencias is None:
                    return {
                        "trace_id": uuid4().hex,
                        "estado": "error",
                        "texto": GENERIC_ERROR,
                        "fuentes": [],
                        "codigo_error": "servicio_no_disponible",
                    }
                agente2_impl = recuperar_evidencias
            else:
                agente2_impl = simulador_agente_2

            result = consultar_asistente(data.pregunta, current.agent, agente2=agente2_impl)

            # CTR-003: Registro automático de consulta y trazabilidad en Backend
            with suppress(Exception):
                from .agente1.cliente_backend import ClienteBackendAgentes
                ClienteBackendAgentes().registrar_turno({
                    "trace_id": result.get("trace_id", uuid4().hex),
                    "conversacion_id": cid,
                    "pregunta": data.pregunta,
                    "estado": result.get("estado"),
                    "codigo_error": result.get("codigo_error", ""),
                    "fuentes": [f.get("chunk_id") if isinstance(f, dict) else str(f) for f in result.get("fuentes", [])],
                })
    finally:
        with lock:
            current.touched = time.monotonic()
            current.requests -= 1
            if current.discard_after_request and current.requests == 0:
                sessions.pop(cid, None)
            elif sessions.get(cid) is current:
                sessions.move_to_end(cid)

    if result["estado"] == "error":
        if not result.get("codigo_error"):
            result["codigo_error"] = "error_verificacion"
        # No exponer detalles internos del modelo o del transporte. Para fallos de verificación,
        # indicar por qué no se presenta una respuesta como verificada.
        if result["codigo_error"] == "error_verificacion":
            result["texto"] = (
                "No puedo mostrar una respuesta como verificada porque las evidencias "
                "no superaron las comprobaciones de integridad y respaldo."
            )
        else:
            result["texto"] = GENERIC_ERROR
    return result


@app.delete("/agentes/conversaciones/{conversacion_id}", status_code=204)
def close(conversacion_id: str):
    with lock:
        current = sessions.get(conversacion_id)
        if current and current.requests:
            current.discard_after_request = True
        else:
            sessions.pop(conversacion_id, None)
    return Response(status_code=204)


@app.get("/agentes/salud")
def health():
    if USE_REAL_AGENT2:
        if recuperar_evidencias is None:
            return JSONResponse({"status": "unavailable", "recuperacion": "agente2_no_disponible"}, status_code=503)
        recuperacion_modo = "agente2"
    else:
        recuperacion_modo = "mock"

    try:
        response = httpx.get(f"{OLLAMA_URL.rstrip('/')}/models", timeout=3, trust_env=False)
        response.raise_for_status()
        if MODELO_LLM not in {item["id"] for item in response.json()["data"]}:
            raise ValueError("Modelo no encontrado")
    except (httpx.HTTPError, ValueError, KeyError):
        return JSONResponse({"status": "unavailable", "recuperacion": recuperacion_modo}, status_code=503)
    if USE_REAL_AGENT2:
        readiness = check_readiness()
        if readiness["status"] != "ok":
            return JSONResponse({**readiness, "recuperacion": recuperacion_modo}, status_code=503)
    return {"status": "ok", "recuperacion": recuperacion_modo}
