"""Modo guiado: procedimientos PRC vigentes, reconstruidos desde los fragmentos del índice activo.

El texto que se devuelve es el indexado, sin modelo de lenguaje ni reescritura. Solo se leen
documentos vigentes. Si no se puede reconstruir el procedimiento completo (falta una sección de
seguridad o un paso, o hay dos versiones vigentes) se responde con error: nunca un texto parcial.
Los formatos de fragmento que se deshacen aquí son los de ingesta/troceado.py.
"""

import logging
import re
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path

from .conocimiento import active
from .links import connect
from .sesiones import usuario_actual

log = logging.getLogger("arsoft.backend")
router = APIRouter(prefix="/procedimientos", tags=["Modo guiado"], dependencies=[Depends(usuario_actual)])

SECCIONES_PREVIAS = ("Objetivo", "Aplicabilidad", "Perfil autorizado", "Riesgos",
                     "Equipos de protección individual", "Herramientas necesarias", "Condiciones previas")
SECCION_PASOS = "Pasos"
SECCIONES_CIERRE = ("Valores esperados", "Criterios de aceptación", "Acción si el resultado no es correcto",
                    "Verificación final", "Documentos relacionados")
SECCIONES = SECCIONES_PREVIAS + (SECCION_PASOS,) + SECCIONES_CIERRE
OBLIGATORIAS = ("Perfil autorizado", "Riesgos", "Equipos de protección individual",
                "Herramientas necesarias", "Condiciones previas", "Criterios de aceptación")
RE_PASO = re.compile(r"^(\d+)\.\s")
RE_FECHA = re.compile(r"Fecha:\s*(\d{4}-\d{2}-\d{2})")

VIGENTES = "indice_version=%s AND NOT obsoleto AND sustituido_por IS NULL"
SQL_PROCEDIMIENTOS = f"""SELECT documento, version_documento, versiones, seccion, orden_en_seccion, texto,
    afectado_por FROM conocimiento.chunk WHERE {VIGENTES} AND tipo_documento='procedimiento'"""
SQL_BOLETIN = f"""SELECT documento, versiones, orden_en_seccion, texto
    FROM conocimiento.chunk WHERE {VIGENTES} AND tipo_documento='boletin' AND documento=%s
    ORDER BY orden_en_seccion"""


class ProcedimientoIncompleto(Exception):
    """Los fragmentos indexados no permiten reconstruir el procedimiento completo y sin ambigüedad."""


def _grupo(fila: dict) -> int:
    if fila["seccion"] == SECCION_PASOS:
        return 1
    return 2 if fila["seccion"].startswith(SECCIONES_CIERRE) else 0


def ensamblar(filas: list[dict]) -> dict:
    """Une los fragmentos de un procedimiento en secciones y pasos."""
    if not filas:
        raise ProcedimientoIncompleto("sin fragmentos")
    if len({f["version_documento"] for f in filas}) != 1:
        raise ProcedimientoIncompleto("hay más de una versión vigente")
    filas = sorted(filas, key=lambda f: (_grupo(f), f["orden_en_seccion"]))
    codigo = filas[0]["documento"]

    secciones: dict[str, list[str]] = {}
    actual = None
    for fila in filas:
        lineas = fila["texto"].split("\n")[1:]  # la primera línea es siempre el título
        if _grupo(fila) == 1:  # el grupo de pasos repite riesgos, EPI y condiciones: se descartan
            if SECCION_PASOS not in lineas:
                raise ProcedimientoIncompleto("fragmento de pasos sin encabezado")
            lineas = lineas[lineas.index(SECCION_PASOS):]
        for linea in lineas:
            if linea in SECCIONES:
                actual = linea
                secciones.setdefault(actual, [])
            elif actual:
                secciones[actual].append(linea)

    pasos: list[dict] = []
    for linea in secciones.pop(SECCION_PASOS, []):
        numero = RE_PASO.match(linea)
        if numero:
            pasos.append({"n": int(numero.group(1)), "texto": linea})
        elif pasos:  # línea partida por la ingesta: es la continuación del paso anterior
            pasos[-1]["texto"] += f" {linea}"
        else:
            raise ProcedimientoIncompleto("los pasos no empiezan por el primero")
    if not pasos or [p["n"] for p in pasos] != list(range(1, len(pasos) + 1)):
        raise ProcedimientoIncompleto("faltan pasos o no están en orden")
    for paso in pasos:  # «N+1. Mayúscula» dentro del texto: dos pasos fundidos
        if re.search(rf"(?<!>)\s{paso['n'] + 1}\.\s+[A-ZÁÉÍÓÚÑ¿]", paso["texto"]):
            raise ProcedimientoIncompleto(f"el paso {paso['n']} contiene el siguiente")
    faltan = [s for s in OBLIGATORIAS if not secciones.get(s)]
    if faltan:
        raise ProcedimientoIncompleto(f"faltan las secciones: {', '.join(faltan)}")

    titulo = filas[0]["texto"].split("\n", 1)[0].split(f"{codigo} — ", 1)[-1]
    fecha = RE_FECHA.search(filas[0]["texto"])
    return {
        "codigo": codigo,
        "titulo": titulo,
        "version": filas[0]["version_documento"],
        "fecha": fecha.group(1) if fecha else "",
        "versiones_vehiculo": sorted({v for f in filas for v in f["versiones"]}),
        "secciones": {nombre: "\n".join(lineas) for nombre, lineas in secciones.items()},
        "pasos": pasos,
    }


