"""Serialización pública y validación compartida de entradas según CTR-004.

Los campos de compatibilidad de A1 son adicionales al formato firmado.
"""

from copy import deepcopy
from dataclasses import asdict, dataclass
import re
from typing import Any

from ..core.errors import CODIGOS_ERROR as CODIGOS_ERROR_CTR004
from ..services.filter_vocab import (
    AGENT1_TIPO_DOCUMENTO,
    VALID_COMPONENTS,
    VALID_DOCUMENT_TYPES,
    adapt_explicit_filters,
)

TEXT_QUERY_FIELDS = ("texto_preprocesado", "texto_busqueda", "query_busqueda")
INTENCIONES_VALIDAS = frozenset(
    {"diagnostico", "procedimiento", "especificacion", "normativa", "mantenimiento", "otro"}
)
TOP_K_MIN = 1
TOP_K_MAX = 200
TOP_K_DEFAULT = 3
INCLUIR_OBSOLETOS_DEFAULT = False
ALLOWED_FILTER_FIELDS = frozenset(
    {"version", "componente", "tipo_documento", "codigos", "incluir_obsoletos"}
)
ESTADOS_RESPUESTA_CTR004 = frozenset(
    {"suficiente", "solo_obsoleto", "ambiguo", "sin_evidencia", "insuficiente", "error"}
)
MODELO_SISTEMA_RE = re.compile(r"\b(?:ThermoDrive\s+)?HTM-?240\b", re.IGNORECASE)
_MODELO_SISTEMA_EXACT_RE = re.compile(r"^(?:ThermoDrive\s+)?HTM-?240$", re.IGNORECASE)


def extract_query_text(query_json: dict[str, Any]) -> tuple[bool, Any]:
    """Extrae el texto de búsqueda siguiendo la prioridad contractual CTR-004."""
    for campo in TEXT_QUERY_FIELDS:
        if campo in query_json:
            return True, query_json[campo]
    return False, None


def validate_ctr004_filters(
    filtros: Any, *, allow_str_codigos: bool = False
) -> dict[str, Any]:
    """Valida y normaliza el bloque ``filtros`` de CTR-004 con criterio único A1/A2."""
    if not isinstance(filtros, dict):
        raise TypeError("El campo 'filtros' debe ser un diccionario.")

    unknown = set(filtros) - ALLOWED_FILTER_FIELDS
    if unknown:
        raise ValueError(f"Campos de filtro no admitidos: {', '.join(sorted(unknown))}")

    for field in ("version", "componente"):
        if field in filtros and filtros[field] is not None and not isinstance(filtros[field], str):
            raise TypeError(f"{field} debe ser cadena o null.")

    if "tipo_documento" in filtros and filtros["tipo_documento"] is not None:
        td = filtros["tipo_documento"]
        if not isinstance(td, (str, list, tuple)):
            raise TypeError("tipo_documento debe ser texto, lista de textos o null.")
        if isinstance(td, str) and not td.strip():
            raise ValueError("tipo_documento no puede estar vacío.")
        if isinstance(td, (list, tuple)):
            if any(not isinstance(x, str) for x in td):
                raise TypeError("tipo_documento debe contener solo textos.")
            if any(not x.strip() for x in td):
                raise ValueError("tipo_documento no puede contener cadenas vacías.")

    if "codigos" in filtros and filtros["codigos"] is not None:
        c = filtros["codigos"]
        allowed_types = (str, list, tuple) if allow_str_codigos else (list, tuple)
        if not isinstance(c, allowed_types):
            raise TypeError(
                "codigos debe ser una lista de cadenas no vacías."
                if not allow_str_codigos
                else "codigos debe ser texto o lista de textos."
            )
        items = [c] if isinstance(c, str) else list(c)
        if isinstance(c, str) and not c.strip():
            raise ValueError("cada código debe ser texto no vacío.")
        if any(not isinstance(x, str) or not x.strip() for x in items):
            raise ValueError("cada código debe ser texto no vacío.")
        for item in items:
            if _MODELO_SISTEMA_EXACT_RE.fullmatch(item.strip()):
                raise ValueError("HTM-240 es el modelo del sistema, no un código técnico.")

    if "incluir_obsoletos" in filtros and filtros["incluir_obsoletos"] is not None:
        if type(filtros["incluir_obsoletos"]) is not bool:
            raise TypeError("incluir_obsoletos debe ser un booleano estricto.")

    adapted, discarded = adapt_explicit_filters(filtros)
    discarded = {
        key: val
        for key, val in discarded.items()
        if not (val is None or (isinstance(val, str) and not val.strip()))
    }
    if discarded:
        raise ValueError(f"Filtros explícitos no admitidos: {', '.join(sorted(discarded))}")

    result: dict[str, Any] = {
        "version": adapted.get("version"),
        "componente": adapted.get("componente"),
        "tipo_documento": adapted.get("tipo_documento"),
        "codigos": adapted.get("codigos", []),
    }
    if "incluir_obsoletos" in adapted:
        result["incluir_obsoletos"] = adapted["incluir_obsoletos"]
    return result


