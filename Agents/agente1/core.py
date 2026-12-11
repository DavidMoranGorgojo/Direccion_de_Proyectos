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
import threading
import unicodedata
from collections import OrderedDict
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
# Un reintento del LLM solo tiene sentido si queda al menos este margen del presupuesto.
MIN_SEGUNDOS_REINTENTO_LLM = 3.0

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
        cluster_solicitado,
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
            cluster_solicitado,
        )
    except ImportError:
        ClienteClusterLegio = None
        cluster_solicitado = None

# ============================================================================
# 1. ESQUEMA FORMAL DEL QUERY JSON (CTR-004)
# ============================================================================
INTENCIONES_VALIDAS = {
    "diagnostico", "procedimiento", "especificacion", "normativa", "mantenimiento", "otro"
}
TIPOS_DOC_VALIDOS = {
    "manual", "ficha_tecnica", "procedimiento", "normativa", "otro",
    "boletin", "catalogo", "codigo_averia", "mantenimiento", "diagnostico",
    "advertencia", "seguridad", "operacion", "casos_servicio", "esquemas",
    "diccionario", None
}

MAPA_SINONIMOS_INTENCION = {
    "fallo": "diagnostico", "averia": "diagnostico", "analizar_fallo": "diagnostico",
    "codigo_error": "diagnostico", "sintoma": "diagnostico", "dtc": "diagnostico",
    "montaje": "procedimiento", "manual_montaje": "procedimiento", "desmontaje": "procedimiento",
    "instalacion": "procedimiento", "sustitucion": "procedimiento", "cambio": "procedimiento",
    "reparacion": "procedimiento", "paso_a_paso": "procedimiento", "proceso": "procedimiento",
    "par": "especificacion", "par_apriete": "especificacion", "tolerancia": "especificacion",
    "presion": "especificacion", "capacidad": "especificacion", "medidas": "especificacion",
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

def normalizar_tipo_documento(v: Any) -> Optional[str]:
    """Mapea tipos de documento variantes al conjunto compatible con Agente 2 (CTR-004)."""
    if not v:
        return None
    v_clean = str(v).strip().lower()
    if v_clean in {"otro", "none", "null", "general", "cualquiera", "todos"}:
        return None
    if v_clean in TIPOS_DOC_VALIDOS:
        return v_clean
    if "boletin" in v_clean or "boletín" in v_clean:
        return "boletin"
    if "diccionario" in v_clean or "glosario" in v_clean:
        return "diccionario"
    if "catalogo" in v_clean or "catálogo" in v_clean or "ficha" in v_clean or "dato" in v_clean:
        return "ficha_tecnica"
    if "historial" in v_clean or "caso" in v_clean:
        return "casos_servicio"
    if "dtc" in v_clean or "averia" in v_clean or "avería" in v_clean:
        return "codigo_averia"
    if "manten" in v_clean or "preventivo" in v_clean:
        return "mantenimiento"
    if "esquema" in v_clean or "arquitectura" in v_clean:
        return "esquemas"
    if "advertencia" in v_clean or "testigo" in v_clean:
        return "advertencia"
    if "manual" in v_clean or "guia" in v_clean or "guía" in v_clean:
        return "manual"
    if "paso" in v_clean or "proced" in v_clean:
        return "procedimiento"
    if "norma" in v_clean or "ley" in v_clean or "seguridad" in v_clean or "epi" in v_clean:
        return "seguridad"
    return None

try:
    from pydantic import BaseModel, Field, field_validator

    class FiltrosQuerySchema(BaseModel):
        version: Optional[str] = Field(default=None)
        componente: Optional[str] = Field(default=None)
        tipo_documento: Optional[str] = Field(default=None)
        codigos: List[str] = Field(default_factory=list)

        @field_validator("tipo_documento", mode="before")
        @classmethod
        def validar_tipo_doc(cls, v):
            return normalizar_tipo_documento(v)

    class OpcionesQuerySchema(BaseModel):
        top_k: int = Field(default=3)
        incluir_obsoletos: bool = Field(default=True)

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
    Valida exhaustivamente la estructura y campos del Query JSON según CTR-004.
    Funciona con Pydantic si está instalado o con validador de respaldo equivalente.
    """
    if not isinstance(datos, dict):
        return False, "La respuesta no es un diccionario JSON.", None

    # Una única normalización antes del validador opcional: mismo contrato sin SDK.
    try:
        texto = datos.get("texto_busqueda", datos.get("query_busqueda"))
        if not isinstance(texto, str) or not texto.strip():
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
        if not isinstance(filtros, dict) or not isinstance(opciones, dict):
            raise ValueError("filtros y opciones deben ser objetos")
        for nombre in ("version", "componente", "tipo_documento"):
            if filtros.get(nombre) is not None and not isinstance(filtros[nombre], str):
                raise ValueError(f"{nombre} debe ser cadena o null")
        codigos = filtros.get("codigos", [])
        if not isinstance(codigos, list) or any(not isinstance(c, str) or not c.strip() for c in codigos):
            raise ValueError("codigos debe ser una lista de cadenas no vacías")
        top_k = opciones.get("top_k", 3)
        obsoletos = opciones.get("incluir_obsoletos", True)
        if type(top_k) is not int or top_k < 1:
            raise ValueError("top_k debe ser entero positivo")
        if type(obsoletos) is not bool:
            raise ValueError("incluir_obsoletos debe ser booleano")
        limpio = {
            "trace_id": trace, "conversacion_id": conv,
            "texto_busqueda": texto.strip(), "pregunta_original": pregunta.strip(),
            "intencion": normalizar_intencion(datos.get("intencion")),
            "filtros": {"version": filtros.get("version"),
                        "componente": filtros.get("componente"),
                        "tipo_documento": normalizar_tipo_documento(filtros.get("tipo_documento")),
                        "codigos": list(dict.fromkeys(codigos))},
            "opciones": {"top_k": top_k, "incluir_obsoletos": obsoletos}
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

    # Códigos HTM
    RE_HTM = re.compile(r'\bHTM[-\s]?(\d{4})\b', re.IGNORECASE)

    # BLOQUEANTE 2: Códigos DTC estándar (P, C, B, U seguidos de 4 dígitos exactos sin espacio)
    # No afecta a 'Clase C 2019' ni a 'Serie B 2015', y normaliza 'p0301' a 'P0301'
    RE_DTC = re.compile(r'\b([pcbuPCBU]\d{4})\b')

    # BLOQUEANTE 3: Solo normaliza versiones cuando van precedidas explícitamente de versión/version/ver.
    # No modifica 'Golf V 1.9 TDI' ni motores 'V6'/'V8'
    RE_VERSION = re.compile(r'\b(?:versión|version|ver\.)\s*([vV]?\d+(?:\.\d+)*)\b', re.IGNORECASE)

    # Patrón para extracción determinista de códigos
    PATRON_EXTRACCION_CODIGOS = re.compile(
        r'\b(?:HTM-\d{4}|REF-[A-Za-z0-9]*\d[A-Za-z0-9]*|[PCBU]\d{4})\b'
    )
    PATRON_EXTRACCION_VERSIONES = re.compile(r'\bV\d+(?:\.\d+)*\b', re.IGNORECASE)

    @classmethod
    def procesar(cls, texto_usuario: str) -> Dict[str, Any]:
        """
        Ejecuta el pipeline de preprocesamiento sobre el texto.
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

        # 3. Normalización de HTM
        texto = cls.RE_HTM.sub(r'HTM-\1', texto)

        # 4. Normalización de DTCs pasando a mayúsculas sin tocar años (BLOQUEANTE 2)
        texto = cls.RE_DTC.sub(lambda m: m.group(1).upper(), texto)

        versiones_explicitas = ["V" + m.group(1).lstrip("vV") for m in cls.RE_VERSION.finditer(texto)]

        # 5. Normalización de versión solo con prefijo explícito (BLOQUEANTE 3)
        texto = cls.RE_VERSION.sub(lambda m: 'V' + m.group(1).lstrip('vV'), texto)

        # 6. Mapeo no destructivo de síntomas
        for coloquial, formal in cls.DICCIONARIO_SINTOMAS.items():
            if re.search(r'\b' + re.escape(coloquial) + r'\b', texto, re.IGNORECASE):
                texto = re.sub(
                    r'\b' + re.escape(coloquial) + r'\b',
                    f"{coloquial} ({formal})",
                    texto,
                    flags=re.IGNORECASE
                )

        texto = re.sub(r'\s+', ' ', texto).strip()

        # 7. Extracción de códigos sin duplicados y con orden determinista
        codigos_raw = cls.PATRON_EXTRACCION_CODIGOS.findall(texto)
        codigos_detectados = list(dict.fromkeys(c.upper() for c in codigos_raw))

        versiones_raw = cls.PATRON_EXTRACCION_VERSIONES.findall(texto)
        versiones_detectadas = list(dict.fromkeys(v.upper() for v in versiones_raw
                                                  if v.upper() not in {"V6", "V8"} or v.upper() in versiones_explicitas))

        return {
            "texto_procesado": texto if texto else texto_usuario.strip(),
            "codigos_detectados": codigos_detectados,
            "versiones_detectadas": versiones_detectadas
        }


# ============================================================================
# 3. PROMPT DEL SISTEMA CON FEW-SHOTS (CTR-004)
# ============================================================================
# Medido con las 40 preguntas de CJ-02 (10-12-2026): el documento esperado llegaba al redactor
# en 18 de 36 con 3 fragmentos y umbral 0,45; en 24 con 8 sin umbral; en 31 con 12 y sin
# inferir filtros de código ni componente.
FRAGMENTOS_POR_CONSULTA = 12

SYSTEM_PROMPT_AGENTE1 = """
Eres el Agente 1 de un asistente de taller que solo trata UN sistema: la gestión térmica
ThermoDrive HTM-240 de un vehículo híbrido (circuitos de motor CIR-01, batería CIR-02 y
electrónica de potencia CIR-03; componentes CMP-xx; códigos HTM-xxxx; procedimientos PRC,
boletines BOL y manuales). La documentación cubre todo lo que rodea a ese sistema: la unidad de
control TCU y su red CAN, sensores, actuadores y conectores, testigos y mensajes del cuadro, modos
de funcionamiento, herramientas, alta tensión y seguridad, mantenimiento y casos anteriores.
Tu trabajo es preparar la búsqueda en la documentación.
Los mensajes anteriores de la conversación son contexto: úsalos solo si la consulta actual depende
de ellos («¿y en qué circuito está?», «es la V1.1»).

El vehículo es siempre el mismo: NUNCA preguntes por vehículo, marca, modelo ni motor.
Las versiones del sistema son V1.0, V1.1 y V2.0. No hace falta que el técnico diga la versión:
si no la dice, usa "version": null y la búsqueda comprobará si el dato cambia entre versiones.

Elige UNA de estas tres salidas:

1. VÁLIDA (lo normal): cualquier pregunta sobre el sistema térmico: componentes, códigos,
   síntomas, valores, intervalos, kilometrajes, referencias, seguridad, testigos, procedimientos,
   boletines o documentos (también los sustituidos). Ante la duda, es VÁLIDA.
   -> Responde ÚNICAMENTE con el JSON, sin texto antes ni después.

Es VÁLIDA aunque falten detalles si la documentación puede dar una regla o un procedimiento general
(varios testigos encendidos, un testigo que no sabe nombrar), aunque pida un dato que quizá no
esté (un precio, un par de apriete) y cuando el técnico contesta con un dato, una medida o una
observación a lo que se venía hablando.

2. INCOMPLETA: solo si no hay nada concreto que buscar («el coche pita raro», «no va bien») o
   si hay varias piezas posibles y no se sabe cuál («se ha roto el sensor de temperatura»: hay
   de motor, batería, inversor y ambiente).
   -> Responde con una sola pregunta breve en texto plano sobre el dato que falta
      (versión, componente, código o síntoma).

Si ya preguntaste y el técnico responde con una pieza, un circuito o un síntoma («el motor»,
«la batería»), únelo a lo que dijo antes y es VÁLIDA: no vuelvas a preguntar. Nunca contestes
repitiendo la pregunta del técnico.

3. INVÁLIDA: claramente ajena al sistema (aire acondicionado de cabina, aceite del motor,
   ruedas, neumáticos, temas generales). Un seguimiento de la conversación nunca lo es.
   -> Responde exactamente la palabra: INVALIDA

Campos del JSON:
- "texto_busqueda": los términos técnicos de la pregunta, conservando códigos, cifras y unidades.
- "intencion": "procedimiento", "especificacion", "diagnostico", "mantenimiento", "normativa" u "otro".
- "filtros": "version" solo si el técnico dice una; "componente" y "tipo_documento" siempre null;
  "codigos" con los códigos que aparezcan (HTM-xxxx, CMP-xx, PRC-xxx, BOL-xxx).

EJEMPLO 1
Usuario: "¿Qué potencia tiene el calentador CMP-12 en una V2.0?"
Respuesta:
{
  "texto_busqueda": "potencia calentador eléctrico PTC CMP-12",
  "intencion": "especificacion",
  "filtros": {"version": "V2.0", "componente": null, "tipo_documento": null, "codigos": ["CMP-12"]}
}

EJEMPLO 2
Usuario: "Me marca HTM-0201 y va lento al cargar rápido"
Respuesta:
{
  "texto_busqueda": "HTM-0201 reducir velocidad en carga rápida causas",
  "intencion": "diagnostico",
  "filtros": {"version": null, "componente": null, "tipo_documento": null, "codigos": ["HTM-0201"]}
}

EJEMPLO 3
Usuario: "Hace un ruido raro"
Respuesta:
¿De qué zona o componente viene el ruido, o hay algún testigo encendido?
"""


INSTRUCCION_SEGUIMIENTO = """
CONVERSACIÓN PREVIA: los mensajes anteriores son la conversación con el técnico.
- Si la consulta actual es un seguimiento («¿Y su tolerancia?», «¿y en la V1.1?»), complétala con
  el componente, códigos y versión ya mencionados y genera el JSON VÁLIDO; no repreguntes datos que
  ya constan en la conversación.
- «¿Y eso cómo se arregla?», «¿dónde está ese componente?» o «¿qué compruebo primero?» son
  seguimientos VÁLIDOS: escribe en texto_busqueda el componente o código del que se hablaba.
- Si la consulta es independiente, ignora la conversación previa y no arrastres sus filtros.
"""

# Mensajes que no son consultas técnicas: se responden sin LLM ni búsqueda documental.
_SOCIAL_SALUDO = r"(?:hola|buenos dias|buenas tardes|buenas noches|buenas|saludos|hey)"
_SOCIAL_GRACIAS = r"(?:(?:muchas |mil )?gracias(?: por (?:todo|la ayuda|tu ayuda))?|(?:perfecto|vale|ok|genial) gracias)"
_SOCIAL_DESPEDIDA = r"(?:adios|hasta luego|hasta pronto|hasta manana|nos vemos|chao|chau)"
_SOCIAL_CAPACIDADES = (r"(?:(?:y )?(?:que|en que) (?:puedes|sabes) hacer|que haces|quien eres|que eres|"
                       r"para que sirves|(?:en que|como) (?:me )?puedes ayudar(?:me)?|ayuda|"
                       r"que (?:puedes|sabes) responder|que preguntas puedo hacer(?:te)?)")
_RE_SOCIAL = re.compile(
    rf"^(?P<saludo>(?:{_SOCIAL_SALUDO} ?)+)?(?:(?P<capacidades>{_SOCIAL_CAPACIDADES})|"
    rf"(?P<gracias>{_SOCIAL_GRACIAS})|(?P<despedida>{_SOCIAL_DESPEDIDA}))?$")
RESPUESTAS_SOCIALES = {
    "saludo": ("¡Hola! Soy el asistente técnico de taller del sistema ThermoDrive HTM-240. "
               "Puedo ayudarte con especificaciones, procedimientos, mantenimiento, diagnóstico y "
               "códigos de avería a partir de la documentación técnica. ¿Qué necesitas consultar?"),
    "capacidades": ("Respondo dudas técnicas del sistema ThermoDrive HTM-240 a partir de su documentación: "
                    "especificaciones de componentes, procedimientos de taller, mantenimiento, diagnóstico "
                    "de códigos de avería y advertencias de seguridad. Indico siempre el documento, la "
                    "sección y la página de donde sale cada dato. No respondo temas ajenos a la "
                    "documentación técnica. ¿Qué necesitas consultar?"),
    "gracias": "De nada. Si tienes otra duda técnica sobre el ThermoDrive HTM-240, pregúntame.",
    "despedida": "Hasta luego. Si necesitas algo más de la documentación técnica, aquí estaré.",
}

# Ventana de contexto del chat: la ven el clasificador, el redactor y el verificador.
MAX_TURNOS_MEMORIA = 10
MAX_CARACTERES_MEMORIA = 1500
SIN_RESPUESTA_VERIFICADA = "No pude dar una respuesta verificada a esa consulta."
_RE_CODIGO_CMP = re.compile(r"\bCMP[-\s]?(\d{1,4})\b", re.IGNORECASE)


def detectar_conversacional(texto: Any) -> Optional[str]:
    """Clase de un mensaje puramente social (saludo, capacidades, gracias, despedida) o None.

    Solo se reconoce si el mensaje entero es social: «Hola, ¿a qué temperatura abre el
    termostato?» sigue siendo una consulta técnica.
    """
    if not isinstance(texto, str):
        return None
    limpio = _sin_tildes_simple(texto)
    limpio = re.sub(r"[¿?¡!.,;:()\"']+", " ", limpio)
    limpio = re.sub(r"\s+", " ", limpio).strip()
    if not limpio or len(limpio) > 80:
        return None
    m = _RE_SOCIAL.match(limpio)
    if not m:
        return None
    for clase in ("capacidades", "gracias", "despedida", "saludo"):
        if m.group(clase):
            return clase
    return None


def _sin_tildes_simple(texto: str) -> str:
    texto = unicodedata.normalize("NFKD", texto.casefold())
    return "".join(c for c in texto if not unicodedata.combining(c))


def _recortar_memoria(texto: str) -> str:
    """Las respuestas muy largas se recortan en la memoria para no inflar los prompts."""
    texto = texto.strip()
    return texto if len(texto) <= MAX_CARACTERES_MEMORIA else texto[:MAX_CARACTERES_MEMORIA].rstrip() + " […]"


def codigos_cmp(texto: str) -> List[str]:
    """Códigos de componente CMP citados en el texto, normalizados a CMP-NN."""
    if not isinstance(texto, str):
        return []
    return list(dict.fromkeys(f"CMP-{int(n):02d}" for n in _RE_CODIGO_CMP.findall(texto)))


# ============================================================================
# 4. AGENTE 1: CLIENTE LLM Y ORQUESTACIÓN (A1-02, A1-03, A1-04)
# ============================================================================
_RE_RUIDO = re.compile(r"\b(?:ruid|suen|soni|silb|golpe|zumb|chirr|pita|vibra)")


class Agente1:
    def __init__(self, base_url: str = OLLAMA_URL, modelo: str = MODELO_LLM, max_turnos: int = MAX_TURNOS_MEMORIA, conversacion_id: str = "c-0001", timeout_s: Optional[float] = None, cliente_backend: Optional[Any] = None, modelo_redactor: Optional[str] = None, fallback_extractivo: bool = False, cliente_cluster: Optional[Any] = None):
        self.modelo = modelo
        self.modelo_redactor = modelo_redactor or os.environ.get("OLLAMA_MODEL_REDACTOR") or self.modelo
        self.juez = False
        self.fallback_extractivo = bool(fallback_extractivo or os.environ.get("AGENTE1_FALLBACK_EXTRACTIVO", "0").lower() in ("1", "true", "yes"))
        self.base_url = base_url
        self.max_turnos = max_turnos
        self.conversacion_id = conversacion_id
        # Presupuesto LLM del turno: con Legio manda LLM_TIMEOUT_S; si no, OLLAMA_TIMEOUT_S.
        timeout_env = os.environ.get("OLLAMA_TIMEOUT_S", "10")
        if cluster_solicitado is not None and cluster_solicitado(base_url) and os.environ.get("LLM_TIMEOUT_S"):
            timeout_env = os.environ["LLM_TIMEOUT_S"]
        self.timeout_s = float(timeout_s if timeout_s is not None else timeout_env)
        if not math.isfinite(self.timeout_s) or self.timeout_s <= 0:
            raise ValueError("LLM_TIMEOUT_S / OLLAMA_TIMEOUT_S debe ser un número positivo y finito")
        self.cliente = OpenAI(base_url=base_url, api_key="ollama", timeout=self.timeout_s,
                              max_retries=0) if OpenAI else None
        self.historial: List[Dict[str, str]] = []
        self._ultima_query: Optional[Dict[str, Any]] = None
        self.aclaraciones_consecutivas = 0
        self.consulta_pendiente = False
        self._query_pendiente = None
        self._deadline_llm = None
        self._campo_pendiente = None
        self._inicio_pendiente = None
        self.ultimo_error_llm: Optional[Dict[str, Any]] = None
        self.reintentos_llm = 0
        self.proveedor_catalogo_componentes = None
        self.cliente_backend = cliente_backend
        if self.cliente_backend is None and (os.environ.get("BACKEND_URL") or os.environ.get("ARSOFT_SERVICE_TOKEN")):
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
            if cluster_solicitado(base_url):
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

    # --- Memoria de conversación frente a estado de la consulta pendiente ----------------
    # ``historial`` es la memoria de la conversación (una instancia por conversacion_id):
    # guarda los intercambios completados, en una ventana de ``max_turnos``, para que una
    # pregunta de seguimiento («¿Y cuál es su tolerancia?») conserve el contexto.
    # ``consulta_pendiente``, ``_query_pendiente``, ``_campo_pendiente`` y
    # ``aclaraciones_consecutivas`` son el estado temporal de una consulta que espera
    # aclaración. Antes, ``finalizar_consulta`` vaciaba también el historial al empezar cada
    # pregunta, incluida la memoria recién restaurada desde Backend (CTR-007).

    def reset(self):
        """Olvida la conversación completa (memoria y consulta pendiente)."""
        self.olvidar_conversacion()
        logger.info("Historial de conversación reiniciado.")

    def olvidar_conversacion(self):
        """Empieza de cero: borra también la memoria de la conversación."""
        self.historial.clear()
        self._ultima_query = None
        self.finalizar_consulta()

    def finalizar_consulta(self):
        """Cierra la consulta en curso: borra solo el estado temporal, no la memoria."""
        self.aclaraciones_consecutivas = 0
        self.consulta_pendiente = False
        self._query_pendiente = None
        self._campo_pendiente = None
        self._inicio_pendiente = None

    def _abandonar_pendiente(self):
        """Una consulta que termina sin resolverse no deja sus repreguntas en la memoria."""
        if self._inicio_pendiente is not None:
            self.historial = self.historial[:self._inicio_pendiente]
        self.finalizar_consulta()

    def recordar_intercambio(self, pregunta: str, respuesta: str):
        """Añade a la memoria un intercambio completado (pregunta y texto de la respuesta)."""
        if isinstance(pregunta, str) and pregunta.strip() and isinstance(respuesta, str) and respuesta.strip():
            self._guardar_turno(pregunta.strip(), _recortar_memoria(respuesta))

    def restaurar_memoria_desde_backend(self, cliente_backend: Optional[Any] = None, limit: Optional[int] = None) -> int:
        """CTR-007: Carga el historial previo desde el Backend (GET /chats/{cid}) para reconstruir el contexto."""
        if cliente_backend is None:
            try:
                from .cliente_backend import ClienteBackendAgentes
                cliente_backend = ClienteBackendAgentes()
            except Exception as e:
                logger.warning(f"No se pudo instanciar ClienteBackendAgentes para CTR-007: {e}")
                return 0
        # Una sola lectura por sesión: evita pedir el mismo historial en cada turno.
        self._memoria_restaurada = True
        try:
            mensajes = cliente_backend.obtener_historial(self.conversacion_id, limit=limit or self.max_turnos * 2)
        except Exception as e:
            logger.warning(f"Error al obtener historial CTR-007 desde backend: {e}")
            return 0
        if not mensajes:
            return 0
        self.historial.clear()
        self.finalizar_consulta()
        cargados = 0
        for m in mensajes:
            if not isinstance(m, dict):
                continue
            rol = m.get("role") or m.get("rol")
            contenido = m.get("contenido")
            if rol in ("user", "assistant", "usuario", "asistente") and isinstance(contenido, str) and contenido.strip():
                rol_norm = "user" if rol in ("user", "usuario") else "assistant"
                texto = contenido if rol_norm == "user" else _recortar_memoria(contenido)
                self.historial.append({"role": rol_norm, "content": texto})
                cargados += 1
        if len(self.historial) > self.max_turnos * 2:
            self.historial = self.historial[-self.max_turnos * 2:]
        logger.info(f"CTR-007: Restaurados {cargados} mensajes de historial para conversación {self.conversacion_id}")
        return cargados

    def pedir_aclaracion(self, entrada: str, mensaje: str, campo: Optional[str] = None) -> dict:
        """Dos repreguntas como máximo; después se abstiene y termina la consulta.

        La pregunta y la repregunta quedan en la memoria, de modo que los datos que el
        técnico aporte en varios turnos se acumulan. Tras la abstención la consulta pendiente
        se descarta y el siguiente mensaje empieza una consulta nueva (no queda bloqueado).
        """
        if self.aclaraciones_consecutivas >= 2:
            self._abandonar_pendiente()
            return {"estado": "sin_evidencia", "mensaje":
                    "No puedo resolver la consulta tras dos aclaraciones. Inicia una nueva consulta con los datos técnicos necesarios."}
        if not self.consulta_pendiente:
            self._inicio_pendiente = len(self.historial)
        self.aclaraciones_consecutivas += 1
        self.consulta_pendiente = True
        if campo is not None:
            self._campo_pendiente = campo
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

    @contextmanager
    def pausa_presupuesto_llm(self):
        """Excluye del presupuesto del LLM el tiempo de otra etapa (la recuperación del Agente 2).

        Sin esto, una recuperación de 13-37 s consumía el presupuesto compartido y el
        redactor recibía un tiempo restante nulo o casi nulo.
        """
        if self._deadline_llm is None:
            yield
            return
        inicio = time.monotonic()
        try:
            yield
        finally:
            if self._deadline_llm is not None:
                self._deadline_llm += time.monotonic() - inicio

    def _consultar_cluster(self, mensajes: List[Dict[str, str]], rol: str, deadline: float) -> Optional[str]:
        """Llamada al clúster con diagnóstico tipado y, como mucho, un reintento.

        Solo se reintenta un fallo transitorio (respuesta vacía, truncada o HTTP 429/5xx)
        y solo si queda presupuesto suficiente. Si el modelo potente devuelve una respuesta
        vacía o truncada, el reintento usa el rol rápido, que no agota el límite de tokens
        razonando. Nunca se reintentan credenciales, rutas, túnel, formato ni timeouts.
        El último fallo queda en ``ultimo_error_llm`` para el diagnóstico interno.
        """
        self.ultimo_error_llm = None
        self.reintentos_llm = 0
        roles = [rol]
        while True:
            restante = deadline - time.monotonic()
            if restante <= 0:
                self.ultimo_error_llm = self.ultimo_error_llm or {
                    "tipo": "timeout", "detalle": "Presupuesto del modelo agotado.", "rol": roles[-1]}
                return None
            try:
                return self.cliente_cluster.consultar(mensajes=mensajes, rol=roles[-1], timeout_s=restante)
            except Exception as exc:
                tipo = getattr(exc, "tipo", "desconocido")
                transitorio = bool(getattr(exc, "transitorio", False))
                self.ultimo_error_llm = {"tipo": tipo, "detalle": str(exc).splitlines()[0][:200],
                                         "rol": roles[-1], "transitorio": transitorio}
                logger.warning("Fallo del clúster Legio [rol: %s, tipo: %s]: %s",
                               roles[-1], tipo, self.ultimo_error_llm["detalle"])
                quedan = deadline - time.monotonic()
                if not transitorio or self.reintentos_llm >= 1 or quedan < MIN_SEGUNDOS_REINTENTO_LLM:
                    return None
                self.reintentos_llm += 1
                siguiente = "rapido" if (roles[-1] == "potente" and tipo in ("vacia", "truncada", "no_disponible")) else roles[-1]
                if roles[-1] == "rapido" and tipo == "vacia":
                    # A veces solo devuelve razonamiento y, a temperatura 0, repetiría lo mismo.
                    siguiente = "potente"
                roles.append(siguiente)

    def _codigo_error_llm(self) -> str:
        """codigo_error de CTR-001 para un fallo del LLM: tiempo_agotado o modelo_no_disponible."""
        tipo = (getattr(self, "ultimo_error_llm", None) or {}).get("tipo")
        return "tiempo_agotado" if tipo == "timeout" else "modelo_no_disponible"

    def _consultar_llm(self, mensajes: List[Dict[str, str]], *args, **kwargs) -> Optional[str]:
        """
        Realiza la inferencia contra el clúster Legio (si está activo) o contra Ollama en localhost.
        Soporta el SDK oficial de OpenAI o fallback nativo con urllib (sin dependencias pip).
        """
        deadline = self._deadline_llm or (time.monotonic() + self.timeout_s)
        # El SDK no hace reintentos internos; todos los intentos comparten presupuesto.
        restante = deadline - time.monotonic()
        if restante <= 0:
            self.ultimo_error_llm = {"tipo": "timeout", "detalle": "Presupuesto del modelo agotado.", "rol": None}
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
            return self._consultar_cluster(mensajes, rol_efectivo, deadline)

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
        self.ultimo_error_llm = {"tipo": "timeout" if time.monotonic() >= deadline else "no_disponible",
                                 "detalle": "Sin respuesta utilizable del modelo local.", "rol": None}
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
        if nueva_consulta or nueva:
            # Cambio de tema explícito: no se arrastra contexto de la conversación anterior.
            self.reset()
        elif not self.consulta_pendiente:
            # Consulta nueva: se cierra el estado temporal, pero se conserva la memoria.
            self.finalizar_consulta()

        # Saludos, agradecimientos, despedidas y capacidades: sin LLM ni búsqueda documental.
        clase_social = detectar_conversacional(entrada_usuario)
        if clase_social:
            return {"estado": "conversacional", "clase": clase_social,
                    "mensaje": RESPUESTAS_SOCIALES[clase_social]}

        # Componentes inexistentes: se comprueban contra el catálogo antes de repreguntar.
        desconocidos = self._componentes_desconocidos(entrada_usuario)
        if desconocidos:
            self._abandonar_pendiente()
            lista = ", ".join(desconocidos)
            return {"estado": "sin_evidencia", "codigos_desconocidos": desconocidos,
                    "mensaje": (f"{'El componente' if len(desconocidos) == 1 else 'Los componentes'} {lista} "
                                f"no {'figura' if len(desconocidos) == 1 else 'figuran'} en el catálogo de "
                                "componentes del ThermoDrive HTM-240 (HTM240-CAT-001). Revisa el código "
                                "o indica el nombre del componente.")}

        with self.presupuesto_llm():
            resultado = self._procesar_consulta(entrada_usuario)
        if resultado["estado"] == "aclaracion":
            return self.pedir_aclaracion(entrada_usuario, resultado["mensaje"])
        if resultado["estado"] != "valida":
            self._abandonar_pendiente()
        return resultado

    def _componentes_desconocidos(self, texto: str) -> List[str]:
        """Códigos CMP del texto que no existen en el catálogo; [] si no hay catálogo disponible.

        Un catálogo no disponible nunca bloquea la consulta: el Agente 2 sigue decidiendo.
        """
        proveedor = getattr(self, "proveedor_catalogo_componentes", None)
        codigos = codigos_cmp(texto)
        if not codigos or proveedor is None:
            return []
        try:
            conocidos = proveedor()
        except Exception as exc:
            logger.warning("Catálogo de componentes no disponible (%s).", type(exc).__name__)
            return []
        if not conocidos:
            return []
        conocidos = {str(c).strip().upper() for c in conocidos}
        return [c for c in codigos if c not in conocidos]

    def _procesar_consulta(self, entrada_usuario: str) -> Dict[str, Any]:
        """
        Flujo de procesamiento:
          1. Preprocesamiento determinista (limpieza, normalización y extracción de códigos).
          2. Consulta al LLM.
          3. Tratamiento de respuestas y validación estricta de JSON CTR-004.
        """
        if not isinstance(entrada_usuario, str) or not entrada_usuario.strip():
            return {"estado": "error", "mensaje": "La consulta debe ser texto no vacío."}
        # Paso 1: Preprocesamiento de texto
        datos_prep = PreprocesadorAutomocion.procesar(entrada_usuario)
        texto_limpio = datos_prep["texto_procesado"]
        codigos_detectados = datos_prep["codigos_detectados"]

        # Respuesta a una aclaración de versión: se reutiliza la consulta pendiente (con sus
        # códigos y filtros) y solo se completa la versión, sin volver a pasar por el LLM.
        respuesta_breve = len(texto_limpio.split()) <= 8
        solo_version = re.fullmatch(r"(?:es\s+)?(?:la\s+)?(?:versi[oó]n\s+)?V\d+(?:\.\d+)*[.!]?",
                                    texto_limpio, re.IGNORECASE)
        # Un mensaje que es solo una versión repite además la última consulta resuelta.
        base_query = self._query_pendiente or (self._ultima_query if solo_version else None)
        if (base_query and len(datos_prep["versiones_detectadas"]) == 1
                and (solo_version or (self._campo_pendiente == "version" and respuesta_breve))):
            query = json.loads(json.dumps(base_query))
            query["filtros"]["version"] = datos_prep["versiones_detectadas"][0]
            query["trace_id"] = f"t-{uuid.uuid4().hex[:6]}"
            query["pregunta_original"] = entrada_usuario
            return {"estado": "valida", "query_json": query, "entidades_detectadas": datos_prep}

        # Paso 2: Preparar contexto para el LLM (con la conversación previa, si la hay)
        sistema = SYSTEM_PROMPT_AGENTE1 + (INSTRUCCION_SEGUIMIENTO if self.historial else "")
        mensajes = [
            {"role": "system", "content": sistema}
        ] + self.historial + [
            {"role": "user", "content": texto_limpio}
        ]

        # Paso 3: Invocación al LLM
        salida_llm = self._consultar_llm(mensajes)
        if not isinstance(salida_llm, str) or not salida_llm.strip():
            tipo = (self.ultimo_error_llm or {}).get("tipo")
            if getattr(self, "cliente_cluster", None) is not None:
                mensaje_err = {
                    "tunel": "No se pudo conectar con el clúster Legio. Verifica el túnel SSH en localhost:4000.",
                    "autenticacion": "El clúster Legio rechazó la clave. Revisa LLM_KEY o ~/.config/llm-gvis/api_key.",
                    "timeout": "El modelo del clúster Legio no respondió a tiempo.",
                    "vacia": "El modelo del clúster Legio respondió sin contenido.",
                    "truncada": "El modelo del clúster Legio agotó el límite de tokens sin terminar.",
                    "no_disponible": "El modelo del clúster Legio no está disponible temporalmente.",
                }.get(tipo, "No se obtuvo una respuesta utilizable del clúster Legio.")
            else:
                mensaje_err = "No se pudo conectar con Ollama. Verifica que 'ollama serve' esté activo."
            return {
                "estado": "error",
                "codigo_error": self._codigo_error_llm(),
                "mensaje": mensaje_err,
                "diagnostico_llm": self.ultimo_error_llm,
            }

        salida_strip = salida_llm.strip()

        # Paso 4: Evaluar respuesta

        # A) Detección de rechazo (Inválida)
        if salida_strip.upper().startswith("INVALIDA"):
            return {
                "estado": "rechazo",
                "mensaje": "Lo siento, solo puedo resolver dudas técnicas sobre el sistema térmico ThermoDrive HTM-240."
            }

        # B) Detección de intento de JSON (BLOQUEANTE 5)
        parece_json = salida_strip.startswith("{") or '"texto_busqueda"' in salida_strip or '"intencion"' in salida_strip or '"query_busqueda"' in salida_strip

        if not parece_json:
            # C) Aclaración (Incompleta): solo la pregunta, sin el razonamiento que a veces la acompaña.
            pregunta_llm = re.search(r"¿.*\?", salida_strip, re.DOTALL)
            if pregunta_llm:
                mensaje = pregunta_llm.group(0)
                # El modelo copia a veces la pregunta del ejemplo del prompt, aunque nadie hable de ruidos.
                if "viene el ruido" in mensaje and not _RE_RUIDO.search(_canonizar(texto_limpio)):
                    mensaje = "¿Qué testigo, código de avería o síntoma concreto observas?"
                return {"estado": "aclaracion", "mensaje": mensaje}
            if re.search(r"\bINVALIDA\b", salida_strip):
                return {"estado": "rechazo",
                        "mensaje": "Lo siento, solo puedo resolver dudas técnicas sobre el sistema térmico ThermoDrive HTM-240."}
            # Salida que no es ninguna de las tres: se busca con lo que ha dicho el técnico.
            logger.warning("El clasificador no devolvió una salida reconocible; se busca con la consulta.")
            previo = next((m["content"] for m in reversed(self.historial) if m.get("role") == "user"), "")
            salida_strip = json.dumps({"texto_busqueda": f"{previo} {texto_limpio}".strip(), "intencion": "otro",
                                       "filtros": {"version": None, "componente": None,
                                                   "tipo_documento": None, "codigos": []}}, ensure_ascii=False)
            parece_json = True

        if parece_json:
            match_json = re.search(r'\{.*\}', salida_strip, re.DOTALL)
            if not match_json:
                logger.warning("Salida del modelo parece JSON pero no tiene delimitadores válidos (truncado).")
                return {
                    "estado": "error",
                    "mensaje": "Respuesta truncada o JSON malformado recibido del modelo LLM."
                }

            try:
                query_dict = json.loads(match_json.group(0))
            except json.JSONDecodeError as err:
                logger.warning(f"Error al decodificar JSON del modelo: {err}")
                return {
                    "estado": "error",
                    "mensaje": "Respuesta truncada o JSON malformado recibido del modelo LLM."
                }

            # Compatibilidad si el LLM usó query_busqueda
            if "query_busqueda" in query_dict and "texto_busqueda" not in query_dict:
                query_dict["texto_busqueda"] = query_dict["query_busqueda"]

            # Inyectar campos de infraestructura de CTR-004 de forma determinista
            query_dict["trace_id"] = f"t-{uuid.uuid4().hex[:6]}"
            query_dict["conversacion_id"] = self.conversacion_id
            query_dict["pregunta_original"] = texto_limpio

            # Inyectar filtros estructurados
            filtros = query_dict.get("filtros", {})
            if not isinstance(filtros, dict):
                return {"estado": "error", "mensaje": "El campo filtros no cumple CTR-004."}

            # Incorporar códigos detectados por regex deterministamente
            codigos_existentes = filtros.get("codigos") or []   # el modelo escribe null si no hay
            if not isinstance(codigos_existentes, list) or any(not isinstance(c, str) for c in codigos_existentes):
                return {"estado": "error", "mensaje": "El campo codigos no cumple CTR-004."}
            filtros["codigos"] = list(dict.fromkeys(codigos_existentes + codigos_detectados))
            versiones = datos_prep["versiones_detectadas"]
            if not versiones and filtros.get("version"):
                # El modelo a veces pone una versión que nadie ha dicho: solo vale la que el técnico
                # mencionó antes en la conversación.
                dichas = {v for m in self.historial if m.get("role") == "user"
                          for v in PreprocesadorAutomocion.procesar(str(m.get("content", "")))["versiones_detectadas"]}
                if filtros["version"] not in dichas:
                    filtros["version"] = None
            if len(versiones) == 1:
                filtros["version"] = versiones[0]
            elif len(versiones) > 1:
                # El usuario ya dijo qué versiones le interesan (p. ej. una comparación): no se
                # repregunta ni se filtra por una sola; la búsqueda conserva todas las versiones.
                filtros["version"] = None
                texto_busq = str(query_dict.get("texto_busqueda") or texto_limpio)
                faltan = [v for v in versiones if v.lower() not in texto_busq.lower()]
                query_dict["texto_busqueda"] = " ".join([texto_busq] + faltan)
            query_dict["filtros"] = filtros

            # El número de fragmentos lo fija el sistema, no el modelo.
            # Unas opciones mal formadas se dejan como están para que el contrato las rechace.
            opciones = query_dict.get("opciones", {"incluir_obsoletos": True})
            if isinstance(opciones, dict):
                opciones = {**opciones, "top_k": FRAGMENTOS_POR_CONSULTA}
            query_dict["opciones"] = opciones

            # Si contesta a una repregunta nuestra, se busca también con lo que dijo antes: es la misma
            # consulta («tres testigos encendidos» + «el de batería…»).
            if self._inicio_pendiente is not None and isinstance(query_dict.get("texto_busqueda"), str):
                dicho = [str(m.get("content", "")) for m in self.historial[self._inicio_pendiente:]
                         if m.get("role") == "user"]
                query_dict["texto_busqueda"] = " ".join([*dicho, query_dict["texto_busqueda"]]).strip()

            # Validar esquema contractual CTR-004
            es_valido, error_val, query_validado = validar_esquema_query_json(query_dict)
            if not es_valido:
                logger.warning(f"Fallo de validación de contrato CTR-004: {error_val}")
                return {
                    "estado": "error",
                    "mensaje": f"El Query JSON generado no cumple el contrato CTR-004: {error_val}"
                }

            # La memoria guarda la respuesta final del turno (_ejecutar_turno), no el JSON interno.
            self._ultima_query = query_validado
            return {
                "estado": "valida",
                "query_json": query_validado,
                "entidades_detectadas": datos_prep
            }

    def _guardar_turno(self, entrada: str, salida: str):
        self.historial.append({"role": "user", "content": entrada})
        self.historial.append({"role": "assistant", "content": salida})
        if len(self.historial) > self.max_turnos * 2:
            sobrantes = len(self.historial) - self.max_turnos * 2
            self.historial = self.historial[-self.max_turnos * 2:]
            if self._inicio_pendiente is not None:
                self._inicio_pendiente = max(0, self._inicio_pendiente - sobrantes)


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
Eres el Redactor Técnico del asistente de taller (Reto ARSOFT).
Responde a la consulta del técnico usando ÚNICAMENTE las evidencias proporcionadas.
La respuesta se verifica automáticamente frase a frase.

CÓMO RESPONDER:
1. Contesta primero y directamente lo que se pregunta, con todos los datos pedidos (valores,
   componentes, pasos o condiciones). No copies fichas enteras ni añadas lo que no se pide.
   No empieces por «Sí» ni «No». Si hay que comparar una medida, un kilometraje o un tiempo con
   un límite, escribe primero el límite o rango, después el dato del técnico y al final la
   conclusión (correcto, avería, fuera de plazo…).
2. Si la consulta indica una versión del vehículo, usa lo que aplique a esa versión. Si un
   boletín (BOL) corrige un manual, plan, catálogo o procedimiento, prevalece el boletín.
3. Si el dato cambia según la versión y no se ha indicado, da cada valor con su versión y
   pide al técnico que confirme la suya.
   Si las evidencias aplicables al caso obligan a detener el vehículo o prohíben una acción,
   dilo en la primera frase.
4. No uses un documento sustituido u obsoleto como dato vigente. Si preguntan por él o por un
   dato antiguo, di que está sustituido y cuál es el dato vigente.
   Los casos del historial (HIS) son intervenciones pasadas, no normas ni valores de referencia:
   úsalos solo si aportan algo y di que es un caso anterior.

REGLAS DE CERO ALUCINACIÓN:
5. Cada frase con contenido técnico termina con la cita del fragmento que la respalda entre
   corchetes, usando su alias corto, p. ej. [E1]. Si combina dos fragmentos: [E1, E3].
6. Cita solo alias de la lista de evidencias.
7. Conserva exactamente los valores, unidades, tolerancias, códigos, versiones, negaciones y
   condiciones (p. ej. «solo en frío»).
8. No añadas nada que no figure en las evidencias. Si falta uno de los datos pedidos, escribe
   «no indicado en la documentación».
9. La cita es la del fragmento donde está escrito el dato, no otra del mismo documento.
10. Si ninguna evidencia contesta a la consulta, responde exactamente SIN_DATOS.
11. Sé breve: como máximo 150 palabras. Resume los procedimientos en sus pasos esenciales. Incluye las precauciones de seguridad que apliquen. No escribas una sección de
    fuentes: el sistema las muestra aparte.
"""


PROMPT_JUEZ = """
Eres el verificador de un asistente de taller. Recibes la consulta del técnico, unos fragmentos
de documentación y afirmaciones numeradas, cada una con los fragmentos que cita.
Una afirmación está respaldada si se deduce de los fragmentos que cita: valen las paráfrasis y
las conclusiones directas (comparar una medida del técnico con un rango, aplicar una condición
o una corrección de un boletín).
No está respaldada si cambia cifras, unidades, versiones, componentes, negaciones o
condiciones, si dice lo contrario que el fragmento o si añade algo que el fragmento no dice.
Comprueba las comparaciones de cifras y los «sí» y «no»: una frase que diga que no se supera un
límite que sí se supera, o que contradiga a otra de la misma respuesta, no está respaldada.
Las afirmaciones son frases seguidas de una misma respuesta: léelas en orden, porque una
conclusión («por lo tanto…», «en ese caso…») se apoya en las anteriores.
Los datos que aporta el técnico en la consulta describen su caso; no prueban nada sobre la
documentación. Ante la duda, no está respaldada.
Responde SOLO con JSON: {"no_respaldadas": [números]} (lista vacía si todas lo están).
"""


def _motivo_fallo_verificacion(check: Dict[str, Any]) -> str:
    """Instrucción de corrección según el fallo real de la verificación."""
    if check.get("citas_falsas"):
        return f"Has citado identificadores que no están entre las evidencias: {check['citas_falsas']}."
    if not check.get("citas_validas"):
        return "No has citado ningún fragmento."
    return ("Alguna frase no está respaldada por la evidencia que cita (valor, código, versión, "
            "negación o condición distinta, o una frase sin cita).")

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
# «2. » al principio de una línea numera un paso: no es una cifra que respaldar.
_RE_NUMERACION = re.compile(r"(?m)^[ \t]*\d{1,2}[.)][ \t]+")


def _dividir_oraciones(texto: str) -> List[str]:
    """Divide un bloque de texto en oraciones no vacías preservando su orden."""
    return [o.strip() for o in re.split(r"(?<=[.!?])\s+(?=[A-ZÁÉÍÓÚÑ¿¡])|\n+", texto) if o.strip()]


# --- Verificación determinista del respaldo (REQ-AG1-04) ---------------------------
# Antes se exigía copia literal de oraciones completas: se rechazaban paráfrasis fieles,
# cambios de unidades («92 C +/-2» frente a «92 °C ± 2 °C») y la sección de fuentes que el
# propio prompt pedía. Ahora cada oración se contrasta con las evidencias que cita mediante
# reglas deterministas y conservadoras: cifras, identificadores, versiones y comparadores
# exactos; cobertura mínima de palabras de contenido; negaciones y condiciones restrictivas
# conservadas; y que cada fuente citada aporte algo a la oración.

_PALABRAS_NUMERO = {"cero": "0", "dos": "2", "tres": "3", "cuatro": "4", "cinco": "5", "seis": "6",
                    "siete": "7", "ocho": "8", "nueve": "9", "diez": "10"}
_PARADAS = {"el", "la", "los", "las", "un", "una", "unos", "unas", "de", "del", "en", "para", "por",
            "con", "que", "cual", "como", "es", "son", "se", "al", "y", "o", "u", "a", "su", "sus",
            "lo", "le", "les", "este", "esta", "estos", "estas", "ese", "esa", "hay", "tiene", "tienen",
            "debe", "deben", "segun", "indica", "indican", "valor", "dato", "datos"}
_NEGACIONES = {"no", "nunca", "jamas", "ni", "sin", "prohibido", "prohibida", "evitar", "evite"}
_RESTRICTIVAS = {"solo", "solamente", "unicamente", "exclusivamente", "excepto", "salvo", "siempre",
                 "frio", "caliente", "antes", "despues", "minimo", "minima", "maximo", "maxima",
                 "cuando", "mientras"}
_PALABRAS_FUENTE = {"pag", "pagina", "seccion", "documento", "doc", "fuente", "fuentes", "edicion"}
_RE_ID_TECNICO = re.compile(r"\b[a-z]{1,6}\d*(?:-[a-z0-9]+)*-\d+[a-z0-9]*(?:@[\d.]+)?\b")
_RE_VERSION_TOKEN = re.compile(r"\bv\d+(?:\.\d+)+\b")
_RE_NUMERO = re.compile(r"(?<![\w.])-?\d+(?:\.\d+)?")
_RE_NO_INDICADO = re.compile(r"\bno\s+(?:esta|estan|viene|vienen|figura|figuran|aparece|aparecen|se\s+)?\s*"
                             r"(?:indicad[oa]s?|especificad[oa]s?|recogid[oa]s?)\s+en\s+la\s+documentacion\b"
                             r"|\bno\s+indicado\s+en\s+la\s+documentacion\b")


def _sin_tildes(texto: str) -> str:
    texto = unicodedata.normalize("NFKD", texto.casefold())
    return "".join(c for c in texto if not unicodedata.combining(c))


def _canonizar(texto: str) -> str:
    """Forma canónica para comparar: unidades, tolerancias, rangos y números unificados."""
    t = texto.replace("[DOCUMENTO SUSTITUIDO]", " ").replace("[DOCUMENTO OBSOLETO]", " ")
    # Los modelos escriben «CMP‑02» y «3‑5» con guiones tipográficos: sin normalizarlos no se
    # reconocía el código y la respuesta correcta se descartaba.
    t = t.replace("\u2010", "-").replace("\u2011", "-").replace("\u2012", "-")
    t = t.replace("º", "°").replace("−", "-").replace("–", "-").replace("—", "-")
    t = _sin_tildes(t)
    t = re.sub(r"\+\s*/\s*-|\+\s*-(?=\s*\d)|\bmas\s*/?\s*menos\b|±|\btolerancias?\b", " ± ", t)
    t = re.sub(r"\bgrados\s+(?:celsius|centigrados)\b|°\s*c\b|\bgrados\b|°", " ° ", t)
    t = re.sub(r"(\d)\s*c\b", r"\1 ° ", t)                     # «92 C» o «92C»
    t = re.sub(r"(?<=\d)\s*-\s*(?=\d)", " a ", t)               # rango «90-94»
    t = re.sub(r"(?<=\d),(?=\d)", ".", t)                       # decimal con coma
    t = re.sub(r"(?<=\d)\.(?=\d{3}(?!\d))", "", t)              # miles «60.000»
    t = re.sub(r"\b(" + "|".join(_PALABRAS_NUMERO) + r")\b", lambda m: _PALABRAS_NUMERO[m.group(1)], t)
    return t


def _raiz(palabra: str) -> str:
    return palabra[:5] if len(palabra) > 5 else palabra


# «HTM240-DIA-001 > 4.3» es documento y apartado, no un «mayor que».
_RE_RUTA_APARTADO = re.compile(r"(\b[a-z]+\d*-[a-z]+-\d+)\s*>\s*(?=\d)")
# Un «2.» suelto es la numeración de una lista que quedó separada de su paso.
_RE_NUMERO_DE_LISTA = re.compile(r"\W*\d{1,2}[.)]\W*")


def _analizar(texto: str) -> Dict[str, set]:
    """Rasgos verificables de un texto: identificadores, versiones, números, palabras y comparadores."""
    t = _RE_RUTA_APARTADO.sub(r"\1 ", _canonizar(texto))
    ids = set(_RE_ID_TECNICO.findall(t))
    versiones = set(_RE_VERSION_TOKEN.findall(t))
    resto = _RE_VERSION_TOKEN.sub(" ", _RE_ID_TECNICO.sub(" ", t))
    numeros = {n.lstrip("+") for n in _RE_NUMERO.findall(resto)}
    numeros = {n[:-2] if n.endswith(".0") else n for n in numeros}
    crudas = set(re.findall(r"[a-zñ]+", resto))
    palabras = {_raiz(p) for p in crudas if len(p) > 2 and p not in _PARADAS}
    # Los códigos alfanuméricos sin guion (DTC P0301) cuentan como identificadores.
    ids |= {p for p in re.findall(r"\b[a-z]\d{3,}\b", resto)}
    comparadores = set(re.findall(r"[<>≤≥±]", t))
    return {"ids": ids, "versiones": versiones, "numeros": numeros, "palabras": palabras,
            "crudas": crudas, "comparadores": comparadores}


def _texto_metadatos(ev: Dict[str, Any]) -> str:
    meta = ev.get("metadata") or {}
    partes = [str(meta.get(c, "")) for c in ("documento", "seccion", "pagina", "version", "version_documento")]
    partes += [str(v) for v in (meta.get("versiones") or [])]
    return " ".join(p for p in partes if p and p != "None")


def _es_encabezado(linea: str) -> bool:
    """Encabezados de formato sin contenido verificable (p. ej. «**Procedimiento técnico**:»)."""
    limpio = linea.strip()
    if not limpio or _RE_CITA_BLOQUE.search(limpio) or re.search(r"\d", limpio):
        return False
    marcado = limpio.startswith(("#", "**")) or limpio.endswith(":")
    palabras = re.findall(r"[^\W\d_]+", limpio)
    return marcado and 0 < len(palabras) <= 5


def _oracion_respaldada(oracion: str, citadas: List[Dict[str, Any]],
                        pregunta: Optional[str] = None) -> Optional[bool]:
    """True si la oración está respaldada, False si no, None si no contiene afirmación.

    Con ``pregunta`` solo se exigen los datos exactos (el sentido lo comprueba el juez) y se
    admiten además los que aporta el técnico y los metadatos del fragmento citado."""
    if _RE_NUMERO_DE_LISTA.fullmatch(oracion):
        return None
    claim = _analizar(_RE_LISTA_PREFIJO.sub("", oracion))
    contenido = claim["palabras"] | claim["numeros"] | claim["ids"] | claim["versiones"]
    if not contenido:
        return None

    oraciones_ev = []          # (rasgos, id) de cada oración de las evidencias citadas
    rasgos_ev = []
    for ev in citadas:
        oraciones_ev.extend((_analizar(o), ev["chunk_id"]) for o in _dividir_oraciones(ev["texto"]))
        rasgos_ev.append(_analizar(ev["texto"]))
    union = {k: set().union(*(r[k] for r in rasgos_ev)) for k in claim}
    referencia_fuente = bool(claim["crudas"] & _PALABRAS_FUENTE)
    if referencia_fuente:
        # Referencias a la fuente: se admiten los datos de sus metadatos (página, sección...).
        meta = [_analizar(_texto_metadatos(ev)) for ev in citadas]
        for k in ("ids", "versiones", "numeros", "palabras"):
            union[k] |= set().union(*(m[k] for m in meta))
        union["palabras"] |= {_raiz(p) for p in _PALABRAS_FUENTE}

    if pregunta is not None:
        for k in ("numeros", "ids", "versiones"):
            union[k] |= _analizar(pregunta)[k]
        # De los metadatos, la página y la sección no son datos técnicos (solo si se citan como fuente).
        for ev in citadas:
            for k in ("ids", "versiones"):
                union[k] |= _analizar(_texto_metadatos(ev))[k]
    # 1. Cifras, identificadores, versiones y comparadores: exactos.
    for clave in ("numeros", "ids", "versiones", "comparadores"):
        if not claim[clave] <= union[clave]:
            return False
    if _RE_DISPENSA.search(_canonizar(oracion)) and not any(
            _RE_DISPENSA.search(_canonizar(ev["texto"])) for ev in citadas):
        return False
    if pregunta is not None:
        return True
    # 2. Cobertura mínima de las palabras de contenido.
    if claim["palabras"]:
        cubiertas = len(claim["palabras"] & union["palabras"]) / len(claim["palabras"])
        if cubiertas < 0.6:
            return False
    # 3. Cada fuente citada debe aportar algo a la oración (no atribuir a fuentes ajenas).
    for r, ev in zip(rasgos_ev, citadas):
        meta_ev = _analizar(_texto_metadatos(ev)) if referencia_fuente else None
        aporta = contenido & (r["palabras"] | r["numeros"] | r["ids"] | r["versiones"])
        if meta_ev is not None:
            aporta |= contenido & (meta_ev["ids"] | meta_ev["numeros"] | meta_ev["versiones"])
        if not aporta:
            return False
    # 4. Polaridad y condiciones respecto a la oración de evidencia más parecida.
    def solape(r):
        return len(contenido & (r["palabras"] | r["numeros"] | r["ids"] | r["versiones"]))
    if oraciones_ev:
        mejor = max(oraciones_ev, key=lambda par: solape(par[0]))[0]
        if solape(mejor):
            if bool(claim["crudas"] & _NEGACIONES) != bool(mejor["crudas"] & _NEGACIONES):
                return False
            if not (mejor["crudas"] & _RESTRICTIVAS) <= claim["crudas"]:
                return False
    return True


_RE_CITAS_SEGUIDAS = re.compile(r"\]\s*[,;]?\s*\[")
_RE_FALTA_DATO = re.compile(r"\bno\b.{0,40}\b(?:indica|especifica|recoge|menciona|detalla|figura|incluye)\w*\b"
                            r".{0,80}")


# Decir que la documentación calla sobre detenerse no se puede comprobar con los fragmentos citados
# (la orden puede estar en otro apartado) y suena a permiso para seguir circulando.
_CALLA = (r"(?:\bno\s+(?:se\s+|esta\s+|viene\s+)?(?:indica|especifica|menciona|establece|recoge|detalla|figura)\w*\b"
          r"|\bno\s+(?:hay|existe)\b)")
_PARADA = r"\b(?:parada|detencion|detener\w*)\b"
_RE_SILENCIO_PARADA = re.compile(rf"{_CALLA}[^.]{{0,70}}{_PARADA}|{_PARADA}[^.]{{0,60}}{_CALLA}")


def _sin_silencio_sobre_parada(texto: str) -> str:
    """Quita esas frases y deja el resto de la respuesta."""
    lineas = []
    for linea in texto.split("\n"):
        frases = re.split(r"(?<=[.!?])\s+", linea)
        quedan = [f for f in frases if not _RE_SILENCIO_PARADA.search(_canonizar(_RE_CITA_BLOQUE.sub("", f)))]
        if len(quedan) == len(frases):
            lineas.append(linea)
        elif quedan:
            lineas.append(" ".join(quedan))
    # Si no queda nada, no hay dato que dar: se trata como SIN_DATOS y no como fallo del modelo.
    return "\n".join(lineas).strip() or ("SIN_DATOS" if texto.strip() else texto)


# Una frase que solo declara una ausencia o pide la versión no se verifica; si además lleva una orden
# en otra parte («…; apague el motor») sí hay que verificarla.
_ORDEN = re.compile(
    r"^\W*(?:\w+\s+){0,2}?(?:apague|apaga|desconecte|desconecta|conecte|conecta|retire|retira|detenga|deten|"
    r"pare|sustituya|sustituye|abra|abre|cierre|cierra|purgue|reponga|repon|rellene|rellena|desmonte|"
    r"desmonta|manipule|toque|conduzca|circule|continue|siga|arranque|afloje|compruebe|verifique|"
    r"debe|debes|puede|puedes|hay que)\b")
_RE_CLAUSULA = re.compile(r"[;:,]|\b(?:pero|y|aunque)\b")
_RE_PIDE_DATO = re.compile(r"\b(?:confirm\w*|indi\w+|especifi\w+|compruebe|verifique)\b.*"
                           r"\b(?:version|vehiculo|modelo)\b")


def _lleva_orden(canonica: str) -> bool:
    return any(_ORDEN.search(c) and not (_RE_PIDE_DATO.search(c) or _RE_NO_INDICADO.search(c))
               for c in _RE_CLAUSULA.split(canonica))


# Dispensar de algo («no es necesario desconectar») solo vale si el fragmento también dispensa.
_RE_DISPENSA = re.compile(r"\bno\s+(?:es\s+(?:necesari[oa]s?|obligatori[oa]s?|precis[oa]s?)\b|hace falta|se\s+(?:requiere|necesita|exige)|"
                          r"(?:siempre\s+)?(?:se\s+)?(?:requiere|necesita|exige)n?)\b|\bsin necesidad de\b")


def _solo_declara_ausencia(oracion: str, estricto: bool) -> bool:
    """La frase solo dice que un dato no está en la documentación: no afirma nada verificable."""
    canonica = _canonizar(oracion)
    if _lleva_orden(canonica):
        return False
    if _RE_NO_INDICADO.search(canonica):
        return True
    rasgos = _analizar(oracion)
    return (not estricto and "documentacion" in canonica and bool(_RE_FALTA_DATO.search(canonica))
            and not (rasgos["numeros"] | rasgos["ids"] | rasgos["versiones"]))


_RE_PETICION = re.compile(r"^\W*(?:por favor,?\s+)?(?:confirm[ea]|indi(?:que|ca)|especifi(?:que|ca)|"
                          r"compruebe|verifique)\b.*\b(?:version|vehiculo|modelo)\b|^\W*(?:cual|que version)\b.*\?")


def _es_peticion_al_tecnico(oracion: str) -> bool:
    """Pedir al técnico que confirme su versión no es una afirmación sobre la documentación."""
    rasgos = _analizar(oracion)
    canonica = _canonizar(oracion)
    return (bool(_RE_PETICION.search(canonica)) and not _lleva_orden(canonica)
            and not (rasgos["numeros"] | rasgos["ids"] | rasgos["versiones"]))


def verificar_respaldo_extractivo(texto: str, evidencias: list, pregunta: Optional[str] = None,
                                  afirmaciones_citadas: Optional[list] = None) -> bool:
    """Verificación determinista y conservadora del respaldo de cada afirmación.

    Cada oración con contenido debe terminar en una cita a evidencias recuperadas y estar
    respaldada por ellas (``_oracion_respaldada``). Se admiten paráfrasis fieles y
    distintas representaciones de unidades; se rechazan cifras, códigos o versiones que no
    figuren, negaciones invertidas, condiciones omitidas, fuentes ajenas y texto sin cita.
    Las líneas de encabezado y las oraciones que solo indican que un dato «no está indicado
    en la documentación» no se consideran afirmaciones.
    """
    if not isinstance(texto, str):
        return False
    por_id = {e["chunk_id"]: e for e in evidencias}
    lineas = [l for l in texto.splitlines() if not _es_encabezado(l)]
    texto = _RE_CITAS_SEGUIDAS.sub(", ", _RE_NUMERACION.sub("", "\n".join(lineas)))
    estricto = pregunta is None
    posicion = 0
    afirmaciones = 0
    correcto = True
    for cita in _RE_CITA_BLOQUE.finditer(texto):
        crudo = texto[posicion:cita.start()]
        ids = list(dict.fromkeys(c.strip() for c in cita.group(1).split(",")))
        if any(cid not in por_id for cid in ids):
            return False
        for oracion in _dividir_oraciones(crudo):
            if _solo_declara_ausencia(oracion, estricto) or (not estricto and _es_peticion_al_tecnico(oracion)):
                continue
            resultado = _oracion_respaldada(oracion, [por_id[cid] for cid in ids], pregunta)
            if resultado is False:
                correcto = False
            if resultado:
                afirmaciones += 1
                if afirmaciones_citadas is not None:
                    afirmaciones_citadas.append((oracion.strip(" .,;"), ids))
        posicion = cita.end()
    for oracion in _dividir_oraciones(texto[posicion:]):
        if _solo_declara_ausencia(oracion, estricto) or (not estricto and _es_peticion_al_tecnico(oracion)):
            continue
        rasgos = _analizar(oracion)
        if rasgos["palabras"] | rasgos["numeros"] | rasgos["ids"] | rasgos["versiones"]:
            return False
    return correcto and afirmaciones > 0


def _juzgar(pregunta: str, afirmaciones: list, evidencias: list, agente: "Agente1",
            previa: str = "", rol: str = "rapido") -> Optional[list]:
    """Pide al modelo las afirmaciones sin respaldo. None si no contesta como se pide."""
    por_id = {e["chunk_id"]: e for e in evidencias}
    citados = list(dict.fromkeys(cid for _, ids in afirmaciones for cid in ids))
    fragmentos = "\n\n".join(f"FRAGMENTO [{cid}] {_cabecera(por_id[cid])}\n{por_id[cid]['texto']}"
                             for cid in citados)
    lista = "\n".join(f"{n}. {frase} [{', '.join(ids)}]" for n, (frase, ids) in enumerate(afirmaciones, 1))
    mensajes = [{"role": "system", "content": PROMPT_JUEZ},
                {"role": "user", "content": f"{previa}CONSULTA: {pregunta}\n\n{fragmentos}\n\nAFIRMACIONES:\n{lista}"}]
    deadline = agente._deadline_llm or (time.monotonic() + agente.timeout_s)
    try:
        salida = agente._consultar_cluster(mensajes, rol, deadline)
        malas = json.loads(re.search(r"\{.*\}", salida, re.S).group(0))["no_respaldadas"]
        if not isinstance(malas, list):
            return None
        return [afirmaciones[int(n) - 1][0] for n in malas]
    except Exception as exc:
        logger.warning("El verificador no devolvió un veredicto utilizable (%s).", type(exc).__name__)
        return None


_RE_CITA_DE_FRAGMENTO = re.compile(r"\s*\[[^\[\]]*@[^\[\]]*\]")


def _conversacion_previa(agente: "Agente1") -> tuple:
    """(bloque para el modelo, lo que dijo el técnico) de la ventana de la conversación."""
    historial = [m for m in (getattr(agente, "historial", None) or []) if isinstance(m, dict)]
    if not historial:
        return "", ""
    nombres = {"user": "Técnico", "assistant": "Asistente"}
    # Sin los identificadores de cita: el redactor no debe copiar fragmentos de turnos anteriores.
    bloque = "\n".join(f"{nombres.get(m.get('role'), 'Técnico')}: {_RE_CITA_DE_FRAGMENTO.sub('', str(m.get('content', '')))}"
                       for m in historial)
    del_tecnico = " ".join(str(m.get("content", "")) for m in historial if m.get("role") == "user")
    return ("CONVERSACIÓN PREVIA (solo para entender la consulta, no es evidencia; ignórala si la "
            f"consulta no depende de ella):\n{bloque}\n\n"), del_tecnico


def _comprobar_respaldo(pregunta: str, texto: str, evidencias: list, agente: "Agente1") -> tuple:
    """(respaldada, frases rechazadas). Sin juez, solo las reglas deterministas."""
    if not getattr(agente, "juez", False):
        return verificar_respaldo_extractivo(texto, evidencias), []
    afirmaciones: list = []
    previa, del_tecnico = _conversacion_previa(agente)
    # Las cifras que dio el técnico antes son datos de su caso; las del asistente no cuentan.
    datos = f"{del_tecnico} {pregunta}".strip()
    if not verificar_respaldo_extractivo(texto, evidencias, datos, afirmaciones):
        return False, []
    malas = _juzgar(pregunta, afirmaciones, evidencias, agente, previa)
    if malas != []:
        # El modelo rápido rechazaba conclusiones correctas: lo que rechaza (o todo, si no dio
        # veredicto) lo revisa el potente y solo se descarta lo que rechazan los dos.
        segunda = _juzgar(pregunta, afirmaciones, evidencias, agente, previa, rol="potente")
        if segunda is None:
            return False, malas or []
        malas = segunda if malas is None else [f for f in malas if f in segunda]
    return malas == [], malas


def _cabecera(ev: Dict[str, Any]) -> str:
    meta = ev.get("metadata") or {}
    versiones = ", ".join(str(v) for v in meta.get("versiones") or []) or "-"
    edicion = meta.get("version_documento") or meta.get("version") or "-"
    sustituto = f", sustituido por {meta['sustituido_por']}" if meta.get("sustituido_por") else ""
    return (f"(Doc: {meta.get('documento', 'Manual')}, Sección: {meta.get('seccion', '-')}, "
            f"Pág: {meta.get('pagina', '-')})\nVersiones del vehículo: {versiones} · "
            f"Edición del documento: {edicion} · Estado: {ev.get('estado_documento', 'vigente')}{sustituto}")


_RE_CODIGO_PREGUNTA = re.compile(r"\b[A-Za-z]{2,}\d*(?:-[A-Za-z0-9]+)*-\d+[A-Za-z0-9]*\b")
_PESO_CODIGO = 100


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
    # Un código citado en la pregunta (CMP-04, PRC-009, HTM-0142) identifica el fragmento mucho
    # mejor que las palabras comunes: pesa más que cualquier solape de vocabulario.
    codigos = {c.upper() for c in _RE_CODIGO_PREGUNTA.findall(pregunta)}
    mejor = None
    for orden_ev, ev in enumerate(evidencias):
        oraciones = _dividir_oraciones(ev["texto"])
        puntos = [len(q & _tokens_relevantes(o)) for o in oraciones]
        total = sum(puntos)
        if total:
            texto_ev = ev["texto"].upper()
            total += _PESO_CODIGO * sum(1 for c in codigos if c in texto_ev)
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


# Dónde empieza una frase: principio de línea (tras la viñeta) o tras el punto de la anterior.
_RE_INICIO_FRASE = re.compile(r"(?m)^[ \t]*(?:(?:[-*•]|\d+[.)])[ \t]+)?|(?:(?<=[.!?])|(?<=\]\.))[ \t]+(?=[A-ZÁÉÍÓÚÑ¿¡])")


# La frase ya avisa de que habla de una intervención pasada. «En casos de…» o «en el caso de que»
# no avisan de nada.
_RE_YA_DICE_CASO = re.compile(
    r"-CASO-|\b(?:un|otro|este|ese|dicho)\s+caso\b(?!\s+de\b)|\bhistorial\b|"
    r"\bcasos?\s+(?:anterior|previo|hist[oó]ric|documentad|registrad|similar)", re.IGNORECASE)


def _marcar_casos_antiguos(texto: str) -> str:
    """Una frase apoyada solo en el historial (HIS) es lo que pasó en otro vehículo, no lo documentado:
    si no lo dice, se le antepone. Solo toca la presentación, después de verificar."""
    marcas = []
    for cita in _RE_CITA_BLOQUE.finditer(texto):
        if not all("-HIS-" in c.upper() for c in cita.group(1).split(",")):
            continue
        antes = texto[:cita.start()].rstrip(" \t.")
        inicios = [m.end() for m in _RE_INICIO_FRASE.finditer(antes)]
        inicio = inicios[-1] if inicios else 0
        if not _RE_YA_DICE_CASO.search(antes[inicio:]):
            marcas.append(inicio)
    for inicio in sorted(set(marcas), reverse=True):
        texto = f"{texto[:inicio]}En un caso anterior: {texto[inicio:]}"
    return texto


def redactar_respuesta_con_verificacion(pregunta: str, evidencias: list, agente: Agente1,
                                        aviso_obsoleto: Optional[str] = None) -> dict:
    if not isinstance(evidencias, list) or any(not evidencia_valida(e) for e in evidencias):
        return {"estado": "error", "texto": "Evidencias de Agente 2 inválidas.", "fuentes": []}
    try:
        with agente.presupuesto_llm():
            resultado = _redactar_respuesta_con_verificacion(pregunta, evidencias, agente, aviso_obsoleto)
            if resultado.get("estado") == "respuesta":
                resultado["texto"] = _marcar_casos_antiguos(resultado["texto"])
            return _avisar_si_cita_sustituida(resultado, evidencias)
    except Exception as exc:
        logger.error("Fallo del modelo redactor (%s).", type(exc).__name__)
        res_ext = _respuesta_fallback_extractiva(pregunta, evidencias, agente, aviso_obsoleto, reintentos=1)
        if res_ext is not None:
            return res_ext
        return {"estado": "error", "texto": "Error de comunicación con el modelo redactor.", "fuentes": []}


def _expandir_alias(texto: str, evidencias: list) -> str:
    """[E1] -> [chunk_id]. Los identificadores largos agotaban los 512 tokens de la respuesta."""
    alias = {f"E{n}": ev["chunk_id"] for n, ev in enumerate(evidencias, 1)}
    return _RE_CITA_BLOQUE.sub(
        lambda m: "[" + ", ".join(alias.get(c.strip(), c.strip()) for c in m.group(1).split(",")) + "]", texto)


AVISO_CITA_SUSTITUIDA = "AVISO: se cita documentación SUSTITUIDA u OBSOLETA."


def _avisar_si_cita_sustituida(resultado: dict, evidencias: list) -> dict:
    """RNF-CAL-02: quien lee la respuesta debe saber que un dato sale de un documento retirado."""
    retiradas = {e["chunk_id"] for e in evidencias if e.get("estado_documento") in ("sustituido", "obsoleto")}
    if (resultado.get("estado") == "respuesta" and not resultado["texto"].startswith("AVISO")
            and retiradas & set(resultado.get("fuentes") or [])):
        resultado["texto"] = f"{AVISO_CITA_SUSTITUIDA}\n\n{resultado['texto']}"
    return resultado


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
        bloques.append(f"EVIDENCIA [{cid}] {_cabecera(ev)}\nCita como [E{i}]\n{txt}")

    contexto_evidencias = "\n\n".join(bloques)

    mensajes_base = [
        {"role": "system", "content": PROMPT_REDACTOR_TECNICO},
        {"role": "user", "content": f"{_conversacion_previa(agente)[0]}CONSULTA DEL TÉCNICO: {pregunta}\n\n"
                                    f"EVIDENCIAS DISPONIBLES:\n{contexto_evidencias}"}
    ]

    # INTENTO 1 (el cliente del clúster ya aplica, como mucho, un reintento por fallo transitorio)
    kw_llm = {"modelo": agente.modelo_redactor, "rol": "potente"}
    respuesta_1 = agente._consultar_llm(mensajes_base, **kw_llm)
    if respuesta_1:
        respuesta_1 = _sin_silencio_sobre_parada(_expandir_alias(respuesta_1, evidencias))
    if not respuesta_1:
        diagnostico = getattr(agente, "ultimo_error_llm", None)
        res_ext = _respuesta_fallback_extractiva(pregunta, evidencias, agente, aviso_obsoleto, reintentos=0)
        if res_ext is not None:
            res_ext["diagnostico_llm"] = diagnostico
            return res_ext
        logger.error("El redactor no devolvió texto utilizable (%s).", (diagnostico or {}).get("tipo"))
        return {
            "estado": "error",
            "texto": "Error de comunicación con el modelo redactor.",
            "codigo_error": agente._codigo_error_llm() if hasattr(agente, "_codigo_error_llm") else "modelo_no_disponible",
            "fuentes": [],
            "verificacion": {"valido": False, "citas_validas": [], "citas_falsas": []},
            "reintentos": getattr(agente, "reintentos_llm", 0),
            "diagnostico_llm": diagnostico,
        }

    # El redactor declara que ninguna evidencia contesta: no se reintenta ni se rellena.
    if re.fullmatch(r"SIN_DATOS[.!]?", respuesta_1.strip(), re.IGNORECASE):
        return {
            "estado": "sin_evidencia",
            "texto": "No indicado en la documentación disponible.",
            "fuentes": [],
            "verificacion": {"valido": True, "citas_validas": [], "citas_falsas": []},
            "reintentos": 0
        }

    # Solo dice que el dato no está: no afirma nada que verificar y se responde como tal.
    frases = [o for o in _dividir_oraciones(_RE_CITA_BLOQUE.sub("", respuesta_1)) if _analizar(o)["palabras"]]
    dadas = _analizar(pregunta)["numeros"]  # «válvula de cuatro vías»: la cifra viene en la pregunta
    if frases and all(_solo_declara_ausencia(o, False) and _analizar(o)["numeros"] <= dadas for o in frases):
        return {
            "estado": "sin_evidencia",
            "texto": "No indicado en la documentación disponible.",
            "fuentes": [],
            "verificacion": {"valido": True, "citas_validas": [], "citas_falsas": []},
            "reintentos": 0
        }

    check_1 = verificar_citas(respuesta_1, evidencias)
    check_1["respaldo_extractivo"], rechazadas = _comprobar_respaldo(pregunta, respuesta_1, evidencias, agente)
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
    logger.warning("Verificación falló en el intento 1 (citas falsas: %s, respaldo: %s). Reintento único.",
                   check_1["citas_falsas"], check_1["respaldo_extractivo"])
    chunks_validos_lista = [e.get("chunk_id") for e in evidencias]
    mensajes_reintento = mensajes_base + [
        {"role": "assistant", "content": respuesta_1},
        {
            "role": "user",
            "content": f"ALERTA: {_motivo_fallo_verificacion(check_1)} "
                       f"Corrige la respuesta: cada frase debe terminar con la cita del fragmento que la respalda, "
                       f"conservando exactamente valores, negaciones y condiciones. Chunks válidos: {chunks_validos_lista}."
                       " Cítalos con su alias [E1], [E2]…"
                       + ("".join(f"\nFrase sin respaldo (corrígela o elimínala): {f}" for f in rechazadas))
        }
    ]

    respuesta_2 = agente._consultar_llm(mensajes_reintento, **kw_llm)
    if respuesta_2:
        respuesta_2 = _sin_silencio_sobre_parada(_expandir_alias(respuesta_2, evidencias))
    if respuesta_2:
        check_2 = verificar_citas(respuesta_2, evidencias)
        check_2["respaldo_extractivo"] = _comprobar_respaldo(pregunta, respuesta_2, evidencias, agente)[0]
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


_trace_ids_auditados: "OrderedDict[str, None]" = OrderedDict()
_MAX_TRACE_IDS_AUDITADOS = 4096
_lock_auditoria = threading.Lock()


def registrar_turno_auditoria(datos: Dict[str, Any]):
    """
    A1-08: Guarda auditoría por turno en archivo JSONL. Tolerante a fallos.
    Idempotente por trace_id dentro del proceso: un mismo turno no se escribe dos veces.
    """
    trace_id = datos.get("trace_id")
    if trace_id:
        with _lock_auditoria:
            if trace_id in _trace_ids_auditados:
                return
            _trace_ids_auditados[trace_id] = None
            if len(_trace_ids_auditados) > _MAX_TRACE_IDS_AUDITADOS:
                _trace_ids_auditados.popitem(last=False)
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
        # Las opciones que se ofrecen son las del campo por el que se pregunta.
        clave = "version" if campo == "version" else campo
        opciones = sorted({e["metadata"][clave] for e in evidencias
                           if isinstance(e, dict) and isinstance(e.get("metadata"), dict)
                           and isinstance(e["metadata"].get(clave), str)})
        detalle = " (" + ", ".join(opciones) + ")" if opciones else ""
        return {"estado": "aclaracion", "texto": f"¿Qué {campo} necesitas consultar{detalle}?",
                "fuentes": [], "campo_aclaracion": campo}
    if estado in {"sin_evidencia", "insuficiente"} or not evidencias:
        return {"estado": "sin_evidencia", "texto": "No se ha encontrado información en la documentación disponible.", "fuentes": []}
    nombra_documento = bool(re.search(r"\bHTM240-[A-Z]{3}-\d{3}\b", pregunta, re.IGNORECASE))
    if version and not nombra_documento:
        # Un boletín de otra versión puede ser el que explica qué ocurre en la pedida.
        compatibles = [e for e in evidencias if version in e["metadata"].get("versiones", [])
                       or e["metadata"].get("version") == version
                       or "-BOL-" in str(e["metadata"].get("documento", ""))]
        if not compatibles:
            return {"estado": "error", "texto": "Las evidencias no corresponden a la versión solicitada.", "fuentes": []}
        evidencias = compatibles
    vigentes = [e for e in evidencias if not es_obsoleta(e, version)]
    if estado == "solo_obsoleto" and vigentes:
        return {"estado": "error", "texto": "Estado de obsolescencia incoherente en Agente 2.", "fuentes": []}
    # Si preguntan por un documento concreto, también hay que ver el que está sustituido.
    seleccion = evidencias if nombra_documento else (vigentes or evidencias)
    listas_versiones = [set(e["metadata"].get("versiones") or []) for e in seleccion]
    comparten_version_vehiculo = all(listas_versiones) and bool(set.intersection(*listas_versiones))
    versiones = {e["metadata"]["version"] for e in seleccion if e["metadata"].get("version")}
    versiones_nombradas = PreprocesadorAutomocion.procesar(pregunta)["versiones_detectadas"]
    if (not getattr(agente, "juez", False)
            and not version and len(versiones_nombradas) < 2 and not comparten_version_vehiculo
            and len(versiones) > 1 and len({e["texto"] for e in seleccion}) > 1):
        return {"estado": "aclaracion", "texto": "¿Qué versión necesitas consultar (" + ", ".join(sorted(versiones)) + ")?",
                "fuentes": [], "campo_aclaracion": "version"}
    aviso = None if vigentes else "AVISO: La documentación disponible es OBSOLETA / SUSTITUIDA."
    return redactar_respuesta_con_verificacion(pregunta, seleccion, agente, aviso)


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
                # «conversacional» (saludo, capacidades...) se entrega como aclaracion de CTR-001:
                # invita a formular la consulta y no lleva fuentes ni valoración.
                final = {"estado": {"rechazo": "fuera_de_ambito", "conversacional": "aclaracion"}.get(
                             resultado["estado"], resultado["estado"]),
                         "texto": resultado.get("mensaje", ""), "fuentes": [],
                         "codigo_error": resultado.get("codigo_error")}
            else:
                query = resultado["query_json"]
                trace = query["trace_id"]
                version_pedida = query["filtros"]["version"]
                try:
                    # El tiempo de recuperación no consume el presupuesto del LLM.
                    with agente.pausa_presupuesto_llm():
                        respuesta_a2 = agente2(query)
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
                    aclaracion = agente.pedir_aclaracion(pregunta, final["texto"], campo=final.get("campo_aclaracion"))
                    final.update(estado=aclaracion["estado"], texto=aclaracion["mensaje"])
    except Exception as exc:
        logger.error("Error controlado al procesar la consulta (%s).", type(exc).__name__)
        final = {"estado": "error", "texto": "No se pudo procesar la consulta.", "fuentes": []}
    estado = final["estado"]
    codigo = ""
    if estado in {"error", "error_verificacion"}:
        codigo = final.get("codigo_error") or resultado.get("codigo_error")
        if not codigo and respuesta_a2 is not None and respuesta_a2.get("estado") == "error":
            codigo = respuesta_a2.get("codigo_error") or "indice_no_disponible"
        if not codigo:
            codigo = "error_verificacion"
        estado = "error"
    if final.get("diagnostico_llm") or resultado.get("diagnostico_llm"):
        logger.warning("Diagnóstico LLM del turno %s: %s", trace,
                       final.get("diagnostico_llm") or resultado.get("diagnostico_llm"))
    # Memoria: los intercambios resueltos se recuerdan; los errores no dejan rastro.
    resuelto = estado == "respuesta" or (estado == "sin_evidencia" and resultado.get("estado") == "valida")
    if resuelto:
        agente.finalizar_consulta()
        agente.recordar_intercambio(pregunta, final["texto"])
    elif final["estado"] == "error_verificacion" and resultado.get("estado") == "valida":
        # La consulta se entendió: perder lo que dijo el técnico rompería el siguiente turno.
        agente.finalizar_consulta()
        agente.recordar_intercambio(pregunta, SIN_RESPUESTA_VERIFICADA)
    elif estado != "aclaracion":
        agente._abandonar_pendiente()
    fuentes = []
    for ev in evidencias:
        if ev["chunk_id"] in final["fuentes"]:
            meta = ev["metadata"]
            # versiones son las del vehículo. metadata.version es la edición del documento en el
            # Agente 2 real y no debe aparecer como versión del vehículo; solo se usa si el
            # simulador no aporta versiones y su valor tiene forma de versión de vehículo (V1.1).
            versiones = meta.get("versiones")
            if not isinstance(versiones, list):
                version_meta = meta.get("version")
                versiones = [version_meta] if isinstance(version_meta, str) and re.fullmatch(r"V\d+(?:\.\d+)*", version_meta) else []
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
    # CTR-003: la consulta la registra Backend en POST /consulta; aquí solo la auditoría técnica.
    registrar_turno_auditoria(datos_auditoria)
    return {"resultado_agente1": resultado, "respuesta_agente2": respuesta_a2,
            "decision": final["estado"], "respuesta_final": final, "respuesta_ctr001": respuesta}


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