def _boletines(conn, version_indice: str, filas: list[dict]) -> list[dict]:
    """Texto de los boletines que la ingesta marcó como que afectan al procedimiento."""
    salida = []
    for corto in sorted({b for f in filas for b in f["afectado_por"]}):
        codigo = corto if corto.startswith("HTM240-") else f"HTM240-{corto}"
        trozos = conn.execute(SQL_BOLETIN, (version_indice, codigo)).fetchall()
        salida.append({"codigo": codigo,
                       "versiones_vehiculo": sorted({v for t in trozos for v in t["versiones"]}),
                       "texto": "\n".join(t["texto"] for t in trozos)})
    return salida


def _leer(conn, codigo: str | None = None) -> tuple[str, list[dict]]:
    conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
    version = active(conn)["version"]
    if codigo is None:
        return version, conn.execute(SQL_PROCEDIMIENTOS, (version,)).fetchall()
    return version, conn.execute(SQL_PROCEDIMIENTOS + " AND documento=%s", (version, codigo)).fetchall()


@router.get("")
def listar():
    with connect() as conn:
        version, filas = _leer(conn)
    por_codigo: dict[str, list[dict]] = {}
    for fila in filas:
        por_codigo.setdefault(fila["documento"], []).append(fila)
    procedimientos = []
    for codigo, suyas in sorted(por_codigo.items()):
        primera = min(suyas, key=lambda f: (_grupo(f), f["orden_en_seccion"]))
        procedimientos.append({
            "codigo": codigo,
            "titulo": primera["texto"].split("\n", 1)[0].split(f"{codigo} — ", 1)[-1],
            "version": primera["version_documento"],
            "versiones_vehiculo": sorted({v for f in suyas for v in f["versiones"]}),
        })
    return {"indice": version, "procedimientos": procedimientos}


@router.get("/{codigo}")
def detalle(codigo: Annotated[str, Path(pattern=r"^HTM240-PRC-\d{3}$")]):
    with connect() as conn:
        version, filas = _leer(conn, codigo)
        if not filas:
            raise HTTPException(404, detail={"codigo_error": "procedimiento_no_encontrado",
                                             "mensaje": "No hay una versión vigente de ese procedimiento."})
        boletines = _boletines(conn, version, filas)
    try:
        procedimiento = ensamblar(filas)
    except ProcedimientoIncompleto as error:
        log.error("Procedimiento %s no utilizable: %s", codigo, error)
        raise HTTPException(503, detail={
            "codigo_error": "procedimiento_incompleto",
            "mensaje": "El procedimiento no está completo en el índice. Consulta el documento original."})
    return {**procedimiento, "boletines": boletines, "indice": version}
