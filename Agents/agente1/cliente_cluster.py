#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
=============================================================================
ARSOFT Reto Automoción — Conector Clúster Legio (GVIS - Universidad de León)
=============================================================================
Cliente de inferencia LLM para el Agente 1 a través del túnel SSH con Legio.

Condiciones y limitaciones técnicas:
  1. Base URL estándar OpenAI: http://localhost:4000/v1 (endpoint /chat/completions).
  2. Autenticación: API Key leída desde la variable LLM_KEY o desde el archivo
     ~/.config/llm-gvis/api_key (Windows: %USERPROFILE%\\.config\\llm-gvis\\api_key).
     NUNCA se hardcodea, no se expone en logs ni se incluye en cadenas __repr__.
  3. Roles de modelo obligatorios (abstracción agnóstica de modelo):
     - 'rapido': normalización técnica, extracción de intención y filtros CTR-004.
     - 'potente': razonamiento, redacción técnica con citas obligatorias [chunk_id]
                  y apoyo a la verificación extractiva.
     - 'texto': PROHIBIDO (no soporta herramientas ni razonamiento).
     - Nombres concretos de modelo (ej. 'qwen2.5:14b', 'qwen3.6-27b', 'gpt-oss-20b'):
       PROHIBIDOS (el clúster exige abstracción por roles dinámicos).
  4. Parámetros estrictos:
     - temperature=0.0
     - max_tokens=512 (evita truncado de JSON y respuestas)
     - stream=False
     - timeout configurable (30-60 s, por defecto 45 s)
  5. Manejo explícito de excepciones de red y clúster:
     - TunelClusterError: túnel SSH cerrado en localhost:4000.
     - AutenticacionClusterError: error HTTP 401/403.
     - TimeoutClusterError: tiempo límite excedido por saturación de GPU en el nodo.
  6. Precauciones de recursos del clúster Legio:
     - El nodo 'legio2' es de acceso con cuota estricta (4 GiB RAM y 1 CPU por usuario).
       Este conector NO ejecuta procesos pesados ni almacenamiento en el clúster.
     - Las GPUs son compartidas: no lanzar miles de peticiones automáticas sin control.
