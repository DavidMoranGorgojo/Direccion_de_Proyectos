"""
AGENTE 1 (Conversacional y Preprocesamiento) — Reto IA Automoción
==================================================================
Versión corregida según revisión de código (PR).
Correcciones bloqueantes (1-7) y mejoras de robustez:
  1. Regex REF: exige dígitos para no romper palabras como 'refrigerante' o 'referencia'.
  2. Regex DTC: insensible a falsos positivos como 'Clase C 2019' y normaliza 'p0301' a 'P0301'.
  3. Regex versión: no rompe modelos ni cilindradas tipo 'Golf V 1.9 TDI'.
  4. Saludos: 'buenas tardes' y 'buenos días/dias' se limpian completamente (alternativas largas primero).
  5. max_tokens=512 y captura de JSON truncado/malformado como error (no aclaración).
  6. Simulador Agente 2 tolerante a valores null en filtros y query_busqueda.
  7. Validación estricta del esquema Query JSON (Pydantic / esquema formal CTR-004).
"""

import os
import re
import json
import time
import uuid
import logging
import math
import unicodedata
from contextlib import contextmanager
import urllib.request
import urllib.error
from typing import Dict, Any, List, Optional

# ============================================================================
# CONFIGURACIÓN Y LOGGING
# ============================================================================
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)
logger = logging.getLogger("Agente1")

OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434/v1")
MODELO_LLM = os.environ.get("OLLAMA_MODEL", "qwen2.5:14b")
OLLAMA_REASONING_EFFORT = os.environ.get("OLLAMA_REASONING_EFFORT", "none").strip()

try:
    from openai import OpenAI
except ImportError:
    OpenAI = None

try:
    from .cliente_cluster import (
        ClienteClusterLegio,
        ROL_RAPIDO,
        ROL_POTENTE,
        ROLES_VALIDOS,
        TunelClusterError,
        AutenticacionClusterError,
        TimeoutClusterError,
        ModeloNoValidoError,
        resolver_api_key,
    )
except ImportError:
    try:
        from Agents.agente1.cliente_cluster import (
            ClienteClusterLegio,
            ROL_RAPIDO,
            ROL_POTENTE,
            ROLES_VALIDOS,
            TunelClusterError,
            AutenticacionClusterError,
            TimeoutClusterError,
            ModeloNoValidoError,
            resolver_api_key,
        )
    except ImportError:
        ClienteClusterLegio = None

# Contrato CTR-004 compartido con Agente 2 (única fuente de verdad cuando Agent_2 está disponible).
try:
    from ..Agent_2.src.models.ctr_004 import (
        AGENT1_TIPO_DOCUMENTO,
        INCLUIR_OBSOLETOS_DEFAULT,
        INTENCIONES_VALIDAS as _CTR004_INTENCIONES_VALIDAS,
        MODELO_SISTEMA_RE,
        TOP_K_DEFAULT,
        TOP_K_MAX,
        TOP_K_MIN,
        VALID_COMPONENTS,
        VALID_DOCUMENT_TYPES,
        extract_query_text,
        validate_ctr004_filters,
        validate_ctr004_options,
    )
    from ..Agent_2.src.services.filters import (
        COMPONENT_ALIASES,
        DOCUMENT_TYPE_ALIASES,
        normalize_component,
        normalize_key,
        normalize_version,
    )
    _HAS_SHARED_CTR004 = True
except ImportError:
    try:
        from Agents.Agent_2.src.models.ctr_004 import (
            AGENT1_TIPO_DOCUMENTO,
            INCLUIR_OBSOLETOS_DEFAULT,
            INTENCIONES_VALIDAS as _CTR004_INTENCIONES_VALIDAS,
            MODELO_SISTEMA_RE,
            TOP_K_DEFAULT,
            TOP_K_MAX,
            TOP_K_MIN,
            VALID_COMPONENTS,
            VALID_DOCUMENT_TYPES,
            extract_query_text,
            validate_ctr004_filters,
            validate_ctr004_options,
        )
        from Agents.Agent_2.src.services.filters import (
            COMPONENT_ALIASES,
            DOCUMENT_TYPE_ALIASES,
            normalize_component,
            normalize_key,
            normalize_version,
        )
        _HAS_SHARED_CTR004 = True
    except ImportError:
        _HAS_SHARED_CTR004 = False
        VALID_COMPONENTS = {
            "motor", "bateria", "electronica_potencia", "refrigeracion",
            "calefaccion", "control_tcu", "sistema", "general", "seguridad",
        }
        VALID_DOCUMENT_TYPES = {
            "codigo_averia", "mantenimiento", "catalogo", "boletin",
            "manual", "procedimiento", "diagnostico", "advertencia",
            "seguridad", "operacion", "casos_servicio", "esquemas", "diccionario",
        }
        AGENT1_TIPO_DOCUMENTO = {
            "manual": "manual",
            "procedimiento": "procedimiento",
            "ficha_tecnica": "catalogo",
        }
        COMPONENT_ALIASES = {k: k for k in VALID_COMPONENTS}
        DOCUMENT_TYPE_ALIASES = {k: k for k in VALID_DOCUMENT_TYPES}
        TOP_K_MIN = 1
        TOP_K_MAX = 200
        TOP_K_DEFAULT = 3
        INCLUIR_OBSOLETOS_DEFAULT = False
        _CTR004_INTENCIONES_VALIDAS = frozenset({
            "diagnostico", "procedimiento", "especificacion",
            "normativa", "mantenimiento", "otro",
        })
        MODELO_SISTEMA_RE = re.compile(r"\b(?:ThermoDrive\s+)?HTM-?240\b", re.IGNORECASE)

        def normalize_key(value: str) -> str:
            decomposed = unicodedata.normalize("NFD", value.casefold())
            without_accents = "".join(c for c in decomposed if unicodedata.category(c) != "Mn")
            return re.sub(r"[\s\-]+", "_", without_accents.strip()).strip("_")

        def normalize_version(value):
            if value is None:
                return None
            if not isinstance(value, str):
                raise TypeError("version debe ser texto o None.")
            value = value.strip()
            if not value:
                return None
            m = re.fullmatch(r"[Vv]?(\d+)\.(\d+)", value)
            return f"V{int(m.group(1))}.{int(m.group(2))}" if m else value

        def normalize_component(value):
            if value is None:
                return None
            if not isinstance(value, str):
                raise TypeError("componente debe ser texto o None.")
            value = value.strip()
            if not value:
                return None
            key = normalize_key(value)
            return COMPONENT_ALIASES.get(key, key)

        def extract_query_text(query_json):
            for campo in ("texto_preprocesado", "texto_busqueda", "query_busqueda"):
                if campo in query_json:
                    return True, query_json[campo]
            return False, None

        def validate_ctr004_filters(filtros, *, allow_str_codigos=False):
            if not isinstance(filtros, dict):
                raise TypeError("filtros debe ser un diccionario")
            codigos = filtros.get("codigos", [])
            if codigos is None:
                codigos = []
            if not isinstance(codigos, list) or any(not isinstance(c, str) or not c.strip() for c in codigos):
                raise ValueError("codigos debe ser una lista de cadenas no vacías")
            return {
                "version": normalize_version(filtros.get("version")),
                "componente": normalize_component(filtros.get("componente")),
                "tipo_documento": filtros.get("tipo_documento"),
                "codigos": list(dict.fromkeys(c.strip() for c in codigos)),
            }

        def validate_ctr004_options(opciones, *, default_top_k=TOP_K_DEFAULT, default_incluir_obsoletos=INCLUIR_OBSOLETOS_DEFAULT):
            if not isinstance(opciones, dict):
                raise TypeError("opciones debe ser un diccionario")
            top_k = opciones.get("top_k", default_top_k)
            obs = opciones.get("incluir_obsoletos", default_incluir_obsoletos)
            if type(top_k) is not int or top_k < TOP_K_MIN or top_k > TOP_K_MAX:
                raise ValueError("top_k fuera de rango")
            if type(obs) is not bool:
                raise ValueError("incluir_obsoletos debe ser booleano")
            return {"top_k": top_k, "incluir_obsoletos": obs}

# ============================================================================
# 1. ESQUEMA FORMAL DEL QUERY JSON (CTR-004)
# ============================================================================
INTENCIONES_VALIDAS = set(_CTR004_INTENCIONES_VALIDAS)
TIPOS_DOC_VALIDOS = set(VALID_DOCUMENT_TYPES) | {None}

MAPA_SINONIMOS_INTENCION = {
    "fallo": "diagnostico", "averia": "diagnostico", "analizar_fallo": "diagnostico",
    "codigo_error": "diagnostico", "sintoma": "diagnostico", "dtc": "diagnostico",
    "montaje": "procedimiento", "manual_montaje": "procedimiento", "desmontaje": "procedimiento",
    "instalacion": "procedimiento", "sustitucion": "procedimiento", "cambio": "procedimiento",
    "reparacion": "procedimiento", "paso_a_paso": "procedimiento", "proceso": "procedimiento",
    "par": "especificacion", "par_apriete": "especificacion", "tolerancia": "especificacion",
    "presion": "especificacion", "capacidad": "especificacion", "medidas": "especificacion",
    "temperatura": "especificacion",
    "revision": "mantenimiento", "intervalo": "mantenimiento", "servicio": "mantenimiento",
    "norma": "normativa", "seguridad": "normativa"
}

def normalizar_intencion(v: Any) -> str:
    """Mapea de forma robusta intenciones sinónimas al conjunto estricto de CTR-004."""
    if not isinstance(v, str) or not v.strip():
        raise ValueError("intencion debe ser una cadena no vacía")
    v_clean = v.strip().lower()
    if v_clean in INTENCIONES_VALIDAS:
        return v_clean
    if v_clean in MAPA_SINONIMOS_INTENCION:
        return MAPA_SINONIMOS_INTENCION[v_clean]
    for k, target in MAPA_SINONIMOS_INTENCION.items():
        if k in v_clean:
            return target
    raise ValueError(f"Intención '{v}' inválida. Debe ser una de {INTENCIONES_VALIDAS}.")


def normalizar_tipo_documento(v: Any) -> Optional[Any]:
    """Mapea tipos de documento variantes al conjunto canónico compatible con Agente 2 (CTR-004)."""
    if v is None:
        return None
    if isinstance(v, (list, tuple)):
        if len(v) == 0:
            return None
        normalizados = []
        for item in v:
            canon = normalizar_tipo_documento(item)
            if isinstance(canon, str) and canon not in normalizados:
                normalizados.append(canon)
        if not normalizados:
            return None
        return normalizados[0] if len(normalizados) == 1 else normalizados
    if not isinstance(v, str):
        raise ValueError("tipo_documento debe ser cadena, lista o null")
    if not v.strip():
        raise ValueError("tipo_documento no puede estar vacío")

    key = normalize_key(v)
    translated = DOCUMENT_TYPE_ALIASES.get(key, key)
    translated = AGENT1_TIPO_DOCUMENTO.get(translated, translated)
    if translated in VALID_DOCUMENT_TYPES:
        return translated
    raise ValueError(f"Tipo de documento '{v}' no admitido en CTR-004.")

try:
    from typing import Union
    from pydantic import BaseModel, Field, field_validator

    class FiltrosQuerySchema(BaseModel):
        version: Optional[str] = Field(default=None)
        componente: Optional[str] = Field(default=None)
        tipo_documento: Optional[Union[str, List[str]]] = Field(default=None)
        codigos: List[str] = Field(default_factory=list)

        @field_validator("version", mode="before")
        @classmethod
        def validar_version(cls, v):
            return validate_ctr004_filters({"version": v})["version"]

        @field_validator("componente", mode="before")
        @classmethod
        def validar_componente(cls, v):
            return validate_ctr004_filters({"componente": v})["componente"]

        @field_validator("tipo_documento", mode="before")
        @classmethod
        def validar_tipo_doc(cls, v):
            return validate_ctr004_filters({"tipo_documento": v})["tipo_documento"]

        @field_validator("codigos", mode="before")
        @classmethod
        def validar_codigos(cls, v):
            return validate_ctr004_filters({"codigos": v}, allow_str_codigos=False)["codigos"]

    class OpcionesQuerySchema(BaseModel):
        top_k: int = Field(default=TOP_K_DEFAULT, ge=TOP_K_MIN, le=TOP_K_MAX)
        incluir_obsoletos: bool = Field(default=INCLUIR_OBSOLETOS_DEFAULT)

    class QueryJSONSchema(BaseModel):
        trace_id: str = Field(default_factory=lambda: f"t-{uuid.uuid4().hex[:6]}")
        conversacion_id: str = Field(default="c-0001")
        texto_busqueda: str = Field(...)
        pregunta_original: str = Field(...)
        intencion: str = Field(...)
        filtros: FiltrosQuerySchema = Field(default_factory=FiltrosQuerySchema)
        opciones: OpcionesQuerySchema = Field(default_factory=OpcionesQuerySchema)

        @field_validator("texto_busqueda")
        @classmethod
        def validar_query(cls, v):
            if not isinstance(v, str) or not v.strip():
                raise ValueError("El campo 'texto_busqueda' no puede estar vacío.")
            return v.strip()

        @field_validator("intencion", mode="before")
        @classmethod
        def validar_intencion(cls, v):
            return normalizar_intencion(v)

    HAS_PYDANTIC = True

except ImportError:
    HAS_PYDANTIC = False


def validar_esquema_query_json(datos: Any) -> tuple[bool, Optional[str], Optional[Dict[str, Any]]]:
    """
    Valida exhaustivamente la estructura y campos del Query JSON según CTR-004
    reutilizando el validador compartido con Agente 2.
    """
    if not isinstance(datos, dict):
        return False, "La respuesta no es un diccionario JSON.", None

    # Una única normalización antes del validador opcional: mismo contrato sin SDK.
    try:
        tiene_texto, texto = extract_query_text(datos)
        if not tiene_texto or not isinstance(texto, str) or not texto.strip():
            raise ValueError("texto_busqueda debe ser una cadena no vacía")
        pregunta = datos.get("pregunta_original", texto)
        trace = datos.get("trace_id", f"t-{uuid.uuid4().hex[:6]}")
        conv = datos.get("conversacion_id", "c-0001")
        for nombre, valor in (("pregunta_original", pregunta), ("trace_id", trace),
                              ("conversacion_id", conv)):
            if not isinstance(valor, str) or not valor.strip():
                raise ValueError(f"{nombre} debe ser una cadena no vacía")
        filtros = datos.get("filtros", {})
        opciones = datos.get("opciones", {})
        filtros_limpios = validate_ctr004_filters(filtros, allow_str_codigos=False)
        filtros_schema = {
            "version": filtros_limpios.get("version"),
            "componente": filtros_limpios.get("componente"),
            "tipo_documento": filtros_limpios.get("tipo_documento"),
            "codigos": filtros_limpios.get("codigos", []),
        }
        opciones_limpias = validate_ctr004_options(
            opciones,
            default_top_k=TOP_K_DEFAULT,
            default_incluir_obsoletos=INCLUIR_OBSOLETOS_DEFAULT,
        )
        limpio = {
            "trace_id": trace, "conversacion_id": conv,
            "texto_busqueda": texto.strip(), "pregunta_original": pregunta.strip(),
            "intencion": normalizar_intencion(datos.get("intencion")),
            "filtros": filtros_schema,
            "opciones": opciones_limpias,
        }
        if HAS_PYDANTIC:
            limpio = QueryJSONSchema(**limpio).model_dump()
        return True, None, limpio
    except (ValueError, TypeError) as exc:
        return False, f"Query JSON inválido: {exc}", None



