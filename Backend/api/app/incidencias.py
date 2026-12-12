"""Incidencias: escalado de una conversación a un especialista e histórico. Ver docs/INCIDENCIAS.md.

  POST  /incidencias  {"conversacion_id", "comentario"?}   escala un chat propio: 201, o 200 si ya había
                                                           una incidencia sin resolver de ese chat
  GET   /incidencias?estado=&q=&limit=&offset=             histórico, sin la conversación
  GET   /incidencias/{id}                                  detalle, con la conversación
  PATCH /incidencias/{id}  {"estado", "causa", "solucion"} causa y solución son obligatorias al resolver
  GET   /incidencias/referencias                           casos anteriores del corpus (HTM240-HIS-001)

Todas exigen sesión. El administrador ve todas las incidencias; cada usuario, las que lleva (una ajena da 404):
las que abrió o las que le traspasaron al dar de baja a otro.
La conversación se copia de aplicacion.mensaje al escalar: no se acepta texto de conversación del cliente
y borrar el chat no borra la incidencia.
"""

from datetime import timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from .links import connect
from .sesiones import usuario_actual
from .usuarios import RESPONSABLE

router = APIRouter(prefix="/incidencias", tags=["Incidencias"])
Estado = Literal["abierta", "en_curso", "resuelta"]

NO_ENCONTRADA = {"codigo_error": "incidencia_no_encontrada", "mensaje": "La incidencia no existe."}
CHAT_NO_ENCONTRADO = {"codigo_error": "conversacion_no_encontrada", "mensaje": "La conversación no existe."}
CHAT_VACIO = {"codigo_error": "conversacion_vacia", "mensaje": "La conversación no tiene mensajes que escalar."}
YA_RESUELTA = {"codigo_error": "incidencia_resuelta", "mensaje": "La incidencia ya está resuelta."}
FALTA_CIERRE = {"codigo_error": "faltan_causa_y_solucion",
                "mensaje": "Para resolver la incidencia escribe la causa y la solución."}
CASOS_CORPUS = "HTM240-HIS-001"
RESULTADOS = {"respuesta": "respondida con documentación", "sin_evidencia": "sin evidencia en la documentación",
              "aclaracion": "pendiente de una aclaración", "fuera_de_ambito": "fuera de ámbito"}
# La búsqueda ignora mayúsculas y tildes: se normalizan igual el texto guardado y lo buscado
_NORMAL = "translate(lower({}), 'áéíóúü', 'aeiouu')"
SOLO_AUTOR = {"codigo_error": "solo_autor",
              "mensaje": "Solo el técnico que lleva la incidencia puede resolverla."}



def _nombre(alias: str) -> str:
    """El nombre de un usuario se conserva tras darlo de baja, pero se dice."""
    return (f"coalesce({alias}.nombre_usuario || "
            f"CASE WHEN {alias}.activo THEN '' ELSE ' (usuario eliminado)' END, '')")


_SELECT = f"""
    SELECT i.*, {_nombre("u")} AS usuario, {_nombre("r")} AS resolutor, {_nombre("a")} AS responsable
    FROM aplicacion.incidencia i
    LEFT JOIN aplicacion.usuario u ON u.id = i.usuario_id
    LEFT JOIN aplicacion.usuario r ON r.id = i.resuelta_por
    LEFT JOIN aplicacion.usuario a ON a.id = i.asignada_a
"""


class Escalado(BaseModel):
    conversacion_id: str = Field(min_length=1, max_length=128)
    comentario: str = Field(default="", max_length=2000)


class Cambio(BaseModel):
    estado: Estado
    causa: str = Field(default="", max_length=4000)
    solucion: str = Field(default="", max_length=4000)


def _iso(fecha) -> str:
    return fecha.astimezone(timezone.utc).isoformat().replace("+00:00", "Z") if fecha else ""


def _incidencia(fila: dict, con_conversacion: bool = True) -> dict:
    datos = {
        "id": fila["id"], "conversacion_id": fila["conversacion_id"], "usuario": fila["usuario"],
        "responsable": fila["responsable"], "estado": fila["estado"], "resumen": fila["resumen"], "causa": fila["causa"],
        "solucion": fila["solucion"], "resuelta_por": fila["resolutor"], "creada_en": _iso(fila["creada_en"]),
        "actualizada_en": _iso(fila["actualizada_en"]), "resuelta_en": _iso(fila["resuelta_en"]),
    }
    if "puede_resolver" in fila:
        datos["puede_resolver"] = fila["puede_resolver"]
    if con_conversacion:
        datos["conversacion"] = fila["conversacion"]
    return datos