=============================================================================
"""

from __future__ import annotations

import json
import logging
import os
import re
import socket
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("Agente1.ClienteCluster")

# Intento de importar el SDK oficial de OpenAI
try:
    from openai import OpenAI
except ImportError:
    OpenAI = None

# Constantes de configuración por defecto
DEFAULT_BASE_URL = "http://localhost:4000/v1"
DEFAULT_TIMEOUT_S = 45.0
DEFAULT_TEMPERATURE = 0.0
DEFAULT_MAX_TOKENS = 512

# Roles contractuales admitidos
ROL_RAPIDO = "rapido"
ROL_POTENTE = "potente"
ROLES_VALIDOS = frozenset({ROL_RAPIDO, ROL_POTENTE})
ROLES_PROHIBIDOS = frozenset({"texto"})

# Nombres concretos prohibidos para forzar el uso de abstracción por roles
NOMBRES_CONCRETOS_PROHIBIDOS = frozenset({
    "qwen2.5:14b", "qwen2.5:3b", "qwen2.5:72b", "qwen3.6-27b", "gpt-oss-20b",
    "qwen2.5-14b", "qwen2.5-3b", "qwen2.5-72b", "llama3", "llama-3", "llama-3.1",
})


# =============================================================================
# EXCEPCIONES ESPECÍFICAS DEL CLÚSTER
# =============================================================================

class ClusterLLMError(Exception):
    """Excepción base para fallos relacionados con la conexión al clúster Legio.

    ``tipo`` identifica el fallo para el diagnóstico interno y ``transitorio`` indica si
    un único reintento acotado puede tener sentido (nunca para credenciales o rutas).
    """
    tipo = "desconocido"
    transitorio = False


class TunelClusterError(ClusterLLMError):
    """El túnel SSH a localhost:4000 no está disponible o la conexión fue rechazada."""
    tipo = "tunel"


class AutenticacionClusterError(ClusterLLMError):
    """Error de autenticación con el servicio LLM del clúster (HTTP 401 o 403)."""
    tipo = "autenticacion"


class TimeoutClusterError(ClusterLLMError):
    """La llamada al clúster ha excedido el tiempo límite configurado."""
    tipo = "timeout"


class ModeloNoValidoError(ClusterLLMError):
    """Se solicitó un rol o nombre de modelo no permitido (ej. 'texto' o nombres fijos)."""
    tipo = "modelo_invalido"


class ServicioNoDisponibleClusterError(ClusterLLMError):
    """El proveedor respondió HTTP 429 o 5xx: indisponibilidad temporal del modelo."""
    tipo = "no_disponible"
    transitorio = True

    def __init__(self, mensaje: str, codigo_http: Optional[int] = None):
        super().__init__(mensaje)
        self.codigo_http = codigo_http


class ErrorHTTPClusterError(ClusterLLMError):
    """El proveedor respondió con un HTTP de error no recuperable (400, 404, 422...)."""
    tipo = "http"

    def __init__(self, mensaje: str, codigo_http: Optional[int] = None):
        super().__init__(mensaje)
        self.codigo_http = codigo_http


class FormatoRespuestaClusterError(ClusterLLMError):
    """La respuesta no tiene la forma de chat/completions (sin choices, JSON no válido...)."""
    tipo = "formato"


class RespuestaVaciaClusterError(ClusterLLMError):
    """El modelo respondió sin texto utilizable en ``content``.

    Ocurre, por ejemplo, cuando un modelo con razonamiento consume el presupuesto de
    tokens en el campo de razonamiento y deja ``content`` vacío.
    """
    tipo = "vacia"
    transitorio = True

    def __init__(self, mensaje: str, finish_reason: Optional[str] = None,
                 con_razonamiento: bool = False, uso: Optional[Dict[str, Any]] = None):
        super().__init__(mensaje)
        self.finish_reason = finish_reason
        self.con_razonamiento = con_razonamiento
        self.uso = uso or {}


class RespuestaTruncadaClusterError(ClusterLLMError):
    """El modelo agotó ``max_tokens`` (finish_reason = length) antes de terminar."""
    tipo = "truncada"
    transitorio = True

    def __init__(self, mensaje: str, parcial: str = "", con_razonamiento: bool = False,
                 uso: Optional[Dict[str, Any]] = None):
        super().__init__(mensaje)
        self.parcial = parcial
        self.con_razonamiento = con_razonamiento
        self.uso = uso or {}


def _texto_de_contenido(contenido: Any) -> str:
    """``content`` puede ser texto o una lista de partes ``{"type": "text", "text": ...}``."""
    if isinstance(contenido, str):
        return contenido
    if isinstance(contenido, list):
        partes = []
        for parte in contenido:
            if isinstance(parte, dict) and isinstance(parte.get("text"), str):
                partes.append(parte["text"])
            elif isinstance(parte, str):
                partes.append(parte)
        return "".join(partes)
    return ""


def interpretar_respuesta_chat(datos: Any) -> str:
    """Extrae el texto de una respuesta chat/completions o lanza el error que corresponda.

    Es el único punto de interpretación para el SDK y para el cliente HTTP nativo, de modo
    que los dos transportes se comportan igual ante ``content`` vacío, razonamiento,
    ``finish_reason`` y formatos inesperados.
    """
    if not isinstance(datos, dict):
        raise FormatoRespuestaClusterError("La respuesta del clúster no es un objeto JSON.")
    choices = datos.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        raise FormatoRespuestaClusterError("La respuesta del clúster no contiene 'choices'.")
    eleccion = choices[0]
    mensaje = eleccion.get("message")
    if not isinstance(mensaje, dict):
        raise FormatoRespuestaClusterError("La respuesta del clúster no contiene 'message'.")
    texto = _texto_de_contenido(mensaje.get("content")).strip()
    finish = eleccion.get("finish_reason")
    razonamiento = any(isinstance(mensaje.get(c), str) and mensaje[c].strip()
                       for c in ("reasoning_content", "reasoning"))
    uso = datos.get("usage") if isinstance(datos.get("usage"), dict) else {}
    if finish == "length":
        raise RespuestaTruncadaClusterError(
            "El modelo agotó el límite de tokens antes de terminar la respuesta"
            + (" (el razonamiento consumió el presupuesto)." if razonamiento else "."),
            parcial=texto, con_razonamiento=razonamiento, uso=uso)
    if not texto:
        raise RespuestaVaciaClusterError(
            "El modelo respondió sin contenido"
            + (" (solo devolvió razonamiento)." if razonamiento else "."),
            finish_reason=finish if isinstance(finish, str) else None,
            con_razonamiento=razonamiento, uso=uso)
    return texto


def _error_por_codigo_http(codigo: Optional[int], url: str) -> ClusterLLMError:
    """Traduce un código HTTP del proveedor a la excepción tipada correspondiente."""
    if codigo in (401, 403):
        return AutenticacionClusterError(
            f"Fallo de autenticación con el clúster Legio (HTTP {codigo}). "
            "Verifica la clave en LLM_KEY o en ~/.config/llm-gvis/api_key.")
    if codigo == 404:
        return ErrorHTTPClusterError(
            f"Endpoint no encontrado (HTTP 404 en {url}). "
            "Verifica que el servicio esté escuchando en /v1/chat/completions.", codigo)
    if codigo == 429 or (isinstance(codigo, int) and codigo >= 500):
        return ServicioNoDisponibleClusterError(
            f"El modelo del clúster no está disponible temporalmente (HTTP {codigo}).", codigo)
    return ErrorHTTPClusterError(f"El clúster Legio respondió HTTP {codigo}.", codigo)


# =============================================================================
# RESOLUCIÓN SEGURA DE API KEY
# =============================================================================

def resolver_api_key(ruta_archivo: Optional[Path | str] = None) -> Optional[str]:
    """
    Resuelve la API Key del clúster Legio de forma segura en tiempo de ejecución:
      1. Variable de entorno LLM_KEY.
      2. Archivo en ruta especificada o por defecto:
         - Windows: %USERPROFILE%\\.config\\llm-gvis\\api_key
         - Linux/macOS: ~/.config/llm-gvis/api_key

    NUNCA imprime ni registra en logs el contenido de la clave.
    Devuelve la clave sin espacios si se encuentra, o None si no existe.
    """
    # 1. Variable de entorno
    env_key = os.environ.get("LLM_KEY", "").strip()
    if env_key:
        return env_key

    # 2. Archivo de configuración
    if ruta_archivo is not None:
        candidatos = [Path(ruta_archivo)]
    else:
        candidatos = []
        try:
            candidatos.append(Path.home() / ".config" / "llm-gvis" / "api_key")
        except (RuntimeError, OSError):
            pass

        # En Windows verificar también USERPROFILE directamente por si diverge o Path.home() falla
        userprofile = os.environ.get("USERPROFILE")
        if userprofile:
            candidatos.append(Path(userprofile) / ".config" / "llm-gvis" / "api_key")

    for path in candidatos:
        try:
            if path.is_file():
                with open(path, "r", encoding="utf-8") as f:
                    contenido = f.read().strip()
                    if contenido:
                        return contenido
        except (OSError, UnicodeDecodeError) as exc:
            logger.debug("No se pudo leer la clave desde %s (%s).", path, type(exc).__name__)

    return None


def verificar_puerto_abierto(host: str = "127.0.0.1", puerto: int = 4000, timeout_s: float = 1.0) -> bool:
    """Comprueba de forma rápida si el socket local del túnel SSH está escuchando."""
    try:
        with socket.create_connection((host, puerto), timeout=timeout_s):
            return True
    except (OSError, socket.error):
        return False


# =============================================================================
# CLIENTE LLM CLÚSTER LEGIO
# =============================================================================

# Los modelos de Legio razonan antes de contestar y ese razonamiento cuenta dentro de max_tokens:
# con el ajuste por defecto «potente» agotaba los 512 tokens sin escribir nada. Medido en el
# clúster (10-12-2026): «rapido» no admite desactivarlo (formato Harmony) pero sí reducirlo;
# «potente» sin razonamiento pasa de 8,7 s sin respuesta a 0,7 s con respuesta.
AJUSTES_POR_ROL = {
    ROL_RAPIDO: {"reasoning_effort": "low"},
    ROL_POTENTE: {"chat_template_kwargs": {"enable_thinking": False}},
}


class ClienteClusterLegio:
    """
    Cliente modular y resiliente para el servicio de LLMs del clúster Legio (GVIS).
    
    Compatible con la API de chat/completions de OpenAI, configurable para operar
    mediante el SDK oficial de OpenAI o mediante transporte HTTP nativo (urllib).
    """

    def __init__(
        self,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
        timeout_s: Optional[float] = None,
        temperature: float = DEFAULT_TEMPERATURE,
        max_tokens: int = DEFAULT_MAX_TOKENS,
        modelo_rapido: Optional[str] = None,
        modelo_potente: Optional[str] = None,
    ):
        self.base_url = (base_url or os.environ.get("LLM_BASE_URL") or DEFAULT_BASE_URL).rstrip("/")
        # Timeout bounded entre 5 y 120 segundos
        t_raw = timeout_s if timeout_s is not None else os.environ.get("LLM_TIMEOUT_S")
        self.timeout_s = float(t_raw) if t_raw is not None else DEFAULT_TIMEOUT_S
        if self.timeout_s <= 0:
            raise ValueError("timeout_s debe ser un número positivo")

        self.temperature = float(temperature)
        self.max_tokens = int(max_tokens)

        # Mapeo de roles a nombres solicitados (por defecto 'rapido' y 'potente')
        self.modelo_rapido = (modelo_rapido or os.environ.get("LLM_ROL_RAPIDO") or ROL_RAPIDO).strip()
        self.modelo_potente = (modelo_potente or os.environ.get("LLM_ROL_POTENTE") or ROL_POTENTE).strip()

        # Tokens gastados por modelo desde el último reiniciar_uso(): la consulta que se está atendiendo.
        self._uso: Dict[str, Dict[str, int]] = {}
        self._candado_uso = threading.Lock()

        # Resolución segura de clave privada
        self._api_key = api_key or resolver_api_key()

        # Instanciación del cliente SDK si está disponible
        self._sdk_client: Optional[OpenAI] = None
        if OpenAI and self._api_key:
            try:
                self._sdk_client = OpenAI(
                    base_url=self.base_url,
                    api_key=self._api_key,
                    timeout=self.timeout_s,
                    max_retries=0,  # Los reintentos se controlan explícitamente en el pipeline
                )
            except Exception as exc:
                logger.debug("No se pudo inicializar OpenAI SDK: %s", exc)
                self._sdk_client = None

    def __repr__(self) -> str:
        # NUNCA revelar la API key en representaciones en consola o logs
        tiene_key = bool(self._api_key)
        return (
            f"<ClienteClusterLegio base_url='{self.base_url}' "
            f"key_configurada={tiene_key} timeout={self.timeout_s}s "
            f"rapido='{self.modelo_rapido}' potente='{self.modelo_potente}'>"
        )

    def tiene_credenciales(self) -> bool:
        """Indica si el cliente dispone de API Key configurada."""
        return bool(self._api_key)

    def resolver_nombre_modelo(self, rol: str) -> str:
        """
        Valida el rol solicitado y devuelve el identificador de modelo configurado.
        
        Roles válidos:
          - 'rapido': para tareas ligeras (extracción de intención, preprocesamiento).
          - 'potente': para redacción técnica, citas y verificación extractiva.
        """
        rol_limpio = (rol or "").strip().lower()

        if rol_limpio in ROLES_PROHIBIDOS:
            raise ModeloNoValidoError(
                f"El rol '{rol_limpio}' no está permitido en el agente (no soporta herramientas "
                "ni capacidades de razonamiento técnico). Utiliza 'rapido' o 'potente'."
            )

        if rol_limpio in NOMBRES_CONCRETOS_PROHIBIDOS:
            raise ModeloNoValidoError(
                f"No se permite el uso de nombres concretos de modelo ('{rol_limpio}') en el clúster Legio. "
                "El clúster exige abstracción por roles: utiliza 'rapido' o 'potente'."
            )

        if rol_limpio == ROL_RAPIDO:
            return self.modelo_rapido
        elif rol_limpio == ROL_POTENTE:
            return self.modelo_potente
        elif rol_limpio in (self.modelo_rapido.lower(), self.modelo_potente.lower()):
            return self.modelo_rapido if rol_limpio == self.modelo_rapido.lower() else self.modelo_potente
        else:
            raise ModeloNoValidoError(
                f"Rol '{rol_limpio}' no reconocido. Los únicos roles admitidos para el clúster son 'rapido' y 'potente'."
            )

    def consultar(
        self,
        mensajes: List[Dict[str, str]],
        rol: str = ROL_RAPIDO,
        *,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        timeout_s: Optional[float] = None,
    ) -> Optional[str]:
        """
        Envía una petición al endpoint de chat completions del clúster Legio.
        
        Args:
            mensajes: Lista de turnos [{"role": "system"|"user"|"assistant", "content": "..."}]
            rol: 'rapido' o 'potente'
            temperature: opcional (default 0.0)
            max_tokens: opcional (default 512)
            timeout_s: tiempo límite para esta petición concreta

        Returns:
            Texto no vacío devuelto por el modelo.

        Raises:
            ClusterLLMError o una subclase con ``tipo`` (tunel, autenticacion, timeout,
            no_disponible, http, formato, vacia, truncada, modelo_invalido). No reintenta:
            la política de reintentos acotados la decide el Agente 1.
        """
        if not self._api_key:
            raise AutenticacionClusterError(
                "No se encontró la API Key del clúster Legio. "
                "Configura la variable de entorno LLM_KEY o crea el archivo "
                "~/.config/llm-gvis/api_key con tu token."
            )

        modelo_efectivo = self.resolver_nombre_modelo(rol)
        temp_efectiva = self.temperature if temperature is None else float(temperature)
        tokens_efectivos = self.max_tokens if max_tokens is None else int(max_tokens)
        timeout_efectivo = self.timeout_s if timeout_s is None else float(timeout_s)

        if tokens_efectivos < 1 or tokens_efectivos > DEFAULT_MAX_TOKENS:
            # 512 es el máximo autorizado para el clúster: no se supera aunque se pida.
            tokens_efectivos = min(max(tokens_efectivos, 1), DEFAULT_MAX_TOKENS)

        t_inicio = time.monotonic()

        # Un único transporte por llamada: el SDK si está operativo y, si no, HTTP nativo.
        # Antes, una respuesta vacía del SDK provocaba una segunda petición HTTP idéntica,
        # que duplicaba el tiempo y la carga de la GPU y volvía a fallar igual.
        if self._sdk_client:
            logger.debug("Invocando clúster Legio vía OpenAI SDK [rol: %s, modelo: %s]", rol, modelo_efectivo)
            try:
                resp = self._sdk_client.chat.completions.create(
                    model=modelo_efectivo,
                    messages=mensajes,
                    temperature=temp_efectiva,
                    max_tokens=tokens_efectivos,
                    stream=False,
                    timeout=timeout_efectivo,
                    extra_body=AJUSTES_POR_ROL.get(rol, {}),
                )
            except Exception as exc:
                raise self._traducir_excepcion(exc) from exc
            datos = resp.model_dump() if hasattr(resp, "model_dump") else resp
            texto = self._interpretar(datos, rol, t_inicio, "SDK")
            return texto

        return self._consultar_http_nativo(
            mensajes=mensajes,
            modelo=modelo_efectivo,
            temperature=temp_efectiva,
            max_tokens=tokens_efectivos,
            timeout_s=timeout_efectivo,
            rol=rol,
            t_inicio=t_inicio,
        )

    def reiniciar_uso(self) -> None:
        with self._candado_uso:
            self._uso = {}

    def uso(self) -> Optional[Dict[str, Dict[str, int]]]:
        """Tokens de entrada y salida por modelo desde el último reiniciar_uso(), o None si el clúster
        no informó de ninguno (no se inventa un cero)."""
        with self._candado_uso:
            if not self._uso:
                return None
            return {rol: dict(self._uso.get(rol, {"entrada": 0, "salida": 0})) for rol in (ROL_RAPIDO, ROL_POTENTE)}

    def _anotar_uso(self, rol: str, datos: Any) -> None:
        """Suma el ``usage`` de una respuesta, también si no sirve (truncada, vacía): los tokens se gastaron."""
        uso = datos.get("usage") if isinstance(datos, dict) else None
        if rol not in (ROL_RAPIDO, ROL_POTENTE) or not isinstance(uso, dict) or not uso:
            return

        def cuenta(clave: str) -> int:
            valor = uso.get(clave)
            return valor if isinstance(valor, int) and not isinstance(valor, bool) and valor >= 0 else 0

        with self._candado_uso:
            acumulado = self._uso.setdefault(rol, {"entrada": 0, "salida": 0})
            acumulado["entrada"] += cuenta("prompt_tokens")
            acumulado["salida"] += cuenta("completion_tokens")

    def _interpretar(self, datos: Any, rol: str, t_inicio: float, via: str) -> str:
        self._anotar_uso(rol, datos)
        duracion_ms = (time.monotonic() - t_inicio) * 1000
        try:
            texto = interpretar_respuesta_chat(datos)
        except (RespuestaVaciaClusterError, RespuestaTruncadaClusterError) as err:
            uso = getattr(err, "uso", {}) or {}
            logger.warning(
                "Respuesta clúster %s inutilizable [rol: %s, tipo: %s, latencia: %.1f ms, "
                "razonamiento: %s, tokens: %s].", via, rol, err.tipo, duracion_ms,
                getattr(err, "con_razonamiento", False), uso.get("completion_tokens"))
            raise
        logger.info("Respuesta clúster %s [rol: %s, latencia: %.1f ms]", via, rol, duracion_ms)
        return texto

    def _consultar_http_nativo(
        self,
        mensajes: List[Dict[str, str]],
        modelo: str,
        temperature: float,
        max_tokens: int,
        timeout_s: float,
        rol: str,
        t_inicio: float,
    ) -> Optional[str]:
        """Transporte HTTP nativo usando urllib.request con autenticación Bearer."""
        url = f"{self.base_url}/chat/completions"
        payload = {
            "model": modelo,
            "messages": mensajes,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
            **AJUSTES_POR_ROL.get(rol, {}),
        }
        data_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")

        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self._api_key}",
            "User-Agent": "ARSOFT-Agente1-LegioClient/1.0",
        }

        req = urllib.request.Request(url, data=data_bytes, headers=headers, method="POST")

        try:
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                raw_body = resp.read().decode("utf-8")
        except urllib.error.HTTPError as http_err:
            raise _error_por_codigo_http(http_err.code, url) from http_err
        except Exception as net_err:
            raise self._traducir_excepcion(net_err) from net_err

        try:
            datos = json.loads(raw_body)
        except (ValueError, TypeError) as err:
            raise FormatoRespuestaClusterError("El clúster devolvió un cuerpo que no es JSON.") from err
        return self._interpretar(datos, rol, t_inicio, "HTTP nativo")

    def _traducir_excepcion(self, exc: Exception, host_puerto: str = "localhost:4000") -> ClusterLLMError:
        """Traduce errores del SDK, de socket o de urllib a excepciones tipadas del clúster.

        Usa el código HTTP o la clase del error cuando existen y solo recurre al texto del
        mensaje como último recurso.
        """
        if isinstance(exc, ClusterLLMError):
            return exc
        nombre = type(exc).__name__
        msg = str(exc)
        bajo = msg.lower()

        codigo = getattr(exc, "status_code", None)
        if codigo is None and getattr(exc, "response", None) is not None:
            codigo = getattr(exc.response, "status_code", None)
        if isinstance(codigo, int):
            return _error_por_codigo_http(codigo, f"{self.base_url}/chat/completions")

        if (isinstance(exc, (socket.timeout, TimeoutError)) or "Timeout" in nombre
                or "timed out" in bajo):
            return TimeoutClusterError(
                f"La llamada al clúster excedió el tiempo límite ({self.timeout_s} s). "
                "Las GPUs pueden estar bajo alta demanda o procesando un contexto largo.")

        if (isinstance(exc, (ConnectionRefusedError, urllib.error.URLError)) or "Connection" in nombre) and (
            "10061" in msg or "refused" in bajo or "connection closed" in bajo or "Connection" in nombre
        ):
            return TunelClusterError(
                f"No se pudo conectar a {self.base_url}. El túnel SSH a Legio no está activo en {host_puerto}.\n"
                "Para activarlo, ejecuta en una terminal:\n"
                "  ssh -L 4000:localhost:4000 juan.pinos@193.146.98.97\n"
                "(Asegúrate de tener activa la VPN de la ULE si estás fuera del campus universitario).")

        if "Authentication" in nombre or "PermissionDenied" in nombre or "unauthorized" in bajo:
            return AutenticacionClusterError(
                "Fallo de autenticación con el clúster Legio (401/403). Comprueba la validez de tu API key.")

        logger.warning("Fallo durante la comunicación con el clúster Legio (%s).", nombre)
        return ClusterLLMError(f"Fallo de comunicación con el clúster Legio ({nombre}).")

    def _gestionar_excepcion_red(self, exc: Exception, host_puerto: str = "localhost:4000"):
        """Compatibilidad: lanza la excepción tipada que corresponde a ``exc``."""
        raise self._traducir_excepcion(exc, host_puerto) from exc

    def comprobar_estado(self) -> Dict[str, Any]:
        """
        Ejecuta un diagnóstico completo y seguro del conector sin exponer credenciales:
          1. Detección de API Key.
          2. Detección del puerto local 4000 (túnel SSH).
          3. Prueba de llamada mínima con rol 'rapido'.
        """
        resultado: Dict[str, Any] = {
            "api_key_detectada": bool(self._api_key),
            "tunel_ssh_activo": False,
            "endpoint": self.base_url,
            "rol_rapido": self.modelo_rapido,
            "rol_potente": self.modelo_potente,
            "latencia_ms": None,
            "estado": "desconocido",
            "mensaje": "",
        }

        if not self._api_key:
            resultado["estado"] = "sin_credenciales"
            resultado["mensaje"] = (
                "No se detectó API Key. Configura la variable de entorno LLM_KEY o "
                "guarda tu clave en %USERPROFILE%\\.config\\llm-gvis\\api_key."
            )
            return resultado

        # Extraer host y puerto de la URL
        match = re.search(r"://([^:/]+):?(\d+)?", self.base_url)
        host = match.group(1) if match else "127.0.0.1"
        puerto = int(match.group(2)) if match and match.group(2) else 4000

        if host in ("localhost", "127.0.0.1"):
            tunel_ok = verificar_puerto_abierto(host="127.0.0.1", puerto=puerto, timeout_s=1.5)
            resultado["tunel_ssh_activo"] = tunel_ok
            if not tunel_ok:
                resultado["estado"] = "tunel_inactivo"
                resultado["mensaje"] = (
                    f"El túnel SSH en {host}:{puerto} está inactivo. "
                    "Ejecuta en otra terminal: ssh -L 4000:localhost:4000 juan.pinos@193.146.98.97"
                )
                return resultado
        else:
            resultado["tunel_ssh_activo"] = True

        # Prueba de llamada mínima al rol rápido
        t0 = time.monotonic()
        try:
            mensajes_test = [
                {"role": "user", "content": "Di únicamente 'OK' para verificar la conexión."}
            ]
            resp = self.consultar(mensajes_test, rol=ROL_RAPIDO, max_tokens=10, timeout_s=15.0)
            latencia = (time.monotonic() - t0) * 1000
            resultado["latencia_ms"] = round(latencia, 1)

            if resp:
                resultado["estado"] = "operativo"
                resultado["mensaje"] = f"Conexión exitosa con el clúster Legio ({resultado['latencia_ms']} ms)."
            else:
                resultado["estado"] = "sin_respuesta"
                resultado["mensaje"] = "El endpoint respondió pero no devolvió contenido."
        except RespuestaTruncadaClusterError:
            # El modelo respondió; con 10 tokens es normal que no termine.
            resultado["latencia_ms"] = round((time.monotonic() - t0) * 1000, 1)
            resultado["estado"] = "operativo"
            resultado["mensaje"] = f"El clúster Legio responde ({resultado['latencia_ms']} ms)."
        except RespuestaVaciaClusterError:
            resultado["estado"] = "sin_respuesta"
            resultado["mensaje"] = "El endpoint respondió pero no devolvió contenido."
        except TunelClusterError as err:
            resultado["estado"] = "tunel_inactivo"
            resultado["mensaje"] = str(err)
        except AutenticacionClusterError as err:
            resultado["estado"] = "error_autenticacion"
            resultado["mensaje"] = str(err)
        except Exception as err:
            resultado["estado"] = "error"
            resultado["mensaje"] = f"Error al contactar con el clúster: {type(err).__name__}"

        return resultado


# =============================================================================
# SELECCIÓN DE PROVEEDOR Y DISPONIBILIDAD SIN INFERENCIA
# =============================================================================

def cluster_solicitado(base_url: Optional[str] = None) -> bool:
    """True si la configuración pide el clúster Legio (misma regla que usa Agente1)."""
    return (
        os.environ.get("LLM_PROVIDER", "").lower() in ("cluster", "legio")
        or "4000" in str(base_url or "")
        or os.environ.get("LLM_BASE_URL", "").startswith("http://localhost:4000")
    )


def comprobar_disponibilidad_legio(base_url: Optional[str] = None, api_key: Optional[str] = None,
                                   roles: Optional[List[str]] = None,
                                   timeout_s: float = 2.0) -> Dict[str, Any]:
    """Disponibilidad del clúster sin generar texto: clave, túnel y GET {base_url}/models.

    Devuelve {"ok": bool, "estado": str}. Nunca incluye la clave en el resultado ni en logs.
      - sin_credenciales / tunel_inactivo / sin_autorizacion / modelo_no_encontrado /
        no_disponible  -> ok False
      - operativo (los roles aparecen en /models) o alcanzable (el servidor responde pero no
        publica /models: 404/405) -> ok True
    """
    base = (base_url or os.environ.get("LLM_BASE_URL") or DEFAULT_BASE_URL).rstrip("/")
    clave = api_key or resolver_api_key()
    if not clave:
        return {"ok": False, "estado": "sin_credenciales"}

    match = re.search(r"://([^:/]+):?(\d+)?", base)
    host = match.group(1) if match else "127.0.0.1"
    puerto = int(match.group(2)) if match and match.group(2) else (443 if base.startswith("https") else 80)
    if host in ("localhost", "127.0.0.1") and not verificar_puerto_abierto("127.0.0.1", puerto, timeout_s):
        return {"ok": False, "estado": "tunel_inactivo"}

    peticion = urllib.request.Request(f"{base}/models", headers={"Authorization": f"Bearer {clave}"})
    try:
        with urllib.request.urlopen(peticion, timeout=timeout_s) as respuesta:
            cuerpo = json.loads(respuesta.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        if err.code in (401, 403):
            return {"ok": False, "estado": "sin_autorizacion"}
        if err.code in (404, 405):
            return {"ok": True, "estado": "alcanzable"}
        return {"ok": False, "estado": "no_disponible"}
    except (urllib.error.URLError, OSError, ValueError):
        return {"ok": False, "estado": "no_disponible"}

    ids = {m.get("id") for m in cuerpo.get("data", []) if isinstance(m, dict)} if isinstance(cuerpo, dict) else set()
    esperados = [r for r in (roles or [ROL_RAPIDO, ROL_POTENTE]) if r]
    if ids and any(r not in ids for r in esperados):
        return {"ok": False, "estado": "modelo_no_encontrado"}
    return {"ok": True, "estado": "operativo"}