# ============================================================================
# 2. MÓDULO DE PREPROCESAMIENTO Y NORMALIZACIÓN (A1-01 y A1-10)
# ============================================================================
class PreprocesadorAutomocion:
    """
    Limpia ruido, normaliza identificadores técnicos con regex robustas
    y enriquece síntomas sin sustituciones destructivas.
    """

    # Enriquecimiento de síntomas sin sesgar ni perder las palabras originales
    DICCIONARIO_SINTOMAS = {
        "tirones": "fallo de encendido / discontinuidad de par",
        "clac clac": "holgura mecánica / ruido de articulación",
        "humo blanco": "consumo de líquido refrigerante",
        "humo negro": "defecto de inyección diésel / exceso de combustible",
        "pedal esponjoso": "presencia de aire en circuito hidráulico de frenos",
        "no arranca": "fallo en circuito de arranque / inmovilizador activo",
        "testigo motor": "código DTC almacenado en ECU / aviso MIL",
        "calentamiento": "temperatura de refrigerante fuera de rango",
    }

    # BLOQUEANTE 4: Alternativas largas primero y aceptación de días/dias
    PATRON_SALUDO_INICIO = re.compile(
        r'^(?:buenos\s+d[ií]as|buenas\s+tardes|buenas\s+noches|saludos|buenas|hola|hey)(?!\w)[,\s!.]*',
        re.IGNORECASE
    )
    PATRON_CORTESIA_INICIO = re.compile(
        r'^(?:por\s+favor|podr[ií]as\s+decirme|quisiera\s+saber|necesito\s+saber)[,\s]*',
        re.IGNORECASE
    )
    PATRON_CORTESIA_INTERNA = re.compile(
        r'\b(?:muchas\s+gracias|gracias|por\s+favor)\b',
        re.IGNORECASE
    )

    # BLOQUEANTE 1: Exige que el identificador REF contenga al menos un dígito
    # Evita corromper 'refrigerante', 'referencia', 'refuerzo', etc.
    RE_REF = re.compile(r'\bREF[-\s]?(?=[A-Za-z0-9]*\d)([A-Za-z0-9]+)\b', re.IGNORECASE)

    # Identificación de modelo del sistema (ThermoDrive HTM-240 nunca es versión ni código DTC/CMP)
    RE_MODELO_SISTEMA = re.compile(
        r'\b(?:ThermoDrive\s+)?HTM[-\s]?240(?!(?:[-\s]?(?:DTC|MNT|CAT|BOL|MAN|OPE|PRC|DIA|ADV|SEG|HIS|ESQ|DIC)|\d))\b',
        re.IGNORECASE,
    )

    # Códigos documentales completos (ej. HTM240-CAT-001, HTM240-PRC-003@1.0)
    RE_DOC_COMPLETO = re.compile(
        r'\bHTM[-\s]?240[-\s]?(DTC|MNT|CAT|BOL|MAN|OPE|PRC|DIA|ADV|SEG|HIS|ESQ|DIC)[-\s]?(\d{3})(?:@([vV]?\d+(?:\.\d+)*))?\b',
        re.IGNORECASE,
    )

    # Componentes, circuitos y testigos del corpus (ej. CMP-08, CMP-17-B, CIR-01, TES-01)
    RE_ENTIDAD_CORPUS = re.compile(
        r'(?<![A-Za-z0-9])(CMP|CIR|TES)[-\s]?(\d{2})(?:-([A-Z]))?(?![A-Za-z0-9])',
        re.IGNORECASE,
    )

    # Códigos documentales cortos con guion o espacio en prefijos inequívocos
    RE_DOC_CORTO_GUION = re.compile(
        r'(?<![A-Za-z0-9])(?<!HTM240-)(DTC|MNT|CAT|BOL|MAN|OPE|PRC|DIA|ADV|SEG|HIS|ESQ|DIC)-(\d{3})(?:@([vV]?\d+(?:\.\d+)*))?(?![A-Za-z0-9])',
        re.IGNORECASE,
    )
    RE_DOC_CORTO_ESPACIO = re.compile(
        r'(?<![A-Za-z0-9])(PRC|BOL|DTC|MNT|CAT)\s+(\d{3})(?![A-Za-z0-9])',
        re.IGNORECASE,
    )

    # Versiones de documento (ej. PRC-003@1.0, PRC-003 v1.0, edición 1.0)
    RE_VERSION_DOCUMENTO = re.compile(
        r'(?:(?<![A-Za-z0-9])(?:HTM240-)?(?:DTC|MNT|CAT|BOL|MAN|OPE|PRC|DIA|ADV|SEG|HIS|ESQ|DIC)-\d{3}'
        r'(?:\s*@|\s+[vV]|\s+versi[oó]n\s+)[vV]?(\d+(?:\.\d+)*)\b'
        r'|\b(?:edici[oó]n|versi[oó]n\s+del\s+documento|versi[oó]n\s+documental)\s*[vV]?(\d+(?:\.\d+)*)\b)',
        re.IGNORECASE,
    )

    # Códigos HTM de 4 dígitos (ej. HTM-0103, HTM-0142; excluye HTM-240 de 3 dígitos)
    RE_HTM = re.compile(r'\bHTM[-\s]?(\d{4})\b', re.IGNORECASE)

    # BLOQUEANTE 2: Códigos DTC estándar (P, C, B, U seguidos de 4 dígitos exactos sin espacio)
    # No afecta a 'Clase C 2019' ni a 'Serie B 2015', y normaliza 'p0301' a 'P0301'
    RE_DTC = re.compile(r'\b([pcbuPCBU]\d{4})\b')

    # BLOQUEANTE 3: Solo normaliza versiones cuando van precedidas explícitamente de versión/version/ver.
    # No modifica 'Golf V 1.9 TDI' ni motores 'V6'/'V8'
    RE_VERSION = re.compile(r'\b(?:versión|version|ver\.)\s*([vV]?\d+(?:\.\d+)*)\b', re.IGNORECASE)

    # Patrón para extracción determinista de todos los códigos e identificadores del corpus
    PATRON_EXTRACCION_CODIGOS = re.compile(
        r'(?<![A-Za-z0-9])(?:'
        r'HTM240-(?:DTC|MNT|CAT|BOL|MAN|OPE|PRC|DIA|ADV|SEG|HIS|ESQ|DIC)-\d{3}'
        r'|HTM-\d{4}'
        r'|(?:CMP|CIR|TES)-\d{2}(?:-[A-Z])?'
        r'|(?<!HTM240-)(?:DTC|MNT|CAT|BOL|MAN|OPE|PRC|DIA|ADV|SEG|HIS|ESQ|DIC)-\d{3}'
        r'|REF-[A-Za-z0-9]*\d[A-Za-z0-9]*'
        r'|[PCBU]\d{4}'
        r')(?![A-Za-z0-9])'
    )
    PATRON_EXTRACCION_VERSIONES = re.compile(r'\bV\d+(?:\.\d+)*\b', re.IGNORECASE)

    @classmethod
    def procesar(cls, texto_usuario: str) -> Dict[str, Any]:
        """
        Ejecuta el pipeline de preprocesamiento sobre el texto y separa entidades técnicas.
        """
        if not isinstance(texto_usuario, str):
            raise ValueError('La consulta debe ser texto')
        texto = texto_usuario.strip()

        # 1. Limpieza de saludos iniciales y cortesía (BLOQUEANTE 4)
        texto = cls.PATRON_SALUDO_INICIO.sub('', texto).strip()
        texto = cls.PATRON_CORTESIA_INICIO.sub('', texto).strip()
        texto = cls.PATRON_CORTESIA_INTERNA.sub('', texto).strip()

        # 2. Normalización de REF con lookahead de dígitos (BLOQUEANTE 1)
        texto = cls.RE_REF.sub(lambda m: f"REF-{m.group(1).upper()}", texto)

        # 3. Normalización de identificadores documentales y entidades del corpus real
        texto = cls.RE_DOC_COMPLETO.sub(
            lambda m: f"HTM240-{m.group(1).upper()}-{m.group(2)}"
            + (f"@{m.group(3)}" if m.group(3) else ""),
            texto,
        )
        texto = cls.RE_ENTIDAD_CORPUS.sub(
            lambda m: f"{m.group(1).upper()}-{m.group(2)}"
            + (f"-{m.group(3).upper()}" if m.group(3) else ""),
            texto,
        )
        texto = cls.RE_DOC_CORTO_GUION.sub(
            lambda m: f"{m.group(1).upper()}-{m.group(2)}"
            + (f"@{m.group(3)}" if m.group(3) else ""),
            texto,
        )
        texto = cls.RE_DOC_CORTO_ESPACIO.sub(
            lambda m: f"{m.group(1).upper()}-{m.group(2)}",
            texto,
        )

        # 4. Normalización de HTM (4 dígitos)
        texto = cls.RE_HTM.sub(r'HTM-\1', texto)

        # 5. Normalización de DTCs pasando a mayúsculas sin tocar años (BLOQUEANTE 2)
        texto = cls.RE_DTC.sub(lambda m: m.group(1).upper(), texto)

        # Identificar spans de versiones documentales antes y después de normalizar
        doc_spans_pre = [m.span() for m in cls.RE_VERSION_DOCUMENTO.finditer(texto)]
        versiones_explicitas = [
            "V" + m.group(1).lstrip("vV")
            for m in cls.RE_VERSION.finditer(texto)
            if not any(s <= m.start() and m.end() <= e for s, e in doc_spans_pre)
        ]

        # 6. Normalización de versión solo con prefijo explícito (BLOQUEANTE 3)
        texto = cls.RE_VERSION.sub(lambda m: 'V' + m.group(1).lstrip('vV'), texto)

        # 7. Mapeo no destructivo de síntomas
        for coloquial, formal in cls.DICCIONARIO_SINTOMAS.items():
            if re.search(r'\b' + re.escape(coloquial) + r'\b', texto, re.IGNORECASE):
                texto = re.sub(
                    r'\b' + re.escape(coloquial) + r'\b',
                    f"{coloquial} ({formal})",
                    texto,
                    flags=re.IGNORECASE
                )

        texto = re.sub(r'\s+', ' ', texto).strip()

        # 8. Extracción determinista de códigos, modelos y separación versión vehículo vs documento
        codigos_raw = cls.PATRON_EXTRACCION_CODIGOS.findall(texto)
        codigos_detectados = list(
            dict.fromkeys(
                c.upper()
                for c in codigos_raw
                if not re.fullmatch(r"HTM-?240", c, re.IGNORECASE)
            )
        )

        modelos_sistema = list(
            dict.fromkeys("HTM-240" for _ in cls.RE_MODELO_SISTEMA.finditer(texto))
        )

        doc_version_matches = list(cls.RE_VERSION_DOCUMENTO.finditer(texto))
        doc_spans = [m.span() for m in doc_version_matches]
        versiones_documento = list(
            dict.fromkeys(
                (m.group(1) or m.group(2)).lstrip("vV")
                for m in doc_version_matches
                if (m.group(1) or m.group(2))
            )
        )

        versiones_detectadas = []
        for match in cls.PATRON_EXTRACCION_VERSIONES.finditer(texto):
            v_norm = match.group(0).upper()
            if any(s <= match.start() and match.end() <= e for s, e in doc_spans):
                continue
            if v_norm in {"V6", "V8"} and v_norm not in versiones_explicitas:
                continue
            if v_norm not in versiones_detectadas:
                versiones_detectadas.append(v_norm)

        componentes_id = [c for c in codigos_detectados if c.startswith("CMP-")]
        circuitos_id = [c for c in codigos_detectados if c.startswith("CIR-")]
        procedimientos_id = [
            c for c in codigos_detectados if re.match(r"^(?:HTM240-)?PRC-\d{3}$", c)
        ]
        testigos_id = [c for c in codigos_detectados if c.startswith("TES-")]
        codigos_dtc = [
            c for c in codigos_detectados
            if re.match(r"^(?:HTM-\d{4}|[PCBU]\d{4})$", c)
        ]
        referencias_documentales = [
            c for c in codigos_detectados
            if re.match(r"^(?:HTM240-)?(?:DTC|MNT|CAT|BOL|MAN|OPE|PRC|DIA|ADV|SEG|HIS|ESQ|DIC)-\d{3}$", c)
        ]

        return {
            "texto_procesado": texto if texto else texto_usuario.strip(),
            "codigos_detectados": codigos_detectados,
            "versiones_detectadas": versiones_detectadas,
            "entidades": {
                "modelos_sistema": modelos_sistema,
                "versiones_vehiculo": versiones_detectadas,
                "versiones_documento": versiones_documento,
                "componentes_id": componentes_id,
                "circuitos_id": circuitos_id,
                "procedimientos_id": procedimientos_id,
                "referencias_documentales": referencias_documentales,
                "codigos_dtc": codigos_dtc,
                "testigos_id": testigos_id,
            },
        }