def _recortar(texto: str, tope: int = 300) -> str:
    """Corta por una palabra entera y avisa con «…»."""
    if len(texto) <= tope:
        return texto
    return texto[:tope].rsplit(" ", 1)[0].rstrip(" ,.;:") + "…"


def resumir(mensajes: list[dict], comentario: str) -> str:
    """Resumen sin modelo de lenguaje: lo que se preguntó, cómo acabó, qué se citó y las notas."""
    preguntas = [m["contenido"].strip() for m in mensajes if m["role"] == "user"]
    respuestas = [m for m in mensajes if m["role"] == "assistant"]
    lineas = []
    if preguntas:
        lineas.append(f"Consulta inicial: {_recortar(preguntas[0])}")
    if len(preguntas) > 1:
        lineas.append(f"Última pregunta: {_recortar(preguntas[-1])}")
    if respuestas:
        ultima = respuestas[-1]
        resultado = RESULTADOS.get(ultima["estado"]) or f"error ({ultima['codigo_error'] or 'sin código'})"
        lineas.append(f"Resultado de la última respuesta: {resultado}")
    citas = dict.fromkeys(f"{f.get('documento', '')} §{f.get('seccion', '')}"
                          for m in respuestas for f in m["fuentes"])
    if citas:
        lineas.append("Documentos citados: " + ", ".join(citas))
    if comentario:
        lineas.append(f"Notas del técnico: {comentario}")
    return "\n".join(lineas)


def _propia(conn, incidencia_id: int, usuario: dict, bloquear: bool = False) -> dict:
    """La incidencia si el usuario puede verla. Una ajena responde como una inexistente."""
    fila = conn.execute(
        _SELECT + f" WHERE i.id = %s AND (%s OR {RESPONSABLE} = %s)" + (" FOR UPDATE OF i" if bloquear else ""),
        (incidencia_id, usuario["rol"] == "admin", usuario["id"])).fetchone()
    if not fila:
        raise HTTPException(404, detail=NO_ENCONTRADA)
    # La cierra quien la lleva; el administrador solo si ese usuario ya no existe.
    responsable = fila["asignada_a"] if fila["asignada_a"] is not None else fila["usuario_id"]
    huerfana = responsable is None and usuario["rol"] == "admin"
    return {**fila, "puede_resolver": huerfana or responsable == usuario["id"]}


@router.post("", status_code=201)
def escalar(datos: Escalado, response: Response, usuario: Annotated[dict, Depends(usuario_actual)]):
    comentario = datos.comentario.strip()
    with connect() as conn:
        # El bloqueo del chat pone en fila dos escalados simultáneos de la misma conversación
        if not conn.execute("SELECT 1 FROM aplicacion.chat WHERE conversacion_id=%s AND usuario_id=%s FOR UPDATE",
                            (datos.conversacion_id, usuario["id"])).fetchone():
            raise HTTPException(404, detail=CHAT_NO_ENCONTRADO)
        mensajes = conn.execute(
            'SELECT role, contenido, estado, codigo_error, fuentes, "timestamp" FROM aplicacion.mensaje '
            "WHERE conversacion_id=%s ORDER BY orden", (datos.conversacion_id,)).fetchall()
        if not mensajes:
            raise HTTPException(422, detail=CHAT_VACIO)
        copia = [{**m, "timestamp": _iso(m["timestamp"])} for m in mensajes]
        abierta = conn.execute(
            "SELECT id, comentario FROM aplicacion.incidencia "
            "WHERE conversacion_id=%s AND estado <> 'resuelta' FOR UPDATE", (datos.conversacion_id,)).fetchone()
        if abierta:
            notas = "\n".join(n for n in (abierta["comentario"], comentario) if n)
            conn.execute("""
                UPDATE aplicacion.incidencia SET conversacion=%s, comentario=%s, resumen=%s, actualizada_en=now()
                WHERE id=%s
            """, (Jsonb(copia), notas, resumir(copia, notas), abierta["id"]))
            response.status_code = 200
            iid = abierta["id"]
        else:
            iid = conn.execute("""
                INSERT INTO aplicacion.incidencia (usuario_id, conversacion_id, conversacion, comentario, resumen)
                VALUES (%s, %s, %s, %s, %s) RETURNING id
            """, (usuario["id"], datos.conversacion_id, Jsonb(copia), comentario,
                  resumir(copia, comentario))).fetchone()["id"]
        return _incidencia(_propia(conn, iid, usuario))


