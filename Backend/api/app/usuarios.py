"""Alta y baja de usuarios.

  GET  /usuarios                                            todos, con sus incidencias pendientes
  POST /usuarios  {"nombre_usuario", "nombre", "contrasena", "rol"}   201
  POST /usuarios/{id}/baja  {"reasignar_a"?}                desactiva; no se borra nada

Solo administradores. Quien tiene incidencias sin resolver no se puede dar de baja sin elegir qué usuario
activo las lleva: sigue figurando quién las abrió, y el responsable es quien las ve y las resuelve.
"""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator

from .links import connect
from .sesiones import ACCESO_DENEGADO, hash_password, solo_admin

router = APIRouter(prefix="/usuarios", tags=["Usuarios"])
Admin = Annotated[dict, Depends(solo_admin)]

# Quién lleva hoy una incidencia: el responsable al que se traspasó o, si no, quien la abrió.
RESPONSABLE = "coalesce(i.asignada_a, i.usuario_id)"

_SELECT = f"""
    SELECT u.id, u.nombre_usuario, u.nombre, u.rol, u.activo,
           (SELECT count(*) FROM aplicacion.incidencia i
            WHERE i.estado <> 'resuelta' AND {RESPONSABLE} = u.id) AS incidencias_pendientes
    FROM aplicacion.usuario u
"""


class Alta(BaseModel):
    nombre_usuario: str = Field(pattern=r"^[a-z0-9._-]{1,64}$")
    nombre: str = Field(min_length=1, max_length=100)
    contrasena: str = Field(min_length=8, max_length=128)
    rol: Literal["usuario", "admin"] = "usuario"

    @field_validator("nombre_usuario", mode="before")
    @classmethod
    def normalizar(cls, v):  # igual que hace el login
        return v.strip().lower() if isinstance(v, str) else v

    @field_validator("nombre", mode="before")
    @classmethod
    def recortar(cls, v):
        return v.strip() if isinstance(v, str) else v

    @field_validator("contrasena")
    @classmethod
    def cabe_en_bcrypt(cls, v):
        if len(v.encode()) > 72:
            raise ValueError("bcrypt solo admite 72 bytes")
        return v


class Baja(BaseModel):
    reasignar_a: int | None = None


def _error(status: int, codigo: str, mensaje: str) -> HTTPException:
    return HTTPException(status, detail={"codigo_error": codigo, "mensaje": mensaje})


@router.get("")
def listar(_: Admin):
    with connect() as conn:
        return {"usuarios": conn.execute(_SELECT + " ORDER BY u.activo DESC, u.nombre_usuario").fetchall()}


@router.post("", status_code=201)
def alta(datos: Alta, _: Admin):
    with connect() as conn:
        fila = conn.execute("""
            INSERT INTO aplicacion.usuario (nombre_usuario, nombre, password_hash, rol)
            VALUES (%s, %s, %s, %s) ON CONFLICT (nombre_usuario) DO NOTHING RETURNING id
        """, (datos.nombre_usuario, datos.nombre, hash_password(datos.contrasena), datos.rol)).fetchone()
        if not fila:
            raise _error(409, "usuario_existente", "Ya hay un usuario con ese nombre.")
        return conn.execute(_SELECT + " WHERE u.id = %s", (fila["id"],)).fetchone()


@router.post("/{usuario_id}/baja")
def baja(usuario_id: int, datos: Baja, admin: Admin):
    with connect() as conn:
        # Bloquear a los administradores pone en fila dos bajas simultáneas: no pueden anularse entre sí.
        admins = conn.execute("SELECT id FROM aplicacion.usuario WHERE rol='admin' AND activo "
                              "ORDER BY id FOR UPDATE").fetchall()
        if admin["id"] not in {a["id"] for a in admins}:
            raise HTTPException(403, detail=ACCESO_DENEGADO)
        if usuario_id == admin["id"]:
            raise _error(409, "baja_propia", "No puedes darte de baja a ti mismo.")
        usuario = conn.execute("SELECT activo FROM aplicacion.usuario WHERE id=%s FOR UPDATE",
                               (usuario_id,)).fetchone()
        if not usuario:
            raise _error(404, "usuario_no_encontrado", "El usuario no existe.")
        if not usuario["activo"]:
            raise _error(409, "usuario_ya_de_baja", "Ese usuario ya está dado de baja.")
        pendientes = conn.execute(
            f"SELECT i.id FROM aplicacion.incidencia i WHERE i.estado <> 'resuelta' AND {RESPONSABLE} = %s "
            "FOR UPDATE", (usuario_id,)).fetchall()
        if pendientes:
            if datos.reasignar_a is None:
                raise _error(409, "falta_responsable",
                             f"Tiene {len(pendientes)} incidencias sin resolver: elige quién las lleva.")
            if datos.reasignar_a == usuario_id or not conn.execute(
                    "SELECT 1 FROM aplicacion.usuario WHERE id=%s AND activo FOR UPDATE",
                    (datos.reasignar_a,)).fetchone():
                raise _error(422, "responsable_no_valido", "El responsable elegido no puede llevar incidencias.")
            conn.execute("UPDATE aplicacion.incidencia SET asignada_a=%s, actualizada_en=now() "
                         "WHERE id = ANY(%s)", (datos.reasignar_a, [p["id"] for p in pendientes]))
        conn.execute("UPDATE aplicacion.usuario SET activo=false WHERE id=%s", (usuario_id,))
        return conn.execute(_SELECT + " WHERE u.id = %s", (usuario_id,)).fetchone()
