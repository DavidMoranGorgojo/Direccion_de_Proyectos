"""Servicio HTTP de Agentes con recuperación real o simulación explícita."""

import asyncio
import os
import re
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
    from .agente1.cliente_cluster import cluster_solicitado, comprobar_disponibilidad_legio
except ImportError:  # imagen sin cliente_cluster: solo Ollama
    cluster_solicitado = comprobar_disponibilidad_legio = None

try:
    from .Agent_2.src.services.filter_vocab import (UNINDEXED_COMPONENTS, UNINDEXED_DOCUMENT_TYPES,
                                                    adapt_explicit_filters)
    from .Agent_2.src.services.pipeline import recuperar_evidencias
    from .Agent_2.src.services.runtime import check_readiness
except ImportError:
    recuperar_evidencias = None

USE_REAL_AGENT2 = os.getenv("USE_REAL_AGENT2", "0").lower() in ("1", "true", "yes")
FALLBACK_EXTRACTIVO = os.getenv("ARSOFT_FALLBACK_EXTRACTIVO", "0").lower() in ("1", "true", "yes")


# BGE-M3 y el reranker, de uno en uno: cargarlos desde un hilo mientras otro los usaba mataba
# el proceso (dos consultas nada más arrancar). Hay una sola GPU, así que no se pierde nada.
_bloqueo_modelos = Lock()
BOLETINES_POR_CONSULTA = 3
# La orden de detener el vehículo está en un apartado distinto del de cada testigo o combinación.
_RE_HABLA_DE_TESTIGOS = re.compile(r"\b(?:testigos?|chivatos?|pilotos?|TES-?\d+)\b", re.IGNORECASE)
BUSQUEDA_CRITERIOS_PARADA = ("Testigos: acciones inmediatas recomendadas por nivel de urgencia, "
                             "cuándo detener el vehículo")
# También sin el prefijo («PRC-003 v1.0»): su número es la edición del documento, no la del vehículo.
_RE_DOCUMENTO = re.compile(r"\b(?:HTM240-[A-Z]{3}|(?:PRC|MNT|BOL|CAT|MAN|OPE|DIA|DTC|ADV|SEG|HIS|ESQ|DIC))-\d{3}\b",
                           re.IGNORECASE)


def _recuperar(consulta: dict) -> dict:
    with _bloqueo_modelos:
        return recuperar_evidencias(consulta)


def consultar_agente2_real(query: dict) -> dict:
    """Entrega al Agente 2 solo filtros de su vocabulario cerrado (CTR-004).

    El Agente 2 rechaza la consulta entera ante un filtro desconocido y el modelo del
    Agente 1 rellena ``componente`` con texto libre (``CMP-04``, ``termostato``). Ese
    valor pasa a la búsqueda textual. Se retiran ``tipo_documento`` sin equivalente o
    ``manual`` (valor por defecto del modelo, que oculta el catálogo DTC y boletines) y
    una ``version`` sin forma de versión (``HTM-240``). Una versión inexistente (``V3``)
    se conserva: el Agente 2 debe rechazarla en vez de ampliar la búsqueda.
    """
    filtros = dict(query["filtros"])
    texto = query["texto_busqueda"]
    validos, descartados = adapt_explicit_filters(filtros)
    version = descartados.get("version")
    if version is not None and not re.fullmatch(r"\s*[vV]?\d+(\.\d+)*\s*", version):
        filtros["version"] = None
    componente = descartados.get("componente")
    if validos.get("componente") in UNINDEXED_COMPONENTS:
        componente = filtros["componente"]
    if componente is not None:
        filtros["componente"] = None
        if componente.strip().lower() not in texto.lower():
            texto = f"{texto} {componente.strip()}"
    # La reescritura del Agente 1 puede perder palabras que deciden qué trozo es relevante
    # («después de cambiar el filtro»): la pregunta original acompaña a la búsqueda.
    pregunta = query.get("pregunta_original")
    if isinstance(pregunta, str) and pregunta.strip() and pregunta.strip().lower() not in texto.lower():
        texto = f"{texto} {pregunta.strip()}"
    tipo = validos.get("tipo_documento")
    if "tipo_documento" in descartados or tipo == "manual" or tipo in UNINDEXED_DOCUMENT_TYPES:
        filtros["tipo_documento"] = None
    filtros["codigos"] = []
    # «HTM240-PRC-003 versión 1.0» es la edición de un documento, no la versión del vehículo.
    nombra_documento = bool(_RE_DOCUMENTO.search(f"{texto} {pregunta or ''}"))
    if nombra_documento:
        filtros["version"] = None
    opciones = {**(query.get("opciones") or {}), "inferir_filtros": [] if nombra_documento else ["version"]}
    consulta = {**query, "texto_busqueda": texto, "filtros": filtros, "opciones": opciones}
    respuesta = _recuperar(consulta)

    nombradas = {v.upper() for v in re.findall(r"\bV[12]\.\d\b", texto, re.IGNORECASE)}
    version = filtros.get("version") or (nombradas.pop() if len(nombradas) == 1 else None)
    if version and not nombra_documento and respuesta.get("estado") != "error":
        # Los boletines explican qué cambia entre versiones: el filtro de versión los ocultaba.
        extra = _recuperar({**consulta, "filtros": {**filtros, "version": None, "tipo_documento": "boletin"},
                                      "opciones": {**opciones, "inferir_filtros": [],
                                                   "top_k": BOLETINES_POR_CONSULTA}})
        presentes = {e["chunk_id"] for e in respuesta.get("evidencias") or []}
        nuevas = [e for e in (extra.get("evidencias") or [])[:BOLETINES_POR_CONSULTA] if e["chunk_id"] not in presentes]
        if nuevas:
            respuesta = {**respuesta, "evidencias": list(respuesta.get("evidencias") or []) + nuevas}
            if respuesta.get("estado") in ("sin_evidencia", "insuficiente"):
                respuesta["estado"] = "suficiente"
    if _RE_HABLA_DE_TESTIGOS.search(texto) and respuesta.get("estado") != "error":
        extra = _recuperar({**consulta, "texto_busqueda": BUSQUEDA_CRITERIOS_PARADA,
                            "filtros": {**filtros, "version": None, "tipo_documento": None},
                            "opciones": {**opciones, "inferir_filtros": [], "top_k": BOLETINES_POR_CONSULTA}})
        presentes = {e["chunk_id"] for e in respuesta.get("evidencias") or []}
        nuevas = [e for e in (extra.get("evidencias") or [])[:BOLETINES_POR_CONSULTA] if e["chunk_id"] not in presentes]
        if nuevas:
            respuesta = {**respuesta, "evidencias": list(respuesta.get("evidencias") or []) + nuevas}
    # Con doce fragmentos casi siempre hay varios componentes o versiones: el redactor los
    # distingue por la cita, en vez de preguntar al técnico antes de contestar.
    if respuesta.get("estado") == "ambiguo":
        respuesta = {**respuesta, "estado": "suficiente", "campo_ambiguo": None}
    return respuesta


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
    # Con el clúster, un segundo modelo comprueba cada frase contra el fragmento que cita.
    agent.juez = getattr(agent, "cliente_cluster", None) is not None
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
                agente2_impl = consultar_agente2_real
            else:
                agente2_impl = simulador_agente_2

            # CTR-003: Backend registra el turno en POST /consulta; Agentes no envía registros.
            cluster = getattr(current.agent, "cliente_cluster", None)
            if cluster is not None:
                cluster.reiniciar_uso()
            result = consultar_asistente(data.pregunta, current.agent, agente2=agente2_impl)
            uso = cluster.uso() if cluster is not None else None
            if uso:
                result["uso_llm"] = uso      # tokens de esta consulta: el Backend los guarda en el registro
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