@router.get("")
def listar(usuario: Annotated[dict, Depends(usuario_actual)],
           estado: Estado | None = None, q: str = Query("", max_length=200),
           limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)):
    condiciones, valores = [], {"limit": limit, "offset": offset}
    if usuario["rol"] != "admin":
        condiciones.append(f"{RESPONSABLE} = %(usuario)s")
        valores["usuario"] = usuario["id"]
    if estado:
        condiciones.append("i.estado = %(estado)s")
        valores["estado"] = estado
    if q.strip():
        literal = q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        valores["q"] = f"%{literal}%"
        buscado = _NORMAL.format("%(q)s")
        campos = " OR ".join(f"{_NORMAL.format(c)} LIKE {buscado}"
                             for c in ("i.resumen", "i.causa", "i.solucion"))
        mensaje = _NORMAL.format("(m->>'contenido')")
        condiciones.append(f"({campos} OR EXISTS (SELECT 1 FROM jsonb_array_elements(i.conversacion) m "
                           f"WHERE {mensaje} LIKE {buscado}))")
    where = f" WHERE {' AND '.join(condiciones)}" if condiciones else ""
    with connect() as conn:
        total = conn.execute("SELECT count(*) AS n FROM aplicacion.incidencia i" + where, valores).fetchone()["n"]
        filas = conn.execute(
            _SELECT + where + " ORDER BY i.creada_en DESC, i.id DESC LIMIT %(limit)s OFFSET %(offset)s",
            valores).fetchall()
    return {"incidencias": [_incidencia(f, con_conversacion=False) for f in filas], "total": total}


@router.get("/referencias")
def referencias(_: Annotated[dict, Depends(usuario_actual)]):
    """Casos del corpus tal como están indexados. No se importan como incidencias."""
    with connect() as conn:
        casos = conn.execute("""
            SELECT c.seccion, c.pagina, c.texto FROM conocimiento.chunk c
            JOIN conocimiento.indice_version v ON v.version = c.indice_version AND v.activo
            JOIN conocimiento.documento d ON d.doc_id = c.doc_id
            WHERE d.codigo = %s AND NOT c.obsoleto ORDER BY c.pagina, c.orden_en_seccion, c.chunk_id
        """, (CASOS_CORPUS,)).fetchall()
    return {"casos": casos}


@router.get("/{incidencia_id}")
def ver(incidencia_id: int, usuario: Annotated[dict, Depends(usuario_actual)]):
    with connect() as conn:
        return _incidencia(_propia(conn, incidencia_id, usuario))


@router.patch("/{incidencia_id}")
def cambiar(incidencia_id: int, datos: Cambio, usuario: Annotated[dict, Depends(usuario_actual)]):
    resolver = datos.estado == "resuelta"
    causa, solucion = (datos.causa.strip(), datos.solucion.strip()) if resolver else ("", "")
    with connect() as conn:
        incidencia = _propia(conn, incidencia_id, usuario, bloquear=True)
        if incidencia["estado"] == "resuelta":
            raise HTTPException(409, detail=YA_RESUELTA)
        if resolver and not incidencia["puede_resolver"]:
            raise HTTPException(403, detail=SOLO_AUTOR)
        if resolver and not (causa and solucion):
            raise HTTPException(422, detail=FALTA_CIERRE)
        conn.execute("""
            UPDATE aplicacion.incidencia
            SET estado=%(estado)s, causa=%(causa)s, solucion=%(solucion)s, actualizada_en=now(),
                resuelta_por=%(quien)s, resuelta_en=CASE WHEN %(resolver)s THEN now() END
            WHERE id=%(id)s
        """, {"estado": datos.estado, "causa": causa, "solucion": solucion, "id": incidencia_id,
              "resolver": resolver, "quien": usuario["id"] if resolver else None})
        return _incidencia(_propia(conn, incidencia_id, usuario))
