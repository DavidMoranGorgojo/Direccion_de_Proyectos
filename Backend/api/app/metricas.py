"""Panel de métricas: agregados del registro de consultas (CTR-003) y de las valoraciones (CTR-001).

  GET /metricas?desde=AAAA-MM-DD&hasta=AAAA-MM-DD   solo admin; ambos días incluidos y opcionales

Solo lee. Cuenta las consultas de /consulta (tipo 'consulta'), no las búsquedas internas. Los días son
los de ARSOFT_ZONA_HORARIA (por defecto Europe/Madrid). Ver docs/PANEL_METRICAS.md.
"""

import os
from datetime import date, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from .links import connect
from .sesiones import solo_admin

router = APIRouter(prefix="/metricas", tags=["Panel de métricas"])
ESTADOS = ("respuesta", "sin_evidencia", "aclaracion", "fuera_de_ambito", "error")
SIN_RESPUESTA = ["sin_evidencia", "fuera_de_ambito", "error"]  # una aclaración es un paso del diálogo
MAX_DOCUMENTOS = 10
MAX_SIN_RESPUESTA = 20
MAX_NEGATIVAS = 50
RANGO_INVALIDO = {"codigo_error": "entrada_invalida",
                  "mensaje": "La fecha inicial no puede ser posterior a la final."}

# CTE común: las consultas del rango. Los límites son las medianoches locales, en timestamptz.
RANGO = """
WITH consultas AS (
    SELECT * FROM aplicacion.registro_consulta
    WHERE tipo = 'consulta'
      AND (%(desde)s::date IS NULL OR creado_en >= %(desde)s::date::timestamp AT TIME ZONE %(zona)s)
      AND (%(hasta)s::date IS NULL OR creado_en < (%(hasta)s::date + 1)::timestamp AT TIME ZONE %(zona)s)
)
"""


