"""Descarga del PDF de una fuente: GET /documentos/{codigo} del Backend (con la sesión)."""
from __future__ import annotations
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from urllib.parse import quote, urlencode

from models.source import Source
from services import api

MAX_BYTES = 50 * 1024 * 1024
NO_DISPONIBLE = "El documento no está disponible en el servidor."
FALLO = "No se ha podido descargar el documento. Inténtalo de nuevo."
SIMULADO = "El visor de documentos necesita el servidor real: no está disponible en modo simulado."

_RE_VERSION = re.compile(r"@(\d+\.\d+)(?:_|$)")


@dataclass
class Descarga:
    ok: bool
    contenido: bytes = b""
    error: str = ""


def version_citada(fuente: Source) -> str:
    """Versión del documento del que salió el fragmento («HTM240-MNT-001@1.1_…» -> «1.1»)."""
    m = _RE_VERSION.search(fuente.chunk_id)
    return m.group(1) if m else ""


def descargar(fuente: Source) -> Descarga:
    if api.is_mock():
        return Descarga(False, error=SIMULADO)
    if not api.API_URL:
        return Descarga(False, error=api.MISSING_URL)
    if api._insecure():
        return Descarga(False, error="Conexión no segura: fuera de un entorno local se exige HTTPS.")
    consulta = {"obsoleto": "true" if fuente.obsoleto else "false"}
    if version_citada(fuente):
        consulta["version"] = version_citada(fuente)
    url = f"{api.API_URL}/documentos/{quote(fuente.documento, safe='')}?{urlencode(consulta)}"
    peticion = urllib.request.Request(url, headers={"Accept": "application/pdf", **api.auth_headers()})
    try:
        with urllib.request.urlopen(peticion, timeout=api.TIMEOUT_S) as r:
            contenido = r.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            return Descarga(False, error=api.SESSION_EXPIRED)
        return Descarga(False, error=NO_DISPONIBLE if e.code in (404, 422) else FALLO)
    except (urllib.error.URLError, OSError):      # incluye tiempo agotado
        return Descarga(False, error=FALLO)
    if not contenido.startswith(b"%PDF") or len(contenido) > MAX_BYTES:
        return Descarga(False, error=FALLO)
    return Descarga(True, contenido)