# ============================================================================
# 3. PROMPT DEL SISTEMA CON FEW-SHOTS (CTR-004)
# ============================================================================
SYSTEM_PROMPT_AGENTE1 = """
Eres el Agente 1 (Orquestador) de un sistema RAG técnico para el sistema térmico automotriz ThermoDrive HTM-240.
Tu objetivo es analizar la consulta del usuario y clasificarla:

1. INVÁLIDA: Si la consulta no trata sobre el sistema térmico automotriz o es ajena a la documentación técnica (recetas, finanzas, ocio, saludos vacíos).
   -> Responde exactamente la palabra: INVALIDA
2. INCOMPLETA: Si faltan datos clave (por ejemplo pregunta un síntoma genérico sin identificar componente, código o pregunta concreta).
   -> Responde con una pregunta breve de aclaración técnica en texto plano.
3. VÁLIDA: Si contiene el detalle técnico buscado sobre el vehículo/sistema o componente.
   -> Responde ÚNICAMENTE con un JSON válido conforme al contrato CTR-004.

REGLAS ESTRICTAS DE FILTROS CTR-004:
- "intencion": exactamente una de ["diagnostico", "procedimiento", "especificacion", "mantenimiento", "normativa", "otro"].
- "texto_busqueda": términos técnicos esenciales de búsqueda en español (conserva palabras como "termostato", "apertura", "temperatura", códigos y referencias).
- Modelo vs versión: "ThermoDrive HTM-240" / "HTM-240" es el NOMBRE DEL MODELO DEL SISTEMA. NUNCA pongas "HTM-240" en "filtros.version" ni en "filtros.codigos".
- "filtros.version": SOLO la versión explícita del vehículo ("V1.0", "V1.1" o "V2.0") si el usuario la indica; en caso contrario null. Nunca pongas versiones de documento (ej. PRC-003@1.0).
- "filtros.componente": SOLO un subsistema del conjunto cerrado ["motor", "bateria", "electronica_potencia", "refrigeracion", "calefaccion", "control_tcu", "sistema", "general", "seguridad"] cuando el usuario mencione explícitamente ese subsistema; en caso contrario null. NUNCA pongas nombres de piezas concretas ("termostato", "culata", "bomba", "radiador", "encendido / inyección"): déjalos en "texto_busqueda" y pon su código (CMP-xx, CIR-xx) en "filtros.codigos".
- "filtros.tipo_documento": SOLO si el usuario pide explícitamente un tipo de documento de ["manual", "procedimiento", "boletin", "catalogo", "mantenimiento", "codigo_averia", "diagnostico", "advertencia", "seguridad", "operacion", "casos_servicio", "esquemas", "diccionario"]; en caso contrario null. NO supongas "ficha_tecnica" ni "manual" por defecto.
- "filtros.codigos": lista con todos los identificadores técnicos exactos citados por el usuario (ej. ["CMP-08"], ["HTM-0142"], ["CIR-01"], ["PRC-003"], ["BOL-002"], ["TES-01"], ["HTM240-CAT-001"]), o [] si no aparece ninguno.
- "opciones": {"top_k": 3, "incluir_obsoletos": false}. Mantén "incluir_obsoletos": false salvo que el usuario pida explícitamente documentación obsoleta, sustituida o ediciones anteriores.

EJEMPLO 1 (Especificación con identificador de componente y modelo de sistema):
Usuario: "¿Cuál es la temperatura nominal de apertura del termostato CMP-08 del ThermoDrive HTM-240?"
Respuesta:
{
  "texto_busqueda": "temperatura nominal apertura termostato CMP-08 ThermoDrive HTM-240",
  "intencion": "especificacion",
  "filtros": {
    "version": null,
    "componente": null,
    "tipo_documento": null,
    "codigos": ["CMP-08"]
  },
  "opciones": {
    "top_k": 3,
    "incluir_obsoletos": false
  }
}

EJEMPLO 2 (Diagnóstico con código DTC, subsistema y versión explícita):
Usuario: "Tengo el fallo HTM-0142 en el circuito de batería en la V1.1"
Respuesta:
{
  "texto_busqueda": "fallo HTM-0142 circuito bateria V1.1",
  "intencion": "diagnostico",
  "filtros": {
    "version": "V1.1",
    "componente": "bateria",
    "tipo_documento": null,
    "codigos": ["HTM-0142"]
  },
  "opciones": {
    "top_k": 3,
    "incluir_obsoletos": false
  }
}

EJEMPLO 3 (Documento solicitado explícitamente):
Usuario: "Qué cambios introduce el boletín BOL-002 sobre la corriente de la bomba auxiliar"
Respuesta:
{
  "texto_busqueda": "boletin BOL-002 corriente bomba auxiliar",
  "intencion": "otro",
  "filtros": {
    "version": null,
    "componente": null,
    "tipo_documento": "boletin",
    "codigos": ["BOL-002"]
  },
  "opciones": {
    "top_k": 3,
    "incluir_obsoletos": false
  }
}

EJEMPLO 4 (Consulta incompleta):
Usuario: "Cuál es el par de apriete?"
Respuesta:
¿De qué componente o sección del sistema ThermoDrive HTM-240 necesitas consultar el par de apriete?
"""


# ============================================================================
# 4. AGENTE 1: CLIENTE LLM Y ORQUESTACIÓN (A1-02, A1-03, A1-04)
# ============================================================================
_RE_SOLICITUD_OBSOLETOS = re.compile(
    r"(?:\b(?:obsolet[oa]s?|sustituid[oa]s?|hist[oó]ric[oa]s?|descatalogad[oa]s?|reemplazad[oa]s?|"
    r"versi[oó]n\s+anterior|edici[oó]n\s+anterior|versiones\s+anteriores|ediciones\s+anteriores|"
    r"antigu[oa]s?)\b|(?:MNT-001|PRC-003)\s*(?:@|\s+[vV])\s*1\.0\b)",
    re.IGNORECASE,
)

_DOCS_EXPLICITOS_RE = re.compile(
    r"\b(?:manual(?:es)?(?:\s+de\s+(?:taller|servicio))?|gu[ií]a|procedimientos?|bolet[ií]n|boletines|"
    r"cat[aá]logo(?:s)?(?:\s+de\s+piezas)?|ficha\s+t[eé]cnica|plan(?:es)?\s+de\s+mantenimiento|"
    r"mantenimiento|c[oó]digos?\s+de\s+aver[ií]a|dtc|[aá]rbol(?:es)?\s+de\s+diagn[oó]stico|"
    r"advertencias?|testigos?|documento\s+de\s+seguridad|seguridad|casos?\s+de\s+servicio|"
    r"historial|esquemas?\s+el[eé]ctricos?|diccionario\s+t[eé]cnico|glosario)\b",
    re.IGNORECASE,
)


def _usuario_menciona_componente(contexto_usuario: str, canonical: str) -> bool:
    """Comprueba si el contexto del usuario nombra explícitamente un subsistema canónico."""
    norm_ctx = normalize_key(contexto_usuario or "")
    if not norm_ctx:
        return False
    aliases = [
        alias for alias, target in COMPONENT_ALIASES.items()
        if target == canonical
    ]
    if canonical in VALID_COMPONENTS and canonical not in aliases:
        aliases.append(canonical)
    mencionado = any(
        re.search(rf"(?:^|_){re.escape(alias)}(?:_|$)", norm_ctx) is not None
        for alias in aliases
    )
    if not mencionado:
        return False
    # Evitar falsos positivos cuando "motor" acompaña a otro subsistema/ventilador.
    if canonical == "motor":
        explicit_motor = any(
            re.search(rf"(?:^|_){re.escape(a)}(?:_|$)", norm_ctx) is not None
            for a in ("circuito_motor", "circuito_de_motor", "circuito_del_motor")
        )
        if not explicit_motor and (
            re.search(r"(?:^|_)electroventilador(?:es)?(?:_|$)", norm_ctx)
            or re.search(r"(?:^|_)bateria(?:s)?(?:_|$)", norm_ctx)
        ):
            return False
    return True


def _usuario_menciona_tipo_documento(contexto_usuario: str) -> bool:
    """Comprueba si el usuario solicitó explícitamente un tipo de documento."""
    return bool(_DOCS_EXPLICITOS_RE.search(contexto_usuario or ""))


def _sanear_borrador_llm(
    query_dict: Dict[str, Any],
    datos_prep: Dict[str, Any],
    contexto_usuario: str,
) -> tuple[Dict[str, Any], list[str]]:
    """Alinea determinísticamente el borrador JSON del LLM con el corpus real y CTR-004."""
    saneamientos: list[str] = []
    filtros = dict(query_dict["filtros"])
    entidades = datos_prep.get("entidades", {})
    codigos_detectados = list(datos_prep.get("codigos_detectados", []))
    versiones_vehiculo = list(datos_prep.get("versiones_detectadas", []))
    versiones_doc = {
        v.lstrip("vV") for v in entidades.get("versiones_documento", []) if isinstance(v, str)
    }

    # 1. Texto de búsqueda: aceptar texto_preprocesado / texto_busqueda / query_busqueda
    tiene_texto, raw_texto = extract_query_text(query_dict)
    if tiene_texto and isinstance(raw_texto, str) and "texto_busqueda" not in query_dict:
        query_dict["texto_busqueda"] = raw_texto

    # 2. Códigos: eliminar falsos códigos de modelo (HTM-240) y fusionar con extracción determinista
    codigos_clean: list[str] = []
    for item in filtros.get("codigos") or []:
        c_strip = item.strip()
        if not c_strip:
            codigos_clean.append(item)
            continue
        if re.fullmatch(r"(?:ThermoDrive\s+)?HTM[-\s]?240", c_strip, re.IGNORECASE):
            saneamientos.append("eliminado_modelo_de_codigos")
            continue
        if c_strip not in codigos_clean:
            codigos_clean.append(c_strip)

    for code in codigos_detectados:
        if code not in codigos_clean:
            codigos_clean.append(code)
    filtros["codigos"] = codigos_clean

    # Preservar códigos técnicos en el texto de búsqueda para recuperación híbrida
    if isinstance(query_dict.get("texto_busqueda"), str) and query_dict["texto_busqueda"].strip():
        tb = query_dict["texto_busqueda"].strip()
        faltantes = [
            c for c in codigos_detectados
            if c.casefold() not in tb.casefold()
        ]
        if faltantes:
            query_dict["texto_busqueda"] = f"{tb} {' '.join(faltantes)}".strip()

    # 3. Versión del vehículo vs modelo/documento/código
    if len(versiones_vehiculo) == 1:
        filtros["version"] = versiones_vehiculo[0]
    elif len(versiones_vehiculo) == 0:
        raw_v = filtros.get("version")
        if isinstance(raw_v, str) and raw_v.strip():
            v_strip = raw_v.strip()
            v_upper = v_strip.upper()
            v_norm_num = v_strip.lstrip("vV")
            if (
                MODELO_SISTEMA_RE.search(v_strip)
                or v_norm_num in versiones_doc
                or any(c.upper() == v_upper for c in codigos_clean)
                or re.fullmatch(r"[vV]?\d+(?:\.\d+)*", v_strip)
            ):
                filtros["version"] = None
                saneamientos.append(f"version_no_aplicable_eliminada:{v_strip}")

    # 4. Componente: evitar piezas libres o subsistemas inventados; respetar vocabulario cerrado
    raw_comp = filtros.get("componente")
    if isinstance(raw_comp, str) and raw_comp.strip():
        comp_strip = raw_comp.strip()
        if re.fullmatch(r"(?:CMP|CIR)[-\s]?\d{2}(?:-[A-Z])?", comp_strip, re.IGNORECASE):
            comp_code = re.sub(r"\s+", "-", comp_strip.upper())
            if comp_code not in filtros["codigos"]:
                filtros["codigos"].append(comp_code)
            filtros["componente"] = None
            saneamientos.append(f"componente_id_movido_a_codigos:{comp_code}")
        else:
            norm_comp = normalize_component(comp_strip)
            if norm_comp not in VALID_COMPONENTS:
                if (
                    isinstance(query_dict.get("texto_busqueda"), str)
                    and comp_strip.casefold() in contexto_usuario.casefold()
                    and comp_strip.casefold() not in query_dict["texto_busqueda"].casefold()
                ):
                    query_dict["texto_busqueda"] = f"{query_dict['texto_busqueda'].strip()} {comp_strip}"
                filtros["componente"] = None
                saneamientos.append(f"componente_lenguaje_natural_eliminado:{comp_strip}")
            elif not _usuario_menciona_componente(contexto_usuario, norm_comp):
                filtros["componente"] = None
                saneamientos.append(f"componente_no_solicitado_eliminado:{norm_comp}")
            else:
                filtros["componente"] = norm_comp

    # 5. Tipo de documento: solo conservar si el usuario pidió tipo documental explícitamente
    raw_td = filtros.get("tipo_documento")
    if raw_td is not None:
        if isinstance(raw_td, str) and raw_td.strip().lower() in {"otro", "none", "null", "general", "cualquiera", "todos"}:
            filtros["tipo_documento"] = None
            saneamientos.append("tipo_documento_generico_eliminado")
        elif not _usuario_menciona_tipo_documento(contexto_usuario):
            filtros["tipo_documento"] = None
            saneamientos.append("tipo_documento_no_solicitado_eliminado")

    query_dict["filtros"] = filtros

    # 6. Opciones: incluir_obsoletos = False por defecto salvo petición explícita del usuario
    solicita_obsoletos = bool(_RE_SOLICITUD_OBSOLETOS.search(contexto_usuario or ""))
    if "opciones" not in query_dict:
        query_dict["opciones"] = {
            "top_k": TOP_K_DEFAULT,
            "incluir_obsoletos": solicita_obsoletos,
        }
    elif isinstance(query_dict["opciones"], dict):
        opts = dict(query_dict["opciones"])
        if "incluir_obsoletos" not in opts:
            opts["incluir_obsoletos"] = solicita_obsoletos
        elif opts["incluir_obsoletos"] is True and not solicita_obsoletos:
            opts["incluir_obsoletos"] = False
            saneamientos.append("incluir_obsoletos_restaurado_a_false")
        query_dict["opciones"] = opts

    return query_dict, saneamientos