def _salud_llm() -> tuple[str, dict]:
    """Proveedor configurado y su disponibilidad, sin generar texto."""
    if cluster_solicitado is None:
        if os.getenv("LLM_PROVIDER", "").lower() in ("cluster", "legio"):
            return "legio", {"ok": False, "estado": "cliente_cluster_no_disponible"}
    elif cluster_solicitado(OLLAMA_URL):
        roles = [os.getenv("LLM_ROL_RAPIDO") or "rapido", os.getenv("LLM_ROL_POTENTE") or "potente"]
        return "legio", comprobar_disponibilidad_legio(roles=roles)
    try:
        response = httpx.get(f"{OLLAMA_URL.rstrip('/')}/models", timeout=2, trust_env=False)
        response.raise_for_status()
        if MODELO_LLM not in {item["id"] for item in response.json()["data"]}:
            return "ollama", {"ok": False, "estado": "modelo_no_encontrado"}
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return "ollama", {"ok": False, "estado": "no_disponible"}
    return "ollama", {"ok": True, "estado": "operativo"}


_modelos_a2_verificados = False


def _salud_agente2() -> dict:
    """Índice y catálogos en cada llamada; la inferencia BGE-M3/reranker solo hasta que funcione
    una vez (los modelos se cargan una vez por proceso y no se descargan)."""
    global _modelos_a2_verificados
    if _modelos_a2_verificados:
        readiness = check_readiness(load_models=False)
    else:
        with _bloqueo_modelos:
            readiness = check_readiness(load_models=True)
    if readiness["status"] == "ok":
        _modelos_a2_verificados = True
    elif readiness["status"] == "partial" and _modelos_a2_verificados:
        readiness = {**readiness, "status": "ok", "modelos_verificados": True}
    return readiness


@app.get("/agentes/salud")
def health():
    """Disponibilidad real: 200 solo si el proveedor LLM y (con USE_REAL_AGENT2) el Agente 2
    están operativos. Backend /ready solo mira el código HTTP, por eso cualquier fallo es 503."""
    if USE_REAL_AGENT2 and recuperar_evidencias is None:
        return JSONResponse({"status": "unavailable", "recuperacion": "agente2_no_disponible"}, status_code=503)
    detalle = {"http": "ok", "recuperacion": "agente2" if USE_REAL_AGENT2 else "mock"}

    proveedor, llm = _salud_llm()
    detalle.update(proveedor=proveedor, llm=llm["estado"])
    ok = llm["ok"]

    if USE_REAL_AGENT2:
        readiness = _salud_agente2()
        detalle.update(agente2=readiness["status"], indice=readiness.get("indice"),
                       codigo_error=readiness.get("codigo_error", ""))
        ok = ok and readiness["status"] == "ok"

    if not ok:
        return JSONResponse({"status": "unavailable", **detalle}, status_code=503)
    return {"status": "ok", **detalle}