def validate_ctr004_options(
    opciones: Any,
    *,
    default_top_k: int = TOP_K_DEFAULT,
    default_incluir_obsoletos: bool = INCLUIR_OBSOLETOS_DEFAULT,
) -> dict[str, Any]:
    """Valida el bloque ``opciones`` de CTR-004 (top_k en rango e incluir_obsoletos booleano)."""
    if not isinstance(opciones, dict):
        raise TypeError("El campo 'opciones' debe ser un diccionario.")

    top_k = default_top_k
    if "top_k" in opciones:
        raw_top_k = opciones["top_k"]
        if type(raw_top_k) is not int or raw_top_k < TOP_K_MIN or raw_top_k > TOP_K_MAX:
            raise ValueError(
                f"El campo 'top_k' debe ser un entero entre {TOP_K_MIN} y {TOP_K_MAX}."
            )
        top_k = raw_top_k

    incluir_obsoletos = default_incluir_obsoletos
    if "incluir_obsoletos" in opciones:
        raw_obsoletos = opciones["incluir_obsoletos"]
        if type(raw_obsoletos) is not bool:
            raise ValueError("El campo 'incluir_obsoletos' debe ser un booleano estricto.")
        incluir_obsoletos = raw_obsoletos

    return {
        "top_k": top_k,
        "incluir_obsoletos": incluir_obsoletos,
    }


@dataclass
class Evidence:
    chunk_id: str
    score_final: float
    texto: str
    metadatos: dict[str, Any]

    @classmethod
    def from_internal(cls, evidence):
        metadata = deepcopy(evidence['metadata'])
        # Alias interno de la edición documental, ausente en CTR-002.
        metadata.pop('version', None)
        return cls(evidence['chunk_id'], evidence['score_final'], evidence['texto'], metadata)


def public_response(response):
    """Incluye resultados incluso en abstenciones y errores controlados.

    Conserva evidencias/metadata para el consumidor A1 existente. Los dos
    formatos no comparten objetos mutables.
    """
    return {
        **response,
        'resultados': [asdict(Evidence.from_internal(item))
                       for item in response.get('evidencias', [])],
    }


__all__ = [
    "AGENT1_TIPO_DOCUMENTO",
    "ALLOWED_FILTER_FIELDS",
    "CODIGOS_ERROR_CTR004",
    "ESTADOS_RESPUESTA_CTR004",
    "Evidence",
    "INCLUIR_OBSOLETOS_DEFAULT",
    "INTENCIONES_VALIDAS",
    "MODELO_SISTEMA_RE",
    "TEXT_QUERY_FIELDS",
    "TOP_K_DEFAULT",
    "TOP_K_MAX",
    "TOP_K_MIN",
    "VALID_COMPONENTS",
    "VALID_DOCUMENT_TYPES",
    "extract_query_text",
    "public_response",
    "validate_ctr004_filters",
    "validate_ctr004_options",
]