class Agente1:
    def __init__(self, base_url: str = OLLAMA_URL, modelo: str = MODELO_LLM, max_turnos: int = 6, conversacion_id: str = "c-0001", timeout_s: Optional[float] = None, cliente_backend: Optional[Any] = None, modelo_redactor: Optional[str] = None, fallback_extractivo: bool = False, cliente_cluster: Optional[Any] = None):
        self.modelo = modelo
        self.modelo_redactor = modelo_redactor or os.environ.get("OLLAMA_MODEL_REDACTOR") or self.modelo
        self.fallback_extractivo = bool(fallback_extractivo or os.environ.get("AGENTE1_FALLBACK_EXTRACTIVO", "0").lower() in ("1", "true", "yes"))
        self.base_url = base_url
        self.max_turnos = max_turnos
        self.conversacion_id = conversacion_id
        self.timeout_s = float(timeout_s if timeout_s is not None else os.environ.get("OLLAMA_TIMEOUT_S", "10"))
        if not math.isfinite(self.timeout_s) or self.timeout_s <= 0:
            raise ValueError("OLLAMA_TIMEOUT_S debe ser un número positivo y finito")
        self.cliente = OpenAI(base_url=base_url, api_key="ollama", timeout=self.timeout_s,
                              max_retries=0) if OpenAI else None
        self.historial: List[Dict[str, str]] = []
        self.aclaraciones_consecutivas = 0
        self.consulta_pendiente = False
        self._query_pendiente = None
        self._deadline_llm = None
        self.cliente_backend = cliente_backend
        if self.cliente_backend is None and (os.environ.get("ARSOFT_BACKEND_URL") or os.environ.get("ARSOFT_SERVICE_TOKEN")):
            try:
                from .cliente_backend import ClienteBackendAgentes
                self.cliente_backend = ClienteBackendAgentes()
            except Exception:
                pass

        # Conexión al clúster Legio si se solicita explícitamente o por configuración
        self.cliente_cluster = cliente_cluster
        if self.cliente_cluster is not None:
            self.modelo = getattr(self.cliente_cluster, "modelo_rapido", "rapido")
            self.modelo_redactor = getattr(self.cliente_cluster, "modelo_potente", "potente")
            self.base_url = getattr(self.cliente_cluster, "base_url", "http://localhost:4000/v1")
        elif ClienteClusterLegio is not None:
            activar_cluster = (
                os.environ.get("LLM_PROVIDER", "").lower() in ("cluster", "legio")
                or "4000" in str(base_url)
                or os.environ.get("LLM_BASE_URL", "").startswith("http://localhost:4000")
            )
            if activar_cluster:
                try:
                    c_url = base_url if "4000" in str(base_url) else None
                    self.cliente_cluster = ClienteClusterLegio(
                        base_url=c_url,
                        timeout_s=self.timeout_s,
                        modelo_rapido=self.modelo if self.modelo in ("rapido", "potente") else None,
                        modelo_potente=self.modelo_redactor if self.modelo_redactor in ("rapido", "potente") else None,
                    )
                    self.modelo = getattr(self.cliente_cluster, "modelo_rapido", "rapido")
                    self.modelo_redactor = getattr(self.cliente_cluster, "modelo_potente", "potente")
                    self.base_url = self.cliente_cluster.base_url
                    logger.info("Agente 1 configurado para inferencia en clúster Legio (%s).", self.base_url)
                except Exception as exc:
                    logger.warning("No se pudo inicializar ClienteClusterLegio: %s", exc)
                    self.cliente_cluster = None

    def reset(self):
        """Limpia el historial de la conversación para evitar mezclar sesiones."""
        self.finalizar_consulta()
        logger.info("Historial de conversación reiniciado.")

    def finalizar_consulta(self):
        """Solo memoria temporal; cada instancia sigue perteneciendo a una conversación."""
        self.historial.clear()
        self.aclaraciones_consecutivas = 0
        self.consulta_pendiente = False
        self._query_pendiente = None

    def restaurar_memoria_desde_backend(self, cliente_backend: Optional[Any] = None, limit: int = 6) -> int:
        """CTR-007: Carga el historial previo desde el Backend (GET /chats/{cid}) para reconstruir el contexto."""
        if cliente_backend is None:
            try:
                from .cliente_backend import ClienteBackendAgentes
                cliente_backend = ClienteBackendAgentes()
            except Exception as e:
                logger.warning(f"No se pudo instanciar ClienteBackendAgentes para CTR-007: {e}")
                return 0
        try:
            mensajes = cliente_backend.obtener_historial(self.conversacion_id, limit=limit)
        except Exception as e:
            logger.warning(f"Error al obtener historial CTR-007 desde backend: {e}")
            return 0
        if not mensajes:
            return 0
        self.historial.clear()
        cargados = 0
        for m in mensajes:
            rol = m.get("role") or m.get("rol")
            contenido = m.get("contenido")
            if rol in ("user", "assistant", "usuario", "asistente") and contenido:
                rol_norm = "user" if rol in ("user", "usuario") else "assistant"
                self.historial.append({"role": rol_norm, "content": contenido})
                cargados += 1
        if len(self.historial) > self.max_turnos * 2:
            self.historial = self.historial[-self.max_turnos * 2:]
        logger.info(f"CTR-007: Restaurados {cargados} mensajes de historial para conversación {self.conversacion_id}")
        return cargados

    def pedir_aclaracion(self, entrada: str, mensaje: str) -> dict:
        """Dos repreguntas como máximo; después se abstiene y termina la consulta."""
        if self.aclaraciones_consecutivas >= 2:
            self.finalizar_consulta()
            return {"estado": "sin_evidencia", "mensaje":
                    "No puedo resolver la consulta tras dos aclaraciones. Inicia una nueva consulta con los datos técnicos necesarios."}
        self.aclaraciones_consecutivas += 1
        self.consulta_pendiente = True
        if self.historial and self.historial[-1]["role"] == "assistant":
            self.historial[-1]["content"] = mensaje
        else:
            self._guardar_turno(entrada, mensaje)
        return {"estado": "aclaracion", "mensaje": mensaje}

    @contextmanager
    def presupuesto_llm(self):
        """Presupuesto compartido por clasificación, fallbacks y redacción/reintento.

        OLLAMA_TIMEOUT_S (10 s por defecto) limita los timeouts de E/S al tiempo
        restante. No cancela el trabajo de inferencia que ya esté en el servidor.
        """
        propio = self._deadline_llm is None
        if propio:
            self._deadline_llm = time.monotonic() + self.timeout_s
        try:
            yield
        finally:
            if propio:
                self._deadline_llm = None

    def _consultar_llm(self, mensajes: List[Dict[str, str]], *args, **kwargs) -> Optional[str]:
        """
        Realiza la inferencia contra el clúster Legio (si está activo) o contra Ollama en localhost.
        Soporta el SDK oficial de OpenAI o fallback nativo con urllib (sin dependencias pip).
        """
        deadline = self._deadline_llm or (time.monotonic() + self.timeout_s)
        # El SDK no hace reintentos internos; todos los intentos comparten presupuesto.
        restante = deadline - time.monotonic()
        if restante <= 0:
            return None

        modelo = kwargs.get("modelo") or (args[0] if len(args) > 0 else None)
        rol = kwargs.get("rol") or (args[1] if len(args) > 1 else None)

        # 1. Ruta Clúster Legio si el cliente especializado está configurado
        if getattr(self, "cliente_cluster", None) is not None:
            # Heurística exhaustiva para determinar si la llamada corresponde a redacción/verificación (rol potente)
            # o a extracción/clasificación/normalización (rol rapido)
            es_redaccion = (
                rol == "potente"
                or (modelo is not None and (modelo == self.modelo_redactor or "potente" in str(modelo).lower()))
                or any(
                    kw in m.get("content", "")
                    for m in mensajes
                    for kw in (
                        "Redactor Técnico",
                        "EVIDENCIA [",
                        "EVIDENCIAS DISPONIBLES",
                        "CONSULTA DEL TÉCNICO",
                        "Causas y Diagnóstico",
                        "Procedimiento técnico",
                        "ALERTA: Has citado",
                        "CERO ALUCINACIÓN",
                        "fuentes consultadas",
                    )
                )
            )
            rol_efectivo = "potente" if es_redaccion else "rapido"
            try:
                return self.cliente_cluster.consultar(
                    mensajes=mensajes,
                    rol=rol_efectivo,
                    timeout_s=restante,
                )
            except Exception as e:
                logger.warning("Fallo en inferencia contra clúster Legio (%s): %s", type(e).__name__, e)
                return None

        # 2. Inferencia estándar Ollama / Local
        modelo_destino = modelo or self.modelo

        # Intento 1: SDK de OpenAI si está instalado
        if self.cliente:
            try:
                respuesta = self.cliente.chat.completions.create(
                    model=modelo_destino,
                    messages=mensajes,
                    temperature=0.0,
                    max_tokens=512,  # BLOQUEANTE 5: aumentado para evitar truncar JSONs
                    extra_body={"reasoning_effort": OLLAMA_REASONING_EFFORT},
                    timeout=restante
                )
                texto = respuesta.choices[0].message.content
                if time.monotonic() < deadline and isinstance(texto, str) and texto.strip():
                    return texto.strip()
            except Exception as e:
                logger.warning("Fallo en cliente OpenAI (%s); se intenta fallback con el tiempo restante.", type(e).__name__)

        # Intento 2: Fallback nativo usando urllib (sin dependencias pip)
        # Probamos primero /v1/chat/completions (OpenAI-compatible) y luego /api/chat
        endpoints = [
            (f"{self.base_url.rstrip('/')}/chat/completions", "v1"),
            (f"{self.base_url.replace('/v1', '').rstrip('/')}/api/chat", "api")
        ]

        for url, modo in endpoints:
            restante = deadline - time.monotonic()
            if restante <= 0:
                break
            try:
                if modo == "v1":
                    payload = {
                        "model": modelo_destino,
                        "messages": mensajes,
                        "temperature": 0.0,
                        "max_tokens": 512,
                        "reasoning_effort": OLLAMA_REASONING_EFFORT,
                        "stream": False
                    }
                else:
                    payload = {
                        "model": modelo_destino,
                        "messages": mensajes,
                        "stream": False,
                        "think": False if OLLAMA_REASONING_EFFORT.lower() in ("none", "false", "off") else OLLAMA_REASONING_EFFORT,
                        "options": {
                            "temperature": 0.0,
                            "num_predict": 512
                        }
                    }

                req = urllib.request.Request(
                    url,
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST"
                )
                with urllib.request.urlopen(req, timeout=restante) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                    if time.monotonic() >= deadline:
                        return None
                    if modo == "v1":
                        texto = data["choices"][0]["message"]["content"]
                    else:
                        texto = data["message"]["content"]
                    if isinstance(texto, str) and texto.strip():
                        return texto.strip()

            except urllib.error.HTTPError as e:
                logger.warning("Endpoint LLM respondió HTTP %s.", e.code)
                continue
            except Exception as e:
                logger.warning("Fallo de conexión al modelo (%s).", type(e).__name__)
                continue

        logger.error("No se obtuvo respuesta del modelo dentro del presupuesto disponible.")
        return None

    def procesar_consulta(self, entrada_usuario: str, *, nueva_consulta: bool = False) -> Dict[str, Any]:
        """Conserva contexto solo mientras hay aclaración pendiente.

        El llamador puede indicar nueva_consulta=True para separar una pregunta
        independiente de una respuesta a una aclaración; también se reconocen
        los marcadores explícitos «otra duda»/«nueva consulta».
        """
        nueva = isinstance(entrada_usuario, str) and re.match(
            r"^(?:gracias[,!.]?\s*)?(?:ahora\s+)?(?:otra duda|otra consulta|nueva consulta|cambiando de tema)\b",
            entrada_usuario.strip(), re.IGNORECASE)
        if nueva_consulta or nueva or not self.consulta_pendiente:
            self.finalizar_consulta()
        with self.presupuesto_llm():
            resultado = self._procesar_consulta(entrada_usuario)
        if resultado["estado"] == "aclaracion":
            return self.pedir_aclaracion(entrada_usuario, resultado["mensaje"])
        if resultado["estado"] != "valida":
            self.finalizar_consulta()
        return resultado

    def _procesar_consulta(self, entrada_usuario: str) -> Dict[str, Any]:
        """
        Flujo de procesamiento:
          1. Preprocesamiento determinista (limpieza, normalización y extracción de códigos).
          2. Consulta al LLM.
          3. Saneamiento determinista y validación estricta de JSON CTR-004.
        """
        if not isinstance(entrada_usuario, str) or not entrada_usuario.strip():
            return {
                "estado": "error",
                "codigo_error": "entrada_invalida",
                "categoria_diagnostico": "entrada_invalida",
                "mensaje": "La consulta debe ser texto no vacío.",
            }
        # Paso 1: Preprocesamiento de texto
        datos_prep = PreprocesadorAutomocion.procesar(entrada_usuario)
        texto_limpio = datos_prep["texto_procesado"]
        contexto_usuario = " ".join(
            [m["content"] for m in self.historial if m.get("role") == "user"] + [texto_limpio]
        ).strip()

        if (
            self._query_pendiente
            and len(datos_prep["versiones_detectadas"]) == 1
            and re.fullmatch(r"(?:es\s+)?(?:la\s+)?V\d+\.\d+[.!]?", texto_limpio, re.IGNORECASE)
        ):
            query = json.loads(json.dumps(self._query_pendiente))
            query["filtros"]["version"] = datos_prep["versiones_detectadas"][0]
            query["trace_id"] = f"t-{uuid.uuid4().hex[:6]}"
            query["pregunta_original"] = entrada_usuario
            if "texto_busqueda" in query:
                query["texto_preprocesado"] = query["texto_busqueda"]
            self._guardar_turno(texto_limpio, json.dumps(query, ensure_ascii=False))
            return {"estado": "valida", "query_json": query, "entidades_detectadas": datos_prep}

        # Paso 2: Preparar contexto para el LLM
        mensajes = [
            {"role": "system", "content": SYSTEM_PROMPT_AGENTE1}
        ] + self.historial + [
            {"role": "user", "content": texto_limpio}
        ]

        # Paso 3: Invocación al LLM
        salida_llm = self._consultar_llm(mensajes)
        if not isinstance(salida_llm, str) or not salida_llm.strip():
            if getattr(self, "cliente_cluster", None) is not None:
                mensaje_err = (
                    "No se pudo conectar con el clúster Legio. Verifica el túnel SSH en localhost:4000 "
                    "(ssh -L 4000:localhost:4000 juan.pinos@193.146.98.97) o tu clave en ~/.config/llm-gvis/api_key."
                )
            else:
                mensaje_err = "No se pudo conectar con Ollama. Verifica que 'ollama serve' esté activo."
            return {
                "estado": "error",
                "codigo_error": "modelo_no_disponible",
                "categoria_diagnostico": "modelo_no_disponible",
                "mensaje": mensaje_err,
            }

        salida_strip = salida_llm.strip()

        # Paso 4: Evaluar respuesta

        # A) Detección de rechazo (Inválida)
        if salida_strip.upper().startswith("INVALIDA"):
            return {
                "estado": "rechazo",
                "mensaje": "Lo siento, solo puedo resolver dudas técnicas sobre automoción y sus manuales.",
            }

        # B) Detección de intento de JSON (BLOQUEANTE 5)
        parece_json = (
            salida_strip.startswith("{")
            or '"texto_preprocesado"' in salida_strip
            or '"texto_busqueda"' in salida_strip
            or '"intencion"' in salida_strip
            or '"query_busqueda"' in salida_strip
        )

        if parece_json:
            match_json = re.search(r'\{.*\}', salida_strip, re.DOTALL)
            if not match_json:
                logger.warning("Salida del modelo parece JSON pero no tiene delimitadores válidos (truncado).")
                return {
                    "estado": "error",
                    "codigo_error": "entrada_invalida",
                    "categoria_diagnostico": "json_invalido",
                    "mensaje": "Respuesta truncada o JSON malformado recibido del modelo LLM.",
                }

            try:
                query_dict = json.loads(match_json.group(0))
            except json.JSONDecodeError as err:
                logger.warning(f"Error al decodificar JSON del modelo: {err}")
                return {
                    "estado": "error",
                    "codigo_error": "entrada_invalida",
                    "categoria_diagnostico": "json_invalido",
                    "mensaje": "Respuesta truncada o JSON malformado recibido del modelo LLM.",
                }

            if not isinstance(query_dict, dict):
                return {
                    "estado": "error",
                    "codigo_error": "entrada_invalida",
                    "categoria_diagnostico": "json_invalido",
                    "mensaje": "El Query JSON generado no es un objeto.",
                }

            # Compatibilidad si el LLM usó query_busqueda o texto_preprocesado
            tiene_txt, txt_val = extract_query_text(query_dict)
            if tiene_txt and isinstance(txt_val, str) and "texto_busqueda" not in query_dict:
                query_dict["texto_busqueda"] = txt_val

            # Inyectar campos de infraestructura de CTR-004 de forma determinista
            query_dict["trace_id"] = f"t-{uuid.uuid4().hex[:6]}"
            query_dict["conversacion_id"] = self.conversacion_id
            query_dict["pregunta_original"] = texto_limpio

            # Validación estructural mínima de filtros antes del saneamiento
            filtros = query_dict.get("filtros", {})
            if not isinstance(filtros, dict):
                return {
                    "estado": "error",
                    "codigo_error": "entrada_invalida",
                    "categoria_diagnostico": "filtros_incompatibles",
                    "mensaje": "El campo filtros no cumple CTR-004.",
                }

            codigos_existentes = filtros.get("codigos", [])
            if codigos_existentes is None:
                filtros["codigos"] = []
            elif not isinstance(codigos_existentes, list) or any(not isinstance(c, str) for c in codigos_existentes):
                return {
                    "estado": "error",
                    "codigo_error": "entrada_invalida",
                    "categoria_diagnostico": "filtros_incompatibles",
                    "mensaje": "El campo codigos no cumple CTR-004.",
                }

            query_dict["filtros"] = filtros

            versiones = datos_prep["versiones_detectadas"]
            if len(versiones) > 1:
                self._guardar_turno(texto_limpio, "¿Qué versión necesitas consultar?")
                return {"estado": "aclaracion", "mensaje": "¿Qué versión necesitas consultar?"}

            # Saneamiento determinista contra modelo, vocabulario cerrado, obsoletos e inventario real
            query_dict, saneamientos = _sanear_borrador_llm(query_dict, datos_prep, contexto_usuario)
            if saneamientos:
                logger.info("Saneamiento determinista aplicado en A1 (%s).", ", ".join(saneamientos))

            # Validar esquema contractual CTR-004 compartido con Agente 2
            es_valido, error_val, query_validado = validar_esquema_query_json(query_dict)
            if not es_valido:
                categoria = (
                    "filtros_incompatibles"
                    if any(k in (error_val or "").lower() for k in ("filtro", "componente", "tipo", "version", "codigo", "htm-240"))
                    else "json_invalido"
                )
                logger.warning(f"Fallo de validación de contrato CTR-004 [{categoria}]: {error_val}")
                return {
                    "estado": "error",
                    "codigo_error": "entrada_invalida",
                    "categoria_diagnostico": categoria,
                    "mensaje": f"El Query JSON generado no cumple el contrato CTR-004: {error_val}",
                }

            # Emitir también el nombre contractual texto_preprocesado para A2
            query_validado["texto_preprocesado"] = query_validado["texto_busqueda"]

            # Actualizar historial limitado (ventana deslizante)
            self._guardar_turno(texto_limpio, json.dumps(query_validado, ensure_ascii=False))

            return {
                "estado": "valida",
                "query_json": query_validado,
                "entidades_detectadas": datos_prep,
            }

        # C) Aclaración en texto plano (Incompleta)
        self._guardar_turno(texto_limpio, salida_llm)
        return {
            "estado": "aclaracion",
            "mensaje": salida_llm,
        }

    def _guardar_turno(self, entrada: str, salida: str):
        self.historial.append({"role": "user", "content": entrada})
        self.historial.append({"role": "assistant", "content": salida})
        if len(self.historial) > self.max_turnos * 2:
            self.historial = self.historial[-self.max_turnos * 2:]


