"""Panel de métricas: GET /metricas (solo administradores). Ver docs/PANEL_METRICAS.md."""
from __future__ import annotations

from dataclasses import dataclass, field

from PySide6.QtCore import QThread, Signal

from services import api

METRICAS_PATH = "/metricas"
SOLO_ADMIN = "Solo los administradores pueden ver las métricas."
RANGO_INVALIDO = "La fecha inicial no puede ser posterior a la final."
NO_DISPONIBLE = "No se pudieron cargar las métricas. Inténtalo más tarde."
CAMPOS = ("total", "por_estado", "latencia_ms", "valoraciones", "por_dia", "documentos", "sin_respuesta")


@dataclass
class MetricsResult:
    ok: bool
    datos: dict = field(default_factory=dict)
    error: str = ""
    session_expired: bool = False


def fetch_metrics(desde: str, hasta: str) -> MetricsResult:
    """Fechas AAAA-MM-DD, ambas incluidas."""
    try:
        status, data = api.call("GET", f"{METRICAS_PATH}?desde={desde}&hasta={hasta}")
    except api.ConfigError as e:
        return MetricsResult(False, error=str(e))
    except api.ConnectionFailed:
        return MetricsResult(False, error="No se ha podido contactar con el servidor.")
    if status == 401:
        return MetricsResult(False, error=api.SESSION_EXPIRED, session_expired=True)
    if status == 403:
        return MetricsResult(False, error=SOLO_ADMIN)
    if status == 422:
        return MetricsResult(False, error=RANGO_INVALIDO)
    if status == 200 and data is not None and all(k in data for k in CAMPOS):
        return MetricsResult(True, data)
    return MetricsResult(False, error=NO_DISPONIBLE)


class MetricsWorker(QThread):
    done = Signal(object)  # MetricsResult

    def __init__(self, desde: str, hasta: str):
        super().__init__()
        self._args = (desde, hasta)

    def run(self) -> None:
        self.done.emit(fetch_metrics(*self._args))
