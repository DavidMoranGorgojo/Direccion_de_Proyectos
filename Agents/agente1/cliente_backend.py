#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
=============================================================================
ARSOFT — Reto IA Automoción | Sistema ThermoDrive HTM-240
Módulo Cliente de Backend para Agentes (CTR-003 y CTR-006 / CTR-007)
Paquete de Trabajo: A1-08 (Registro, feedback, exportación e historial)
=============================================================================
Responsable: Marco Barranco (Agente 1)

Reparto de responsabilidades con Backend:
  1. Registro de Consultas (CTR-003):
     - Lo escribe **Backend** en cada turno de POST /consulta (aplicacion.registro_consulta).
       Agentes no envía registros: su trazabilidad técnica queda en la auditoría JSONL local
       (core.registrar_turno_auditoria, ARSOFT_AUDIT_PATH).
     - Este cliente solo los consulta: GET /consultas/mias y GET /consultas (admin).
  2. Historial (CTR-006 / CTR-007):
     - Backend guarda los mensajes en POST /consulta; Agentes solo los lee con
       GET /chats/{id} y el token de servicio para restaurar la memoria.
  Solo se usan rutas que el Backend expone (ver Test/test_Agents/test_bloque3_integracion.py).
=============================================================================
"""

import os
import sys
import json
import time
import logging
from urllib.parse import urlparse
from typing import Dict, Any, List, Optional, Tuple

try:
    import requests
    HAS_REQUESTS = True
except ImportError:
    import urllib.request
    import urllib.error
    HAS_REQUESTS = False

logger = logging.getLogger("ClienteBackendAgentes")
if not logger.handlers:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)


class ClienteBackendAgentes:
    """Cliente HTTP de comunicación entre Agente 1 y Backend.

    Lectura de CTR-003 (GET /consultas*), CTR-005 (login) y CTR-007 (GET /chats/{id}).
    """

    RUTA_CHATS = "/chats"

    _fallos_por_host: Dict[str, float] = {}
    _cooldown_fallo_s: float = 3.0

    def _esta_disponible(self) -> bool:
        parsed = urlparse(self.base_url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        clave = f"{host}:{port}"
        ahora = time.monotonic()
        fallos = getattr(self, '_fallos_por_host', {})
        ultimo_fallo = fallos.get(clave, 0.0) if isinstance(fallos, dict) else 0.0
        cooldown = self._cooldown_fallo_s if isinstance(getattr(self, '_cooldown_fallo_s', None), (int, float)) else 3.0
        if isinstance(ultimo_fallo, (int, float)) and ahora - ultimo_fallo < cooldown:
            return False
        if host in ("localhost", "127.0.0.1"):
            import socket
            try:
                with socket.create_connection((host, port), timeout=0.05):
                    return True
            except Exception:
                if isinstance(fallos, dict):
                    fallos[clave] = time.monotonic()
                return False
        return True

    def __init__(
        self,
        base_url: Optional[str] = None,
        timeout: float = 2.0,
        token_auth: Optional[str] = None
    ):
        """Inicializa el cliente de Backend."""
        self.base_url = (base_url or os.environ.get("BACKEND_URL", "http://localhost:8000")).rstrip("/")
        self.timeout = float(timeout)
        self.token_auth = token_auth or os.environ.get("ARSOFT_SERVICE_TOKEN") or os.environ.get("BACKEND_TOKEN")

    def login(self, usuario: str, contrasena: str) -> Dict[str, Any]:
        """Autentica contra el endpoint CTR-005 (POST /auth/login) y almacena el JWT en self.token_auth."""
        ruta = "/auth/login"
        status_code, respuesta = self._post_http(ruta, {"usuario": usuario, "contrasena": contrasena})
        if status_code == 200 and "token" in respuesta:
            self.token_auth = respuesta["token"]
            logger.info(f"Autenticación exitosa en Backend para usuario '{usuario}'")
            return respuesta
        logger.warning(f"Fallo en login de Backend (HTTP {status_code}): {respuesta}")
        raise PermissionError(f"Error en login (HTTP {status_code}): {respuesta.get('mensaje', respuesta)}")

    def _headers(self) -> Dict[str, str]:
        """Encabezados HTTP estándar con autenticación Bearer opcional."""
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.token_auth:
            headers["Authorization"] = f"Bearer {self.token_auth}"
        return headers

    def _post_http(self, ruta: str, datos: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
        """Realiza una petición HTTP POST usando requests o urllib como fallback."""
        url = f"{self.base_url}{ruta}"
        if not self._esta_disponible():
            raise ConnectionError(f"Backend no alcanzable en {url}")
        payload_bytes = json.dumps(datos, ensure_ascii=False).encode("utf-8")

        if HAS_REQUESTS:
            try:
                res = requests.post(url, json=datos, headers=self._headers(), timeout=self.timeout)
                parsed = urlparse(self.base_url)
                ClienteBackendAgentes._fallos_por_host.pop(f"{parsed.hostname or '127.0.0.1'}:{parsed.port or 80}", None)
                try:
                    cuerpo = res.json()
                except Exception:
                    cuerpo = {"raw": res.text}
                return res.status_code, cuerpo
            except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as e:
                parsed = urlparse(self.base_url)
                ClienteBackendAgentes._fallos_por_host[f"{parsed.hostname or '127.0.0.1'}:{parsed.port or 80}"] = time.monotonic()
                raise ConnectionError(f"Backend no alcanzable en {url}: {e}")
        else:
            req = urllib.request.Request(url, data=payload_bytes, headers=self._headers(), method="POST")
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as response:
                    status_code = response.getcode()
                    cuerpo = json.loads(response.read().decode("utf-8"))
                    return status_code, cuerpo
            except urllib.error.HTTPError as e:
                status_code = e.code
                try:
                    cuerpo = json.loads(e.read().decode("utf-8"))
                except Exception:
                    cuerpo = {"error": str(e)}
                return status_code, cuerpo
            except urllib.error.URLError as e:
                ClienteBackendAgentes._ultimo_fallo_conexion = time.monotonic()
                raise ConnectionError(f"Backend no alcanzable en {url}: {e}")

    def _get_http(self, ruta: str, params: Optional[Dict[str, Any]] = None) -> Tuple[int, Dict[str, Any]]:
        """Realiza una petición HTTP GET con soporte para parámetros de consulta."""
        query_str = ""
        if params:
            query_parts = [f"{k}={v}" for k, v in params.items() if v is not None]
            if query_parts:
                query_str = "?" + "&".join(query_parts)
        url = f"{self.base_url}{ruta}{query_str}"
        if not self._esta_disponible():
            raise ConnectionError(f"Backend no alcanzable en {url}")

        if HAS_REQUESTS:
            try:
                res = requests.get(url, headers=self._headers(), timeout=self.timeout)
                parsed = urlparse(self.base_url)
                ClienteBackendAgentes._fallos_por_host.pop(f"{parsed.hostname or '127.0.0.1'}:{parsed.port or 80}", None)
                try:
                    cuerpo = res.json()
                except Exception:
                    cuerpo = {"raw": res.text}
                return res.status_code, cuerpo
            except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as e:
                parsed = urlparse(self.base_url)
                ClienteBackendAgentes._fallos_por_host[f"{parsed.hostname or '127.0.0.1'}:{parsed.port or 80}"] = time.monotonic()
                raise ConnectionError(f"Backend no alcanzable en {url}: {e}")
        else:
            req = urllib.request.Request(url, headers=self._headers(), method="GET")
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as response:
                    status_code = response.getcode()
                    cuerpo = json.loads(response.read().decode("utf-8"))
                    return status_code, cuerpo
            except urllib.error.HTTPError as e:
                status_code = e.code
                try:
                    cuerpo = json.loads(e.read().decode("utf-8"))
                except Exception:
                    cuerpo = {"error": str(e)}
                return status_code, cuerpo
            except urllib.error.URLError as e:
                raise ConnectionError(f"Backend no alcanzable en {url}: {e}")

    # =========================================================================
    # 1. CTR-003: CONSULTA DEL REGISTRO (lo escribe Backend en POST /consulta)
    # =========================================================================

    def obtener_consultas_mias(self, limit: int = 50, offset: int = 0) -> List[Dict[str, Any]]:
        """CTR-003: Recupera el registro de consultas del usuario autenticado vía GET /consultas/mias."""
        ruta = "/consultas/mias"
        params = {"limit": limit, "offset": offset}
        try:
            status_code, respuesta = self._get_http(ruta, params=params)
            if status_code == 200 and isinstance(respuesta, dict):
                return respuesta.get("consultas", [])
            logger.warning(f"Error al obtener consultas propias (HTTP {status_code}): {respuesta}")
            return []
        except ConnectionError as e:
            logger.warning(f"Backend no alcanzable para obtener consultas propias: {e}")
            return []

    def obtener_todas_consultas(
        self,
        usuario_id: Optional[int] = None,
        tipo: Optional[str] = None,
        estado: Optional[str] = None,
        desde: Optional[str] = None,
        hasta: Optional[str] = None,
        limit: int = 100,
        offset: int = 0
    ) -> List[Dict[str, Any]]:
        """CTR-003: Consulta el registro completo de consultas (solo admin) vía GET /consultas."""
        ruta = "/consultas"
        params = {
            "usuario_id": usuario_id,
            "tipo": tipo,
            "estado": estado,
            "desde": desde,
            "hasta": hasta,
            "limit": limit,
            "offset": offset
        }
        try:
            status_code, respuesta = self._get_http(ruta, params=params)
            if status_code == 200 and isinstance(respuesta, dict):
                return respuesta.get("consultas", [])
            logger.warning(f"Error al obtener registro global de consultas (HTTP {status_code}): {respuesta}")
            return []
        except ConnectionError as e:
            logger.warning(f"Backend no alcanzable para obtener registro global: {e}")
            return []

    # =========================================================================
    # 2. CTR-007: LECTURA DEL HISTORIAL (GET /chats/{id} con token de servicio)
    # =========================================================================

    def obtener_historial(self, chat_id: Any, limit: Optional[int] = None) -> List[Dict[str, Any]]:
        """Recupera los mensajes de un chat vía GET /chats/{chat_id} con límite opcional."""
        ruta = f"{self.RUTA_CHATS}/{chat_id}"
        params = {"limit": limit} if limit else None
        try:
            status_code, respuesta = self._get_http(ruta, params=params)
            if status_code == 200:
                mensajes = respuesta.get("mensajes") if isinstance(respuesta, dict) else (
                    respuesta if isinstance(respuesta, list) else []
                )
                logger.info(f"Historial recuperado para chat {chat_id}: {len(mensajes)} mensajes")
                return mensajes
            if status_code == 404:
                logger.info(f"Chat {chat_id} no encontrado en Backend (HTTP 404).")
                return []
            logger.warning(f"Error al recuperar historial de chat {chat_id} (HTTP {status_code}): {respuesta}")
            return []
        except ConnectionError as e:
            logger.warning(f"No se pudo consultar historial de chat {chat_id} (Backend caído): {e}")
            return []