# ============================================================================
# 5. SIMULADOR DEL AGENTE 2 (Mock CJ-01) — 5 CASOS DE PRUEBA
# ============================================================================
class RespuestaSimuladorAgente2(dict):
    """
    Representa el contrato Evidencias JSON devuelto por el Agente 2 (CTR-004).
    Hereda de dict para soportar res["estado"], res["evidencias"], res["mensaje_error"],
    y mantiene compatibilidad con listas: for ev in res, len(res), res[0].
    """
    def __init__(self, estado: str, evidencias: list, campo_ambiguo: Optional[str] = None,
                 mensaje_error: Optional[str] = None, codigo_error: Optional[str] = None):
        super().__init__(
            estado=estado,
            evidencias=evidencias,
            campo_ambiguo=campo_ambiguo,
            mensaje_error=mensaje_error,
            codigo_error=codigo_error
        )

    def __iter__(self):
        return iter(self["evidencias"])

    def __len__(self):
        return len(self["evidencias"])

    def __getitem__(self, item):
        if isinstance(item, int):
            return self["evidencias"][item]
        return super().__getitem__(item)

    def __eq__(self, other):
        if isinstance(other, list):
            return self["evidencias"] == other
        return super().__eq__(other)


def _simular_agente_2(query_json: Dict[str, Any]) -> RespuestaSimuladorAgente2:
    """
    Simulador del Agente 2 (Mock CJ-01) implementando los 5 casos de prueba
    requeridos por el plan de trabajo:
      1. Resultados buenos (vigente / suficiente)
      2. Lista vacía (sin evidencia)
      3. Varias versiones (ambigüedad para forzar aclaración)
      4. Documentos obsoletos (vigente vs obsoleto, o solo obsoleto)
      5. Error técnico (nunca devuelto como lista vacía)
    """
    filtros = (query_json.get("filtros") or {}) if isinstance(query_json, dict) else {}
    query = (query_json.get("texto_busqueda") or query_json.get("query_busqueda") or "").lower() if isinstance(query_json, dict) else ""
    componente = str(filtros.get("componente") or "").lower()
    version_filtro = filtros.get("version")
    codigos = [str(c).lower() for c in (filtros.get("codigos") or [])]

    # ------------------------------------------------------------------------
    # CASO 5: ERROR TÉCNICO
    # Si la consulta simula un fallo de índice o backend caído
    # ------------------------------------------------------------------------
    if "error_simulado" in query or "simular_error" in query or "timeout" in query:
        logger.error("[Mock Agente 2] Simulación de error en motor vectorial BGE-M3.")
        return RespuestaSimuladorAgente2(
            estado="error",
            evidencias=[],
            mensaje_error="Error 503: Motor de búsqueda vectorial BGE-M3 no disponible (timeout > 5s)."
        )

    # ------------------------------------------------------------------------
    # CASO 3: VARIAS VERSIONES (Ambigüedad detectada)
    # Si busca componente/procedimiento con diferencias entre versiones y no indicó versión
    # ------------------------------------------------------------------------
    if ("circuito primario" in query or "presion" in query or "varias_versiones" in query) and not version_filtro:
        return RespuestaSimuladorAgente2(
            estado="ambiguo",
            campo_ambiguo="version",
            evidencias=[
                {
                    "chunk_id": "HTM240-MAN-001@1.0_p14_1",
                    "texto": "Para el sistema ThermoDrive HTM-240 versión V1.0, la presión nominal del circuito primario es de 120 bar.",
                    "metadata": {
                        "documento": "HTM240-MAN-001",
                        "seccion": "Circuito_Primario",
                        "pagina": 14,
                        "version": "V1.0",
                        "componente": "circuito primario",
                        "obsoleto": False
                    },
                    "score": 0.89,
                    "estado_documento": "vigente"
                },
                {
                    "chunk_id": "HTM240-MAN-001@1.1_p18_1",
                    "texto": "Para la versión V1.1 y posteriores de ThermoDrive HTM-240, la presión de trabajo se calibró a 150 bar por mejora de estanqueidad.",
                    "metadata": {
                        "documento": "HTM240-MAN-001",
                        "seccion": "Circuito_Primario",
                        "pagina": 18,
                        "version": "V1.1",
                        "componente": "circuito primario",
                        "obsoleto": False
                    },
                    "score": 0.88,
                    "estado_documento": "vigente"
                }
            ]
        )

    # ------------------------------------------------------------------------
    # CASO 4: DOCUMENTOS OBSOLETOS VS VIGENTES
    # Si busca procedimientos con historial de revisiones (aceite, refrigerante, htm-0142)
    # ------------------------------------------------------------------------
    if "refrigerante" in query or "aceite" in query or "obsoleto" in query or "htm-0142" in query or any("htm-0142" in c for c in codigos):
        # Subcaso 4b: Solo obsoleto
        if "solo_obsoleto" in query or "descatalogado" in query:
            return RespuestaSimuladorAgente2(
                estado="solo_obsoleto",
                evidencias=[
                    {
                        "chunk_id": "HTM240-OBS-001@1.0_p3_1",
                        "texto": "[DOCUMENTO OBSOLETO] Filtro referencia OBS-240 descatalogado. No instalar en unidades posteriores a 2021.",
                        "metadata": {
                            "documento": "HTM240-OBS-001",
                            "seccion": "Filtros_Antiguos",
                            "pagina": 3,
                            "version": "V1.0",
                            "componente": "filtro",
                            "obsoleto": True
                        },
                        "score": 0.79,
                        "estado_documento": "obsoleto"
                    }
                ]
            )

        # Subcaso 4a: Obsoleto + Vigente (el Agente 1 debe descartar el obsoleto)
        return RespuestaSimuladorAgente2(
            estado="suficiente",
            evidencias=[
                {
                    "chunk_id": "HTM240-MAN-001@1.0_p10_1",
                    "texto": "[DOCUMENTO SUSTITUIDO] Procedimiento antiguo: cambio de fluido refrigerante cada 30.000 km utilizando refrigerante G12.",
                    "metadata": {
                        "documento": "HTM240-MAN-001",
                        "seccion": "Refrigeracion",
                        "pagina": 10,
                        "version": "V1.0",
                        "componente": "refrigerante",
                        "obsoleto": True,
                        "sustituido_por": "HTM240-BOL-002@1.1_p5_1"
                    },
                    "score": 0.81,
                    "estado_documento": "obsoleto"
                },
                {
                    "chunk_id": "HTM240-BOL-002@1.1_p5_1",
                    "texto": "Procedimiento vigente (actualización HTM-0142): el intervalo de sustitución es de 60.000 km empleando fluido orgánico G13 de larga duración.",
                    "metadata": {
                        "documento": "HTM240-BOL-002",
                        "seccion": "Refrigeracion",
                        "pagina": 5,
                        "version": "V1.1",
                        "componente": "refrigerante",
                        "obsoleto": False
                    },
                    "score": 0.94,
                    "estado_documento": "vigente"
                }
            ]
        )

    # ------------------------------------------------------------------------
    # CASO 1: RESULTADOS BUENOS (Vigentes y Suficientes)
    # Culata / Par de apriete o Códigos DTC (P0301)
    # ------------------------------------------------------------------------
    if "culata" in query or "culata" in componente:
        return RespuestaSimuladorAgente2(
            estado="suficiente",
            evidencias=[
                {
                    "chunk_id": "chunk_01",
                    "texto": "El par de apriete de los tornillos de culata se realiza en 3 fases: Fase 1 a 40 Nm, Fase 2 a 90° y Fase 3 a 90° adicionales.",
                    "metadata": {
                        "documento": "HTM240-MAN-001",
                        "seccion": "Culata",
                        "pagina": 42,
                        "version": "V1.1",
                        "componente": "culata",
                        "obsoleto": False
                    },
                    "score": 0.96,
                    "estado_documento": "vigente"
                }
            ]
        )

    if "p0301" in query or any("p0301" in c for c in codigos):
        return RespuestaSimuladorAgente2(
            estado="suficiente",
            evidencias=[
                {
                    "chunk_id": "HTM240-DTC-001@1.0_p15_1",
                    "texto": "El código DTC P0301 indica fallo de combustión detectado en el cilindro 1. Comprobar bujía, bobina de encendido e inyector.",
                    "metadata": {
                        "documento": "HTM240-DTC-001",
                        "seccion": "Ignicion",
                        "pagina": 15,
                        "version": "V1.0",
                        "componente": "encendido",
                        "obsoleto": False
                    },
                    "score": 0.93,
                    "estado_documento": "vigente"
                }
            ]
        )

    # ------------------------------------------------------------------------
    # CASO 2: LISTA VACÍA (Sin evidencia)
    # Para cualquier consulta que no tenga documentación en el sistema
    # ------------------------------------------------------------------------
    return RespuestaSimuladorAgente2(
        estado="sin_evidencia",
        evidencias=[],
        mensaje_error=None
    )


def _version_norm(version: Any) -> Optional[str]:
    if not isinstance(version, str) or not version.strip():
        return None
    return version.strip().upper().lstrip("V")


def es_obsoleta(evidencia: Dict[str, Any], version: Optional[str] = None) -> bool:
    """Criterio A2-06: un documento obsoleto o sustituido sigue vigente para
    las versiones de ``vigente_para``; sin versión solicitada no hay excepción."""
    meta = evidencia.get("metadata") or {}
    pedida = _version_norm(version)
    if pedida is not None and pedida in {_version_norm(v) for v in meta.get("vigente_para") or []}:
        return False
    return (evidencia.get("estado_documento") in {"obsoleto", "sustituido"}
            or meta.get("obsoleto") is True or bool(meta.get("sustituido_por")))