def _iso(fecha) -> str:
    return fecha.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def agregar(conn, desde: date | None, hasta: date | None, zona: str) -> dict:
    args = {"desde": desde, "hasta": hasta, "zona": zona, "sin": SIN_RESPUESTA,
            "max_doc": MAX_DOCUMENTOS, "max_sin": MAX_SIN_RESPUESTA,
            "max_neg": MAX_NEGATIVAS}

    def filas(sql: str) -> list[dict]:
        return conn.execute(RANGO + sql, args).fetchall()

    por_estado = dict.fromkeys(ESTADOS, 0)
    por_estado.update({f["estado"]: f["n"] for f in filas(
        "SELECT estado, count(*) AS n FROM consultas GROUP BY estado")})

    latencia = filas("""
        SELECT percentile_cont(0.5)  WITHIN GROUP (ORDER BY latencia_ms) AS mediana,
               percentile_cont(0.95) WITHIN GROUP (ORDER BY latencia_ms) AS p95
        FROM consultas""")[0]

    # EXISTS y no JOIN: el trace_id del registro no es único y cada valoración cuenta una vez.
    votos = filas("""
        SELECT count(*) AS total, count(*) FILTER (WHERE v.util) AS utiles
        FROM aplicacion.valoracion v
        WHERE EXISTS (SELECT 1 FROM consultas c
                      WHERE c.usuario_id = v.usuario_id AND c.trace_id = v.trace_id)""")[0]

    por_dia = filas("""
        SELECT (creado_en AT TIME ZONE %(zona)s)::date AS fecha, count(*) AS total,
               count(*) FILTER (WHERE estado = 'respuesta') AS respondidas
        FROM consultas GROUP BY 1 ORDER BY 1""")

    # El registro guarda chunk_id; el documento se toma del índice activo o, si ya no está, del más nuevo.
    documentos = filas("""
        , fragmentos AS (
            SELECT DISTINCT ON (k.chunk_id) k.chunk_id, k.documento, k.version_documento
            FROM conocimiento.chunk k JOIN conocimiento.indice_version i ON i.version = k.indice_version
            ORDER BY k.chunk_id, i.activo DESC, i.creado_en DESC
        )
        SELECT f.documento, f.version_documento AS version, count(DISTINCT c.id) AS citas
        FROM consultas c CROSS JOIN LATERAL unnest(c.chunk_ids) AS citado(chunk_id)
        JOIN fragmentos f USING (chunk_id)
        GROUP BY 1, 2 ORDER BY 3 DESC, 1, 2 LIMIT %(max_doc)s""")

    sin_respuesta = filas("""
        SELECT creado_en, pregunta, estado, codigo_error FROM consultas
        WHERE estado = ANY(%(sin)s) ORDER BY creado_en DESC, id DESC LIMIT %(max_sin)s""")

    # Solo cuentan las consultas con medida: las anteriores al registro de tokens no tienen dato.
    tokens = filas("""
        SELECT (creado_en AT TIME ZONE %(zona)s)::date AS fecha, count(*) AS consultas,
               sum(tokens_rapido_entrada) AS rapido_entrada, sum(tokens_rapido_salida) AS rapido_salida,
               sum(tokens_potente_entrada) AS potente_entrada, sum(tokens_potente_salida) AS potente_salida
        FROM consultas WHERE tokens_rapido_entrada IS NOT NULL GROUP BY 1 ORDER BY 1""")
    campos = ("rapido_entrada", "rapido_salida", "potente_entrada", "potente_salida")
    suma = {c: sum(int(f[c]) for f in tokens) for c in campos}

    # Sin el usuario: el administrador ve qué falló, no quién votó.
    negativas = filas("""
        SELECT v.creado_en, c.pregunta, v.respuesta, v.motivo
        FROM aplicacion.valoracion v
        JOIN LATERAL (SELECT pregunta FROM consultas c
                      WHERE c.usuario_id = v.usuario_id AND c.trace_id = v.trace_id
                      ORDER BY c.id LIMIT 1) c ON true
        WHERE NOT v.util ORDER BY v.creado_en DESC, v.id DESC LIMIT %(max_neg)s""")

    return {
        "desde": desde.isoformat() if desde else None,
        "hasta": hasta.isoformat() if hasta else None,
        "zona": zona,
        "total": sum(por_estado.values()),
        "por_estado": por_estado,
        "latencia_ms": {k: None if v is None else round(v, 1) for k, v in latencia.items()},
        "valoraciones": {**votos, "porcentaje_utiles":
                         round(100 * votos["utiles"] / votos["total"], 1) if votos["total"] else None},
        "por_dia": [{**f, "fecha": f["fecha"].isoformat()} for f in por_dia],
        "documentos": documentos,
        "sin_respuesta": [{**f, "creado_en": _iso(f["creado_en"])} for f in sin_respuesta],
        "tokens": {
            "consultas_con_dato": sum(f["consultas"] for f in tokens),
            "rapido": {"entrada": suma["rapido_entrada"], "salida": suma["rapido_salida"]},
            "potente": {"entrada": suma["potente_entrada"], "salida": suma["potente_salida"]},
            "por_dia": [{"fecha": f["fecha"].isoformat(), **{c: int(f[c]) for c in campos}} for f in tokens],
        },
        "negativas": [{**f, "creado_en": _iso(f["creado_en"])} for f in negativas],
    }


@router.get("")
def metricas(_: Annotated[dict, Depends(solo_admin)], desde: date | None = None, hasta: date | None = None):
    if desde and hasta and desde > hasta:
        raise HTTPException(422, detail=RANGO_INVALIDO)
    zona = os.getenv("ARSOFT_ZONA_HORARIA", "").strip() or "Europe/Madrid"
    with connect() as conn:  # un fallo de PostgreSQL lo convierte main.py en 503 servicio_no_disponible
        return agregar(conn, desde, hasta, zona)
