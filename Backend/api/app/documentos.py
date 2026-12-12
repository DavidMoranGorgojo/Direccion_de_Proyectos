"""PDF del corpus para el visor de fuentes del Frontend. Solo lectura y sin base de datos.

GET /documentos/{codigo}?obsoleto=false|true&version=1.0  (exige sesión, CTR-005)

El cliente nunca indica rutas: da el código del documento (validado) y el archivo se busca por
nombre dentro de ARSOFT_MANUALES_DIR (/data/manuales en el contenedor), igual que lo nombra la
ingesta: «HTM240-MNT-001_….pdf» el vigente y «…_v1.0_SUSTITUIDO.pdf» el sustituido.
"""

import os
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi import Path as Parametro
from fastapi.responses import FileResponse

from .sesiones import usuario_actual

CODIGO = r"^[A-Z0-9]{2,12}-[A-Z]{3}-[0-9]{3}$"
VERSION = r"^[0-9]{1,3}\.[0-9]{1,3}$"
router = APIRouter(tags=["Documentos"], dependencies=[Depends(usuario_actual)])


def carpeta() -> Path:
    return Path(os.getenv("ARSOFT_MANUALES_DIR") or "/data/manuales")


def buscar(codigo: str, obsoleto: bool, version: str | None) -> Path | None:
    raiz = carpeta().resolve()
    for ruta in sorted(raiz.rglob("*.pdf")):
        nombre = ruta.name
        if not nombre.startswith((f"{codigo}_", f"{codigo}.")):
            continue
        if ("SUSTITUIDO" in nombre.upper()) != obsoleto:
            continue
        # Solo el sustituido lleva la versión en el nombre: no se entrega una versión distinta.
        if obsoleto and version and f"_v{version}_" not in nombre:
            continue
        real = ruta.resolve()
        if real.is_file() and real.is_relative_to(raiz):    # un enlace no saca del corpus
            return real
    return None


@router.get("/documentos/{codigo}", response_class=FileResponse)
def documento(codigo: Annotated[str, Parametro(pattern=CODIGO)], obsoleto: bool = False,
              version: Annotated[str | None, Query(pattern=VERSION)] = None):
    ruta = buscar(codigo, obsoleto, version)
    if ruta is None:
        raise HTTPException(404, detail={"codigo_error": "documento_no_disponible",
                                         "mensaje": "El documento no está disponible."})
    return FileResponse(ruta, media_type="application/pdf", filename=ruta.name,
                        content_disposition_type="inline")