def simulador_agente_2(query_json: Dict[str, Any]) -> RespuestaSimuladorAgente2:
    """Mock local sustituible; sus datos son ficticios, no un corpus documental."""
    if not isinstance(query_json, dict):
        return RespuestaSimuladorAgente2("error", [], mensaje_error="Query JSON inválido")
    filtros = query_json.get("filtros", {})
    opciones = query_json.get("opciones", {})
    filtros = {} if filtros is None else filtros  # compatibilidad histórica CJ-01
    opciones = {} if opciones is None else opciones
    texto = query_json.get("texto_busqueda") or query_json.get("query_busqueda") or ""
    if (not isinstance(filtros, dict) or not isinstance(opciones, dict)
            or not isinstance(texto, str) or not isinstance(filtros.get("codigos", []), list)):
        return RespuestaSimuladorAgente2("error", [], mensaje_error="Query JSON inválido")
    top_k = opciones.get("top_k", 3)
    if type(top_k) is not int or top_k < 1 or type(opciones.get("incluir_obsoletos", True)) is not bool:
        return RespuestaSimuladorAgente2("error", [], mensaje_error="Opciones inválidas")
    # Recuperar las variantes antes de aplicar el filtro explícito de versión.
    sin_version = {**query_json, "filtros": {**filtros, "version": None}}
    respuesta = _simular_agente_2(sin_version)
    if respuesta["estado"] == "error":
        return respuesta
    evidencias = respuesta["evidencias"]
    version = filtros.get("version")
    if version:
        evidencias = [e for e in evidencias if e.get("metadata", {}).get("version") == version]
    if not opciones.get("incluir_obsoletos", True):
        evidencias = [e for e in evidencias if not es_obsoleta(e, version)]
    estado = respuesta["estado"]
    if not evidencias:
        estado = "sin_evidencia"
    elif version or estado != "ambiguo":
        estado = "solo_obsoleto" if all(es_obsoleta(e, version) for e in evidencias) else "suficiente"
    # No truncar variantes antes de pedir aclaración.
    return RespuestaSimuladorAgente2(estado, evidencias if estado == "ambiguo" else evidencias[:top_k],
                                    "version" if estado == "ambiguo" else None)


# ============================================================================
# 5b. REDACTOR TÉCNICO CON CITAS Y VERIFICADOR CON REINTENTO (A1-06 y A1-07)
# ============================================================================
PROMPT_REDACTOR_TECNICO = """
Eres el Redactor Técnico de automoción del Agente 1 (Reto ARSOFT).
Tu tarea es redactar la respuesta final al técnico usando ÚNICAMENTE los fragmentos de evidencias proporcionados.

ESTRUCTURA OBLIGATORIA:
- **Causas y Diagnóstico**: (si aplica a avería o síntoma)
- **Criticidad y Seguridad**: (precauciones de taller)
- **Procedimiento técnico**: (valores exactos, pares de apriete, tolerancias)
- **Fuentes consultadas**: (documento, página y chunk_id)

REGLAS ESTRICTAS DE CERO ALUCINACIÓN:
1. Cada afirmación técnica debe llevar entre corchetes el identificador exacto de la evidencia que la respalda (ej. [chunk_01] o [HTM240-MAN-001@1.1_p42_1]).
2. Queda PROHIBIDO inventar valores, pares o pasos que no figuren en los textos.
3. Si un dato no figura en las evidencias, escribe textualmente: "no indicado en la documentación".
4. Cita ÚNICAMENTE identificadores que existan en la lista de evidencias.
5. Para permitir una comprobación determinista, copia oraciones completas de los
   fragmentos sin cambiar valores, negaciones, condiciones ni versiones. Cada
   oración debe terminar en su cita. Omite introducciones, paráfrasis y conclusiones
   que no puedan verificarse literalmente. Los encabezados anteriores son opcionales.
"""

def extraer_citas(texto: str) -> List[str]:
    """Identificadores entre corchetes, individuales o separados por comas."""
    return list(dict.fromkeys(
        parte.strip() for bloque in re.findall(r'\[([^\]]+)\]', texto)
        for parte in bloque.split(',')
        if re.fullmatch(r'[A-Za-z0-9_@.\-]+', parte.strip())
    ))


