"""Incidencias: llamadas a /incidencias (ver docs/INCIDENCIAS.md).

En modo simulado se guardan en memoria, sin tocar el simulador de services/api.py.
"""
from __future__ import annotations
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlencode, urlsplit

from PySide6.QtCore import QThread, Signal

from services import api

PATH = "/incidencias"
ESTADOS = {"abierta": "abierta", "en_curso": "en curso", "resuelta": "resuelta"}
FAILED = "No se ha podido completar la operación con las incidencias. Inténtalo de nuevo."


@dataclass
class IncidentResult:
    ok: bool
    data: dict | None = None
    error: str = ""
    session_expired: bool = False
    created: bool = False


def _request(method: str, path: str, body: dict | None = None) -> IncidentResult:
    try:
        status, data = (_mock_call if api.is_mock() else api.call)(method, path, body)
    except api.ConfigError as e:
        return IncidentResult(False, error=str(e))
    except api.ConnectionFailed:
        return IncidentResult(False, error=FAILED)
    if status in (401, 403):
        return IncidentResult(False, error=api.SESSION_EXPIRED, session_expired=True)
    if status in (200, 201) and data is not None:
        return IncidentResult(True, data, created=status == 201)
    mensaje = (data or {}).get("mensaje") if status in (404, 409, 422) else None
    return IncidentResult(False, error=mensaje or FAILED)


def escalate(conversation_id: str, comentario: str = "") -> IncidentResult:
    return _request("POST", PATH, {"conversacion_id": conversation_id, "comentario": comentario[:2000]})


def list_incidents(estado: str = "", q: str = "") -> IncidentResult:
    params = {"limit": 200, **({"estado": estado} if estado else {}), **({"q": q} if q else {})}
    return _request("GET", f"{PATH}?{urlencode(params)}")


def get_incident(incident_id: int) -> IncidentResult:
    return _request("GET", f"{PATH}/{int(incident_id)}")


def update_incident(incident_id: int, estado: str, causa: str = "", solucion: str = "") -> IncidentResult:
    return _request("PATCH", f"{PATH}/{int(incident_id)}", {"estado": estado, "causa": causa, "solucion": solucion})


def references() -> IncidentResult:
    return _request("GET", f"{PATH}/referencias")


class IncidentWorker(QThread):
    """Ejecuta una de las funciones anteriores fuera del hilo de la interfaz."""
    done = Signal(object)  # IncidentResult

    def __init__(self, operation):
        super().__init__()
        self._operation = operation

    def run(self) -> None:
        self.done.emit(self._operation())


# ---------------------------------------------------------------- modo simulado
_mock: list[dict] = []


def reset_mock() -> None:
    _mock.clear()


def _mock_call(method: str, path: str, body: dict | None) -> tuple[int, dict | None]:
    ruta = path.split("?", 1)[0]
    ahora = datetime.now(timezone.utc).isoformat()
    if method == "POST":
        cid = body["conversacion_id"]
        chat = next((c for c in api._MOCK_CHATS if c["conversacion_id"] == cid), None)
        if chat is None:
            return 404, {"mensaje": "La conversación no existe."}
        abierta = next((i for i in _mock if i["conversacion_id"] == cid and i["estado"] != "resuelta"), None)
        item = abierta or {"id": len(_mock) + 1, "conversacion_id": cid, "usuario": "demo", "estado": "abierta",
                           "resumen": chat["titulo"], "causa": "", "solucion": "", "resuelta_por": "",
                           "creada_en": ahora, "resuelta_en": ""}
        item["conversacion"] = deepcopy(chat["mensajes"])
        item["actualizada_en"] = ahora
        if body["comentario"]:
            item["resumen"] += f"\nNotas del técnico: {body['comentario']}"
        if abierta is None:
            _mock.append(item)
        return (200 if abierta else 201), deepcopy(item)
    if ruta == PATH:
        estado = _param(path, "estado")
        buscado = _param(path, "q").casefold()
        items = [{k: v for k, v in i.items() if k != "conversacion"} for i in reversed(_mock)
                 if (not estado or i["estado"] == estado)
                 and buscado in " ".join((i["resumen"], i["causa"], i["solucion"])).casefold()]
        return 200, {"incidencias": items, "total": len(items)}
    if ruta == f"{PATH}/referencias":
        return 200, {"casos": []}
    item = next((i for i in _mock if f"{PATH}/{i['id']}" == ruta), None)
    if item is None:
        return 404, {"mensaje": "La incidencia no existe."}
    if method == "PATCH":
        if item["estado"] == "resuelta":
            return 409, {"mensaje": "La incidencia ya está resuelta."}
        resolver = body["estado"] == "resuelta"
        if resolver and not (body["causa"].strip() and body["solucion"].strip()):
            return 422, {"mensaje": "Para resolver la incidencia escribe la causa y la solución."}
        item.update(estado=body["estado"], actualizada_en=ahora)
        if resolver:
            item.update(causa=body["causa"].strip(), solucion=body["solucion"].strip(),
                        resuelta_por="demo", resuelta_en=ahora)
    return 200, deepcopy(item)


def _param(path: str, name: str) -> str:
    return parse_qs(urlsplit(path).query).get(name, [""])[0]
