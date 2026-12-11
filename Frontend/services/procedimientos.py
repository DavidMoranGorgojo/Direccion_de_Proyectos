"""Modo guiado: GET /procedimientos y GET /procedimientos/{codigo} del Backend.

No hay datos de ejemplo: el texto de un procedimiento solo puede venir de la documentación indexada.
"""
from __future__ import annotations
import re
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QThread, Signal

import config
from services import api

RUTA = "/procedimientos"
SIMULADO = ("El modo guiado necesita conexión con el Backend (la documentación indexada); "
            "no está disponible en modo simulado.")
NO_DISPONIBLE = "No se han podido obtener los procedimientos. Inténtalo más tarde."
SIN_CONEXION = "No se ha podido contactar con el servidor."


@dataclass
class Resultado:
    ok: bool
    datos: object = None
    error: str = ""
    sesion_caducada: bool = False


def _pedir(ruta: str) -> Resultado:
    if api.is_mock():
        return Resultado(False, error=SIMULADO)
    try:
        status, cuerpo = api.call("GET", ruta)
    except api.ConfigError as e:
        return Resultado(False, error=str(e))
    except api.ConnectionFailed:
        return Resultado(False, error=SIN_CONEXION)
    if status in (401, 403):
        return Resultado(False, error=api.SESSION_EXPIRED, sesion_caducada=True)
    if status != 200 or cuerpo is None:
        mensaje = (cuerpo or {}).get("mensaje")
        return Resultado(False, error=mensaje if isinstance(mensaje, str) else NO_DISPONIBLE)
    return Resultado(True, cuerpo)


def listar() -> Resultado:
    r = _pedir(RUTA)
    if not r.ok:
        return r
    lista = r.datos.get("procedimientos")
    claves = {"codigo", "titulo", "version", "versiones_vehiculo"}
    if not isinstance(lista, list) or not all(isinstance(p, dict) and claves <= p.keys() for p in lista):
        return Resultado(False, error=NO_DISPONIBLE)
    return Resultado(True, lista)


def obtener(codigo: str) -> Resultado:
    if not re.fullmatch(r"HTM240-PRC-\d{3}", codigo):
        return Resultado(False, error=NO_DISPONIBLE)
    r = _pedir(f"{RUTA}/{codigo}")
    if r.ok and not _completo(r.datos):
        return Resultado(False, error=NO_DISPONIBLE)
    return r


def _completo(p: dict) -> bool:
    return (all(isinstance(p.get(k), str) and p[k] for k in ("codigo", "titulo", "version"))
            and isinstance(p.get("versiones_vehiculo"), list)
            and isinstance(p.get("secciones"), dict)
            and isinstance(p.get("boletines"), list)
            and isinstance(p.get("pasos"), list) and bool(p["pasos"])
            and all(isinstance(x, dict) and isinstance(x.get("n"), int) and isinstance(x.get("texto"), str)
                    for x in p["pasos"]))


def carpeta_partes() -> Path:
    """Carpeta local de los partes: ARSOFT_PARTES_DIR o ~/ARSOFT/partes."""
    propia = config.load_settings().get("ARSOFT_PARTES_DIR", "").strip()
    return Path(propia).expanduser() if propia else Path.home() / "ARSOFT" / "partes"


_en_marcha: set = set()   # evita que un hilo se destruya si la ventana se cierra antes de que acabe


class Consulta(QThread):
    """Ejecuta listar() u obtener() fuera del hilo de la interfaz."""
    done = Signal(object)  # Resultado

    def __init__(self, funcion, *args):
        super().__init__()
        self._funcion, self._args = funcion, args
        _en_marcha.difference_update([h for h in _en_marcha if h.isFinished()])
        _en_marcha.add(self)

    def run(self) -> None:
        self.done.emit(self._funcion(*self._args))