def verificar_citas(texto_respuesta: str, evidencias_validas: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    A1-07: Comprueba que cada cita [chunk_id] en la respuesta exista realmente
    en las evidencias entregadas por el Agente 2. Detecta citas alucinadas.
    """
    citas_candidatas = extraer_citas(texto_respuesta)
    chunks_permitidos = {ev.get("chunk_id") for ev in evidencias_validas if ev.get("chunk_id")}
    citas_validas = [c for c in citas_candidatas if c in chunks_permitidos]
    citas_falsas = [c for c in citas_candidatas if c not in chunks_permitidos]

    es_valido = len(citas_falsas) == 0 and len(citas_validas) > 0

    return {
        "valido": es_valido,
        "citas_detectadas": list(dict.fromkeys(citas_candidatas)),
        "citas_validas": list(dict.fromkeys(citas_validas)),
        "citas_falsas": list(dict.fromkeys(citas_falsas))
    }


_RE_LISTA_PREFIJO = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+")
_RE_CITA_BLOQUE = re.compile(r"\[([A-Za-z0-9_@.\-]+(?:\s*,\s*[A-Za-z0-9_@.\-]+)*)\]")


def _dividir_oraciones(texto: str) -> List[str]:
    """Divide un bloque de texto en oraciones no vacías preservando su orden."""
    return [o.strip() for o in re.split(r"(?<=[.!?])\s+(?=[A-ZÁÉÍÓÚÑ¿¡])|\n+", texto) if o.strip()]


def verificar_respaldo_extractivo(texto: str, evidencias: list) -> bool:
    """Regla conservadora, no verificación semántica: cada afirmación debe estar
    respaldada literalmente por oraciones de las evidencias que cita. Una paráfrasis
    no comprobable se rechaza; se permiten únicamente los encabezados del prompt.
    """
    def normalizar(fragmento):
        fragmento = fragmento.replace("[DOCUMENTO SUSTITUIDO]", "").replace("[DOCUMENTO OBSOLETO]", "")
        sin_tildes = unicodedata.normalize("NFKD", fragmento.casefold())
        sin_tildes = "".join(c for c in sin_tildes if not unicodedata.combining(c)).replace("−", "-")
        return " ".join(re.findall(r"[+-]?\d+(?:[.,]\d+)*|[^\W_]+|[°%≤≥<>±=/×*^+\-]", sin_tildes))

    encabezados = {normalizar(h) for h in ("Causas y Diagnóstico", "Criticidad y Seguridad",
                                         "Procedimiento técnico", "Fuentes consultadas")}
    texto = "\n".join(linea for linea in texto.splitlines() if normalizar(linea.strip("*#: ")) not in encabezados)
    por_id = {e["chunk_id"]: {normalizar(oracion) for oracion in _dividir_oraciones(e["texto"])} for e in evidencias}
    posicion = 0
    afirmaciones = 0
    for cita in _RE_CITA_BLOQUE.finditer(texto):
        crudo = texto[posicion:cita.start()]
        ids = [c.strip() for c in cita.group(1).split(",")]
        if any(cid not in por_id for cid in ids):
            return False
        sub_oraciones = [o for o in _dividir_oraciones(crudo) if normalizar(o)]
        for oracion in sub_oraciones:
            norm_exacta = normalizar(oracion)
            norm_sin_vineta = normalizar(_RE_LISTA_PREFIJO.sub("", oracion))
            if not all(norm_exacta in por_id[cid] or (norm_sin_vineta and norm_sin_vineta in por_id[cid]) for cid in ids):
                return False
            afirmaciones += 1
        posicion = cita.end()
    return afirmaciones > 0 and not normalizar(texto[posicion:])


def _tokens_relevantes(texto: str) -> set:
    palabras = re.findall(r"[a-záéíóúüñ0-9]+", texto.lower())
    paradas = {"el", "la", "los", "las", "un", "una", "de", "del", "en", "para", "por", "con",
               "que", "cual", "como", "cual", "es", "son", "se", "un", "al", "y", "o"}
    return {p for p in palabras if p not in paradas and len(p) > 2}


def redaccion_extractiva(pregunta: str, evidencias: list, max_oraciones: int = 3) -> Optional[str]:
    """Respuesta determinista sin LLM: oraciones literales del chunk que mejor solapa con la
    pregunta (las que coinciden primero, el resto del chunk como contexto), cada una con su
    [chunk_id]. Verificable por construcción; si nada solapa, no responde."""
    q = _tokens_relevantes(pregunta)
    if not q:
        return None
    mejor = None
    for orden_ev, ev in enumerate(evidencias):
        oraciones = _dividir_oraciones(ev["texto"])
        puntos = [len(q & _tokens_relevantes(o)) for o in oraciones]
        total = sum(puntos)
        if total and (mejor is None or total > mejor[0]):
            mejor = (total, ev["chunk_id"], oraciones, puntos)
    if mejor is None:
        return None
    _, cid, oraciones, puntos = mejor
    elegidas = [k for k in sorted(range(len(oraciones)), key=lambda k: (-puntos[k], k)) if puntos[k] > 0][:max_oraciones]
    for k in range(len(oraciones)):
        if len(elegidas) >= max_oraciones:
            break
        if k not in elegidas:
            elegidas.append(k)
    return "\n".join(f"{oraciones[k]} [{cid}]" for k in sorted(elegidas))


def _respuesta_fallback_extractiva(pregunta: str, evidencias: list, agente: Agente1,
                                   aviso_obsoleto: Optional[str] = None, reintentos: int = 1) -> Optional[dict]:
    """Intenta construir respuesta extractiva verificada si está habilitada en el agente."""
    if not getattr(agente, "fallback_extractivo", False):
        return None
    texto_ext = redaccion_extractiva(pregunta, evidencias)
    if not texto_ext:
        return None
    check_ext = verificar_citas(texto_ext, evidencias)
    check_ext["respaldo_extractivo"] = verificar_respaldo_extractivo(texto_ext, evidencias)
    check_ext["valido"] = check_ext["valido"] and check_ext["respaldo_extractivo"]
    if not check_ext["valido"]:
        return None
    logger.info("Respuesta generada por fallback extractivo determinista.")
    texto_final = f"{aviso_obsoleto}\n\n{texto_ext}" if aviso_obsoleto else texto_ext
    return {"estado": "respuesta", "texto": texto_final, "fuentes": check_ext["citas_validas"],
            "verificacion": {**check_ext, "modo": "extractivo"}, "reintentos": reintentos}


def redactar_respuesta_con_verificacion(pregunta: str, evidencias: list, agente: Agente1,
                                        aviso_obsoleto: Optional[str] = None) -> dict:
    if not isinstance(evidencias, list) or any(not evidencia_valida(e) for e in evidencias):
        return {"estado": "error", "texto": "Evidencias de Agente 2 inválidas.", "fuentes": []}
    try:
        with agente.presupuesto_llm():
            return _redactar_respuesta_con_verificacion(pregunta, evidencias, agente, aviso_obsoleto)
    except Exception as exc:
        logger.error("Fallo del modelo redactor (%s).", type(exc).__name__)
        res_ext = _respuesta_fallback_extractiva(pregunta, evidencias, agente, aviso_obsoleto, reintentos=1)
        if res_ext is not None:
            return res_ext
        return {"estado": "error", "codigo_error": "modelo_no_disponible", "texto": "Error de comunicación con el modelo redactor.", "fuentes": []}


def _redactar_respuesta_con_verificacion(
    pregunta: str,
    evidencias: List[Dict[str, Any]],
    agente: Agente1,
    aviso_obsoleto: Optional[str] = None
) -> Dict[str, Any]:
    """
    A1-06 & A1-07: Redacta la respuesta final citando chunks obligatorios,
    valida las citas y reintenta 1 vez si detecta citas alucinadas.
    Si vuelve a fallar, aborta con error de verificación seguro.
    """
    if not evidencias:
        return {
            "estado": "sin_evidencia",
            "texto": "No indicado en la documentación disponible.",
            "fuentes": [],
            "verificacion": {"valido": True, "citas_validas": [], "citas_falsas": []},
            "reintentos": 0
        }

    bloques = []
    for i, ev in enumerate(evidencias, 1):
        cid = ev.get("chunk_id", f"chunk_{i:02d}")
        txt = ev.get("texto", "")
        meta = ev.get("metadata", {})
        doc = meta.get("documento", "Manual")
        pag = meta.get("pagina", "-")
        bloques.append(f"EVIDENCIA [{cid}] (Doc: {doc}, Pág: {pag}):\n{txt}")

    contexto_evidencias = "\n\n".join(bloques)

    mensajes_base = [
        {"role": "system", "content": PROMPT_REDACTOR_TECNICO},
        {"role": "user", "content": f"CONSULTA DEL TÉCNICO: {pregunta}\n\nEVIDENCIAS DISPONIBLES:\n{contexto_evidencias}"}
    ]

    # INTENTO 1
    kw_llm = {"modelo": agente.modelo_redactor, "rol": "potente"}
    respuesta_1 = agente._consultar_llm(mensajes_base, **kw_llm)
    if not respuesta_1:
        res_ext = _respuesta_fallback_extractiva(pregunta, evidencias, agente, aviso_obsoleto, reintentos=0)
        if res_ext is not None:
            return res_ext
        return {
            "estado": "error",
            "codigo_error": "modelo_no_disponible",
            "texto": "Error de comunicación con el modelo redactor.",
            "fuentes": [],
            "verificacion": {"valido": False, "citas_validas": [], "citas_falsas": []},
            "reintentos": 0
        }

    check_1 = verificar_citas(respuesta_1, evidencias)
    check_1["respaldo_extractivo"] = verificar_respaldo_extractivo(respuesta_1, evidencias)
    check_1["valido"] = check_1["valido"] and check_1["respaldo_extractivo"]
    if check_1["valido"]:
        texto_final = f"{aviso_obsoleto}\n\n{respuesta_1}" if aviso_obsoleto else respuesta_1
        return {
            "estado": "respuesta",
            "texto": texto_final,
            "fuentes": check_1["citas_validas"],
            "verificacion": check_1,
            "reintentos": 0
        }

    # REINTENTO 1 (Regenerar una vez con información del fallo)
    logger.warning(f"Verificación de citas falló en intento 1 (citas falsas: {check_1['citas_falsas']}). Regenerando con reintento...")
    chunks_validos_lista = [e.get("chunk_id") for e in evidencias]
    mensajes_reintento = mensajes_base + [
        {"role": "assistant", "content": respuesta_1},
        {
            "role": "user",
            "content": f"ALERTA: Has citado identificadores inexistentes: {check_1['citas_falsas']}. "
                       f"Regenera copiando oraciones completas de las evidencias, sin cambios ni afirmaciones adicionales, "
                       f"y citando ÚNICAMENTE los chunks válidos: {chunks_validos_lista}."
        }
    ]

    respuesta_2 = agente._consultar_llm(mensajes_reintento, **kw_llm)
    if respuesta_2:
        check_2 = verificar_citas(respuesta_2, evidencias)
        check_2["respaldo_extractivo"] = verificar_respaldo_extractivo(respuesta_2, evidencias)
        check_2["valido"] = check_2["valido"] and check_2["respaldo_extractivo"]
        if check_2["valido"]:
            texto_final = f"{aviso_obsoleto}\n\n{respuesta_2}" if aviso_obsoleto else respuesta_2
            return {
                "estado": "respuesta",
                "texto": texto_final,
                "fuentes": check_2["citas_validas"],
                "verificacion": check_2,
                "reintentos": 1
            }

    # Fallback opcional: oraciones literales de las evidencias (verificables por construcción).
    res_ext = _respuesta_fallback_extractiva(pregunta, evidencias, agente, aviso_obsoleto, reintentos=1)
    if res_ext is not None:
        return res_ext

    # Si volvió a fallar en el reintento: Error de verificación estricto
    logger.error("Verificación de citas falló tras reintento. Abortando respuesta por seguridad.")
    return {
        "estado": "error_verificacion",
        "texto": "Error de verificación: No se pudo respaldar la respuesta con evidencias comprobadas del manual técnico. Por política de seguridad, no se emite respuesta no verificada.",
        "fuentes": [],
        "verificacion": check_2 if respuesta_2 else check_1,
        "reintentos": 1
    }


def registrar_turno_auditoria(datos: Dict[str, Any]):
    """
    A1-08: Guarda auditoría por turno en archivo JSONL. Tolerante a fallos.
    """
    try:
        ruta = os.getenv("ARSOFT_AUDIT_PATH", "agente1_registros.jsonl")
        directorio = os.path.dirname(ruta)
        if directorio:
            os.makedirs(directorio, mode=0o700, exist_ok=True)
        with open(ruta, "a", encoding="utf-8") as f:
            f.write(json.dumps(datos, ensure_ascii=False) + "\n")
    except Exception as e:
        logger.warning(f"No se pudo escribir registro de auditoría JSONL: {e}")


def evidencia_valida(ev: Any) -> bool:
    """Exige metadatos completos antes de usar una evidencia como cita CTR-001."""
    if not isinstance(ev, dict) or not isinstance(ev.get("chunk_id"), str) or not ev["chunk_id"].strip():
        return False
    if not isinstance(ev.get("texto"), str) or not ev["texto"].strip():
        return False
    meta = ev.get("metadata")
    if not isinstance(meta, dict):
        return False
    for campo in ("documento", "seccion"):
        if not isinstance(meta.get(campo), str) or not meta[campo].strip():
            return False
    if meta["documento"].strip().casefold() in {"doc_desconocido", "documento sin nombre"}:
        return False
    if "pagina" not in meta or type(meta["pagina"]) is not int or meta["pagina"] < 1:
        return False
    if "version" in meta and not isinstance(meta["version"], str):
        return False
    if "versiones" in meta and (not isinstance(meta["versiones"], list)
                               or any(not isinstance(v, str) for v in meta["versiones"])):
        return False
    if "obsoleto" in meta and type(meta["obsoleto"]) is not bool:
        return False
    if meta.get("sustituido_por") is not None and not isinstance(meta["sustituido_por"], str):
        return False
    estado = ev.get("estado_documento", "vigente")
    return isinstance(estado, str) and estado in {"vigente", "obsoleto", "sustituido"}


def _safe_float(val: Any, default: float = 0.0) -> float:
    """Extrae un valor float sin lanzar TypeError ni ValueError ante None o valores inválidos."""
    if val is None:
        return default
    try:
        f = float(val)
        return default if (math.isnan(f) or math.isinf(f)) else f
    except (ValueError, TypeError):
        return default


def normalizar_respuesta_agente2(respuesta: Any) -> RespuestaSimuladorAgente2:
    """
    Adaptador universal y normalizador para respuestas de recuperación (CTR-004).

    Garantiza compatibilidad robusta entre:
      - Especificación oficial CTR-004 (resultados, metadatos, score_final).
      - Implementación de Agente 2 con rerank_score y rrf_score.
      - Formato interno de integración (evidencias, metadata y estado).

    Cumple estrictamente con las validaciones de contrato:
      1. Mapeo prioritario de 'rerank_score' y 'rrf_score' (PR #18) para evitar score = 0.0.
      2. Prioridad de valores saneados: un documento "" no sobreescribe "DOC_DESCONOCIDO".
      3. Extracción segura con _safe_float: ningún valor None lanza TypeError.
      4. Rechazo estricto de tipos no serializables o metadatos inválidos según evidencia_valida.
      5. Preservación de códigos de error según PR #23 (Apptainer).
    """
    error = RespuestaSimuladorAgente2(
        estado="error",
        evidencias=[],
        campo_ambiguo=None,
        mensaje_error="Contrato de Agente 2 inválido.",
        codigo_error="error_verificacion"
    )

    if not isinstance(respuesta, dict):
        return error

    try:
        json.dumps(respuesta, allow_nan=False)
    except (TypeError, ValueError, RecursionError):
        return error

    # 1. Resolver lista de fragmentos (evidencias o resultados)
    raw_evidencias = respuesta.get("evidencias")
    if raw_evidencias is None and "resultados" in respuesta:
        raw_evidencias = respuesta.get("resultados")

    # 2. Resolver estado contractual
    estado = respuesta.get("estado")
    if estado is None and "resultados" in respuesta:
        if isinstance(raw_evidencias, list):
            estado = "suficiente" if raw_evidencias else "sin_evidencia"
        else:
            return error

    if estado == "insuficiente":
        estado = "sin_evidencia"

    if (not isinstance(estado, str) or estado not in
            {"error", "sin_evidencia", "ambiguo", "suficiente", "solo_obsoleto"}
            or not isinstance(raw_evidencias, list)):
        return error

    if estado in {"suficiente", "solo_obsoleto"} and not raw_evidencias:
        return error
    if estado == "sin_evidencia" and raw_evidencias:
        return error

    campo = respuesta.get("campo_ambiguo")
    mensaje = respuesta.get("mensaje_error")
    if (campo is not None and (not isinstance(campo, str) or not campo.strip())) or (mensaje is not None and not isinstance(mensaje, str)):
        return error

    # 3. Normalizar y validar cada fragmento
    chunks_normalizados = []
    por_id = {}

    for c in raw_evidencias:
        if not isinstance(c, dict):
            return error

        chunk_id = c.get("chunk_id")
        texto = c.get("texto")
        if not isinstance(chunk_id, str) or not chunk_id.strip() or not isinstance(texto, str) or not texto.strip():
            return error

        # Compatibilidad de metadatos (inglés / español)
        meta_in = c.get("metadata") if "metadata" in c else c.get("metadatos")
        if not isinstance(meta_in, dict):
            return error

        # Validación estricta de tipos según evidencia_valida
        for campo_str in ("documento", "seccion", "version"):
            if campo_str in meta_in and not isinstance(meta_in[campo_str], str):
                return error
        if "pagina" in meta_in and (type(meta_in["pagina"]) is not int or meta_in["pagina"] < 1):
            return error
        if "versiones" in meta_in and (not isinstance(meta_in["versiones"], list)
                                      or any(not isinstance(v, str) for v in meta_in["versiones"])):
            return error
        if "obsoleto" in meta_in and type(meta_in["obsoleto"]) is not bool:
            return error
        if meta_in.get("sustituido_por") is not None and not isinstance(meta_in["sustituido_por"], str):
            return error

        estado_doc = c.get("estado_documento", "vigente")
        if not isinstance(estado_doc, str) or estado_doc not in {"vigente", "obsoleto", "sustituido"}:
            return error

        # Extracción segura de puntuaciones (rerank_score, rrf_score)
        scores_dict = c.get("scores") if isinstance(c.get("scores"), dict) else {}
        rerank_cand = None
        for cand in [
            c.get("rerank_score"),
            scores_dict.get("rerank"),
            scores_dict.get("rerank_score"),
            c.get("score_final"),
            c.get("score")
        ]:
            if cand is not None:
                rerank_cand = _safe_float(cand)
                break

        rrf_cand = None
        for cand in [
            c.get("rrf_score"),
            scores_dict.get("rrf"),
            scores_dict.get("rrf_score")
        ]:
            if cand is not None:
                rrf_cand = _safe_float(cand)
                break

        final_score = rerank_cand if rerank_cand is not None else (rrf_cand if rrf_cand is not None else 0.0)
        final_rrf = rrf_cand if rrf_cand is not None else final_score

        # Metadatos: saneamiento y no sobreescritura de valores calculados
        meta_dict = dict(meta_in)
        doc_raw = meta_dict.get("documento") or c.get("documento")
        documento = str(doc_raw).strip() if (doc_raw is not None and str(doc_raw).strip()) else "DOC_DESCONOCIDO"

        meta_homogeneo = {
            **meta_dict,
            "documento": documento,
        }
        if isinstance(meta_homogeneo.get("seccion"), str):
            meta_homogeneo["seccion"] = meta_homogeneo["seccion"].strip()
        if "pagina" not in meta_homogeneo and "pagina" in c:
            # El contrato exige página entera; no convertir bool, float ni texto.
            if type(c["pagina"]) is int and c["pagina"] >= 1:
                meta_homogeneo["pagina"] = c["pagina"]

        chunk_norm = {
            **c,
            "chunk_id": chunk_id,
            "texto": texto,
            "metadata": meta_homogeneo,
            "metadatos": meta_homogeneo,
            "score": final_score,
            "score_final": final_score,
            "rerank_score": final_score,
            "rrf_score": final_rrf,
            "scores": {"rerank": final_score, "rrf": final_rrf},
            "estado_documento": estado_doc
        }

        if chunk_id in por_id and chunk_norm != por_id[chunk_id]:
            return error
        por_id[chunk_id] = chunk_norm
        chunks_normalizados.append(chunk_norm)

    # Comprobación de tipos finales con evidencia_valida
    if any(not evidencia_valida(e) for e in chunks_normalizados):
        return error

    codigo_error = respuesta.get("codigo_error")
    if codigo_error in {"peticion_invalida", "filtro_invalido"}:
        codigo_error = "entrada_invalida"
    if codigo_error not in {"entrada_invalida", "modelo_no_disponible", "modelo_incompatible",
                            "indice_no_disponible", "tiempo_agotado", "error_verificacion",
                            "servicio_no_disponible"}:
        codigo_error = None
    if estado == "error" and not codigo_error:
        codigo_error = "error_verificacion"

    return RespuestaSimuladorAgente2(
        estado=estado,
        evidencias=chunks_normalizados,
        campo_ambiguo=campo,
        mensaje_error=mensaje,
        codigo_error=codigo_error
    )


def resolver_evidencias(pregunta: str, respuesta_a2: dict, agente: Agente1, *, version: Optional[str] = None) -> dict:
    """Decisión común a la consola y al adaptador CTR-001; no realiza transporte remoto."""
    respuesta_a2 = normalizar_respuesta_agente2(respuesta_a2)
    estado = respuesta_a2["estado"]
    evidencias = respuesta_a2["evidencias"]
    if estado == "error":
        mensaje = respuesta_a2.get("mensaje_error")
        codigo = respuesta_a2.get("codigo_error") or "indice_no_disponible"
        return {"estado": "error", "texto": mensaje if isinstance(mensaje, str) and mensaje else "Error de recuperación.",
                "fuentes": [], "codigo_error": codigo}
    if estado == "ambiguo":
        campo = respuesta_a2.get("campo_ambiguo") or "version"
        versiones_cand = set()
        for e in evidencias:
            if not isinstance(e, dict) or not isinstance(e.get("metadata"), dict):
                continue
            meta = e["metadata"]
            vers_list = [v for v in (meta.get("versiones") or []) if isinstance(v, str) and v.strip()]
            if vers_list:
                versiones_cand.update(vers_list)
            elif isinstance(meta.get("version"), str) and meta["version"].strip():
                versiones_cand.add(meta["version"].strip())
        versiones = sorted(versiones_cand)
        detalle = " (" + ", ".join(versiones) + ")" if versiones else ""
        return {"estado": "aclaracion", "texto": f"¿Qué {campo} necesitas consultar{detalle}?",
                "fuentes": [], "campo_aclaracion": campo}
    if estado in {"sin_evidencia", "insuficiente"} or not evidencias:
        return {"estado": "sin_evidencia", "texto": "No se ha encontrado información en la documentación disponible.", "fuentes": []}
    if version:
        compatibles = [e for e in evidencias if version in e["metadata"].get("versiones", [])
                       or e["metadata"].get("version") == version]
        if not compatibles:
            return {"estado": "error", "texto": "Las evidencias no corresponden a la versión solicitada.", "fuentes": []}
        evidencias = compatibles
    vigentes = [e for e in evidencias if not es_obsoleta(e, version)]
    if estado == "solo_obsoleto" and vigentes:
        return {"estado": "error", "texto": "Estado de obsolescencia incoherente en Agente 2.", "fuentes": []}
    seleccion = vigentes or evidencias
    listas_versiones = [
        set(e["metadata"].get("vigente_para") or e["metadata"].get("versiones") or [])
        for e in seleccion
    ]
    comparten_version_vehiculo = all(listas_versiones) and bool(set.intersection(*listas_versiones))
    versiones_vehiculo = set().union(*listas_versiones) if any(listas_versiones) else set()
    versiones_doc = {e["metadata"]["version"] for e in seleccion if e["metadata"].get("version")}
    versiones_disp = versiones_vehiculo or versiones_doc
    if not version and not comparten_version_vehiculo and len(versiones_disp) > 1 and len({e["texto"] for e in seleccion}) > 1:
        return {"estado": "aclaracion", "texto": "¿Qué versión necesitas consultar (" + ", ".join(sorted(versiones_disp)) + ")?",
                "fuentes": [], "campo_aclaracion": "version"}
    aviso = None if vigentes else "AVISO: La documentación disponible es OBSOLETA / SUSTITUIDA."
    return redactar_respuesta_con_verificacion(pregunta, seleccion, agente, aviso)


def clasificar_diagnostico_turno(
    resultado_a1: Optional[Dict[str, Any]],
    respuesta_a2: Optional[Dict[str, Any]],
    final: Dict[str, Any],
) -> Dict[str, Any]:
    """Clasifica internamente el resultado del turno sin exponer secretos al usuario."""
    estado_final = final.get("estado")
    codigo = final.get("codigo_error") or (resultado_a1.get("codigo_error") if isinstance(resultado_a1, dict) else None) or ""
    has_a2 = isinstance(respuesta_a2, dict)
    estado_a2 = respuesta_a2.get("estado") if has_a2 else None
    codigo_a2 = (respuesta_a2.get("codigo_error") if has_a2 else None) or ""
    msg_a2 = (respuesta_a2.get("mensaje_error") if has_a2 else None) or ""

    if estado_final == "respuesta":
        return {"categoria": "ok", "origen": "pipeline", "codigo_error": "", "detalle": "Turno completado."}
    if estado_final == "fuera_de_ambito":
        return {"categoria": "fuera_de_ambito", "origen": "agente1", "codigo_error": "", "detalle": "Consulta fuera del ámbito automotriz."}
    if estado_final == "aclaracion":
        return {"categoria": "ambiguedad", "origen": "agente2" if estado_a2 == "ambiguo" else "agente1", "codigo_error": "", "detalle": final.get("campo_aclaracion") or "Se requiere aclaración técnica."}
    if estado_final == "sin_evidencia":
        return {"categoria": "ausencia_evidencia", "origen": "agente2" if respuesta_a2 is not None else "agente1", "codigo_error": "", "detalle": "Sin evidencias suficientes en el corpus."}

    if isinstance(resultado_a1, dict) and resultado_a1.get("estado") != "valida" and resultado_a1.get("categoria_diagnostico"):
        return {
            "categoria": resultado_a1["categoria_diagnostico"],
            "origen": "agente1",
            "codigo_error": resultado_a1.get("codigo_error") or codigo,
            "detalle": resultado_a1.get("mensaje") or "Error de entrada o modelo en Agente 1.",
        }

    if respuesta_a2 is not None and estado_a2 == "error":
        codigo_eff = codigo_a2 or codigo or "indice_no_disponible"
        msg_lower = msg_a2.lower()
        if codigo_eff == "entrada_invalida":
            es_filtro = any(
                k in msg_lower
                for k in ("filtro", "código", "codigo", "componente", "tipo_documento", "version", "htm-240")
            )
            cat = "filtros_incompatibles" if es_filtro else "json_invalido"
        elif codigo_eff == "error_verificacion":
            cat = "error_verificacion"
        elif codigo_eff in {"indice_no_disponible", "servicio_no_disponible", "tiempo_agotado"} and any(
            k in msg_lower for k in ("backend", "catálogo", "catalogo", "índice", "indice", "comunicación", "comunicacion", "timeout", "tiempo agotado")
        ):
            cat = "backend_no_disponible"
        else:
            cat = "error_recuperacion"
        return {
            "categoria": cat,
            "origen": "agente2",
            "codigo_error": codigo_eff,
            "detalle": msg_a2 or "Error devuelto por Agente 2.",
        }

    if estado_final == "error_verificacion" or codigo == "error_verificacion":
        return {"categoria": "error_verificacion", "origen": "verificador", "codigo_error": "error_verificacion", "detalle": final.get("texto") or "Fallo de verificación de citas/respaldo."}
    if codigo == "modelo_no_disponible":
        return {"categoria": "modelo_no_disponible", "origen": "llm", "codigo_error": "modelo_no_disponible", "detalle": final.get("texto") or "Modelo LLM no disponible."}
    return {"categoria": "error_recuperacion", "origen": "pipeline", "codigo_error": codigo or "servicio_no_disponible", "detalle": final.get("texto") or "Error de recuperación o procesamiento."}


def _ejecutar_turno(pregunta: str, agente: Agente1, agente2, nueva_consulta: bool) -> dict:
    """Única ruta de decisión, ciclo de memoria y auditoría para API y consola."""
    inicio = time.monotonic()
    trace = f"t-{uuid.uuid4().hex[:6]}"
    respuesta_a2 = None
    version_pedida = None
    resultado = {"estado": "error", "mensaje": "No se pudo procesar la consulta."}
    evidencias = []

    # CTR-007: Si el agente dispone de cliente de backend y no tiene historial local,
    # restaurar automáticamente desde el Backend
    if getattr(agente, "cliente_backend", None) is not None:
        if not agente.historial and not getattr(agente, "_memoria_restaurada", False):
            agente._memoria_restaurada = True
            try:
                agente.restaurar_memoria_desde_backend(agente.cliente_backend)
            except Exception as exc:
                logger.debug("CTR-007: No se pudo restaurar memoria desde Backend: %s", exc)

    try:
        with agente.presupuesto_llm():
            resultado = agente.procesar_consulta(pregunta, nueva_consulta=nueva_consulta)
            if resultado["estado"] != "valida":
                final = {
                    "estado": {"rechazo": "fuera_de_ambito"}.get(resultado["estado"], resultado["estado"]),
                    "texto": resultado.get("mensaje", ""),
                    "fuentes": [],
                    **({"codigo_error": resultado["codigo_error"]} if resultado.get("codigo_error") else {}),
                }
            else:
                query = resultado["query_json"]
                trace = query["trace_id"]
                version_pedida = query["filtros"]["version"]
                try:
                    respuesta_a2 = agente2(query)
                except TimeoutError:
                    logger.error("Timeout en la llamada local a Agente 2 (trace=%s).", trace)
                    respuesta_a2 = {"estado": "error", "evidencias": [],
                                    "mensaje_error": "Tiempo agotado al comunicarse con Agente 2.",
                                    "codigo_error": "tiempo_agotado"}
                except Exception as exc:
                    logger.error("Fallo en la llamada local a Agente 2 (%s).", type(exc).__name__)
                    respuesta_a2 = {"estado": "error", "evidencias": [],
                                    "mensaje_error": "Error de comunicación con Agente 2.",
                                    "codigo_error": "servicio_no_disponible"}
                respuesta_a2 = normalizar_respuesta_agente2(respuesta_a2)
                evidencias = respuesta_a2["evidencias"]
                final = resolver_evidencias(pregunta, respuesta_a2, agente, version=version_pedida)
                if final["estado"] == "aclaracion":
                    agente._query_pendiente = query
                    aclaracion = agente.pedir_aclaracion(pregunta, final["texto"])
                    final.update(estado=aclaracion["estado"], texto=aclaracion["mensaje"])
    except Exception as exc:
        logger.error("Error controlado al procesar la consulta (%s).", type(exc).__name__)
        final = {"estado": "error", "codigo_error": "servicio_no_disponible", "texto": "No se pudo procesar la consulta.", "fuentes": []}
    estado = final["estado"]
    codigo = ""
    if estado in {"error", "error_verificacion"}:
        codigo = final.get("codigo_error") or resultado.get("codigo_error")
        if not codigo and respuesta_a2 is not None and respuesta_a2.get("estado") == "error":
            codigo = respuesta_a2.get("codigo_error") or "indice_no_disponible"
        if not codigo:
            codigo = "error_verificacion"
        estado = "error"
    diagnostico_interno = clasificar_diagnostico_turno(resultado, respuesta_a2, {**final, "codigo_error": codigo or final.get("codigo_error")})
    if estado == "error":
        logger.warning(
            "Diagnóstico de turno [categoria=%s origen=%s trace_id=%s codigo=%s estado_a2=%s]: %s",
            diagnostico_interno["categoria"],
            diagnostico_interno["origen"],
            trace,
            codigo,
            respuesta_a2["estado"] if respuesta_a2 is not None else None,
            diagnostico_interno["detalle"],
        )
    elif estado in {"sin_evidencia", "aclaracion"}:
        logger.info(
            "Resultado de turno [categoria=%s origen=%s trace_id=%s estado_a2=%s]",
            diagnostico_interno["categoria"],
            diagnostico_interno["origen"],
            trace,
            respuesta_a2["estado"] if respuesta_a2 is not None else None,
        )
    if estado != "aclaracion":
        agente.finalizar_consulta()
    fuentes = []
    for ev in evidencias:
        if ev["chunk_id"] in final["fuentes"]:
            meta = ev["metadata"]
            versiones = meta.get("versiones", [meta["version"]] if meta.get("version") else [])
            fuentes.append({"chunk_id": ev["chunk_id"], "documento": meta.get("documento", ""),
                            "seccion": meta.get("seccion", ""), "pagina": meta.get("pagina", 0),
                            "versiones": versiones, "obsoleto": es_obsoleta(ev, version_pedida)})
    respuesta = {"trace_id": trace, "estado": estado, "texto": final["texto"],
                 "fuentes": fuentes, "codigo_error": codigo}
    # Lista cerrada: no se guardan pregunta, prompt, respuesta, configuración ni excepciones.
    datos_auditoria = {"trace_id": trace, "conversacion_id": agente.conversacion_id,
                              "estado": estado, "codigo_error": codigo,
                              "estado_agente2": respuesta_a2["estado"] if respuesta_a2 is not None else None,
                              "fuentes": [f["chunk_id"] for f in fuentes],
                              "latencia_ms": int((time.monotonic() - inicio) * 1000)}
    registrar_turno_auditoria(datos_auditoria)

    # CTR-003: Sincronización automática con Backend (POST /registros) si el agente está conectado
    if getattr(agente, "cliente_backend", None) is not None:
        try:
            agente.cliente_backend.registrar_turno(datos_auditoria)
        except Exception as exc:
            logger.debug("CTR-003: No se pudo registrar turno en Backend: %s", exc)
    return {"resultado_agente1": resultado, "respuesta_agente2": respuesta_a2,
            "decision": final["estado"], "respuesta_final": final, "respuesta_ctr001": respuesta,
            "diagnostico_interno": diagnostico_interno}


def consultar_asistente(pregunta: str, agente: Agente1, agente2=simulador_agente_2,
                        *, nueva_consulta: bool = False) -> dict:
    """CTR-001 local; nueva_consulta separa una pregunta de una aclaración pendiente.

    Se audita exactamente una vez por turno y se elimina la memoria al finalizar.
    El llamador conserva una instancia de Agente1 por conversación.
    """
    return _ejecutar_turno(pregunta, agente, agente2, nueva_consulta)["respuesta_ctr001"]


def ejecutar_paso_a_paso(pregunta: str, agente: Optional[Agente1] = None,
                        agente2=simulador_agente_2, *, nueva_consulta: bool = False) -> dict:
    """Misma ejecución y auditoría que CTR-001, mostrando la traza en consola."""
    if agente is None:
        agente = Agente1()
    print("\n=== Preprocesamiento → Query JSON → Agente 2 → Decisión → Redacción y verificación ===")
    if isinstance(pregunta, str):
        print(json.dumps(PreprocesadorAutomocion.procesar(pregunta), ensure_ascii=False, indent=2))
    detalle = _ejecutar_turno(pregunta, agente, agente2, nueva_consulta)
    print(json.dumps(detalle, ensure_ascii=False, indent=2))
    if detalle["resultado_agente1"]["estado"] != "valida":
        return detalle["resultado_agente1"]
    return detalle


# ============================================================================
# 6. BUCLE PRINCIPAL DE CONSOLA Y COMANDO PASO A PASO
# ============================================================================
def ejecutar_bateria_5_casos(agente: Optional[Agente1] = None):
    """
    Ejecuta automáticamente una batería con cinco casos de prueba:
      1. Resultados buenos
      2. Lista vacía (sin evidencia)
      3. Varias versiones (ambigüedad)
      4. Documento obsoleto
      5. Error técnico
    """
    if agente is None:
        agente = Agente1()

    casos = [
        ("CASO 1 - RESULTADOS BUENOS", "Par de apriete de los tornillos de culata del Golf 7"),
        ("CASO 2 - SIN EVIDENCIA", "Manual de montaje del alerón de titanio para el Golf 7"),
        ("CASO 3 - VARIAS VERSIONES", "Cuál es la presión nominal del circuito primario"),
        ("CASO 4 - DOCUMENTO OBSOLETO", "Procedimiento de cambio de fluido refrigerante HTM-0142"),
        ("CASO 5 - ERROR TÉCNICO", "Consulta con simular_error en el motor de búsqueda")
    ]

    print("\n" + "#" * 70)
    print("  EJECUTANDO BATERÍA DE LOS 5 CASOS DE PRUEBA (MOCK AGENTE 2 CJ-01)")
    print("#" * 70)

    for titulo, consulta in casos:
        print(f"\n>>> {titulo} <<<")
        agente.reset()
        ejecutar_paso_a_paso(consulta, agente)


def main():
    import sys

    # Si se pasa una pregunta por argumento de línea de comandos, ejecutar paso a paso y salir:
    # Ej: python -m Agents.agente1.core "par de apriete culata Golf 7"
    if len(sys.argv) > 1:
        param = " ".join(sys.argv[1:]).strip()
        if param == "--test-casos" or param == "test_casos":
            ejecutar_bateria_5_casos()
        else:
            ejecutar_paso_a_paso(param)
        return

    print("=" * 65)
    print("  AGENTE 1: CONVERSACIONAL Y PREPROCESAMIENTO (Core)")
    print(f"  Modelo: {MODELO_LLM} en {OLLAMA_URL}")
    print("  Comandos especiales:")
    print("    • 'test_casos'  -> Ejecuta los 5 casos de prueba del Agente 2")
    print("    • 'paso <texto>' -> Muestra la traza paso a paso de la pregunta")
    print("    • 'reset'       -> Reinicia la memoria de la conversación")
    print("    • 'salir'       -> Termina el programa")
    print("=" * 65)

    agente = Agente1()

    while True:
        try:
            pregunta = input("\nTú: ").strip()
        except (KeyboardInterrupt, EOFError):
            break

        if pregunta.lower() in ["salir", "exit", "quit"]:
            print("Cerrando sesión de Agente 1.")
            break
        if pregunta.lower() == "reset":
            agente.reset()
            print("[Agente 1]: Conversación reiniciada.")
            continue
        if pregunta.lower() == "test_casos":
            ejecutar_bateria_5_casos(agente)
            continue
        if pregunta.lower().startswith("paso "):
            pregunta_paso = pregunta[5:].strip()
            ejecutar_paso_a_paso(pregunta_paso, agente)
            continue
        if not pregunta:
            continue

        ejecutar_paso_a_paso(pregunta, agente)


if __name__ == "__main__":
    main()
