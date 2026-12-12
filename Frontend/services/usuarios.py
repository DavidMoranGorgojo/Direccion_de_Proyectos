"""Usuarios: llamadas a /usuarios, solo para administradores."""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QThread, Signal

from services import api

PATH = "/usuarios"
SOLO_ADMIN = "Solo los administradores pueden gestionar usuarios."
FAILED = "No se ha podido completar la operación con los usuarios. Inténtalo de nuevo."


@dataclass
class UserResult:
    ok: bool
    data: dict | None = None
    error: str = ""
    session_expired: bool = False


def _request(method: str, path: str, body: dict | None = None) -> UserResult:
    try:
        status, data = api.call(method, path, body)
    except api.ConfigError as e:
        return UserResult(False, error=str(e))
    except api.ConnectionFailed:
        return UserResult(False, error=FAILED)
    if status == 401:
        return UserResult(False, error=api.SESSION_EXPIRED, session_expired=True)
    if status == 403:
        return UserResult(False, error=SOLO_ADMIN)
    if status in (200, 201) and data is not None:
        return UserResult(True, data)
    mensaje = (data or {}).get("mensaje") if status in (404, 409, 422) else None
    return UserResult(False, error=mensaje or FAILED)


def list_users() -> UserResult:
    return _request("GET", PATH)


def create_user(datos: dict) -> UserResult:
    return _request("POST", PATH, datos)


def deactivate_user(user_id: int, reasignar_a: int | None = None) -> UserResult:
    return _request("POST", f"{PATH}/{int(user_id)}/baja",
                    {} if reasignar_a is None else {"reasignar_a": reasignar_a})


class UserWorker(QThread):
    """Ejecuta una de las funciones anteriores fuera del hilo de la interfaz."""
    done = Signal(object)  # UserResult

    def __init__(self, operation):
        super().__init__()
        self._operation = operation

    def run(self) -> None:
        self.done.emit(self._operation())
