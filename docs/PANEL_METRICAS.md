# Panel de métricas (solo administradores)

Botón «Panel de métricas» en la barra lateral. Pide `GET /metricas` y enseña las cifras del periodo
elegido (por defecto, los últimos 30 días). No hay tablas nuevas: solo lee
`aplicacion.registro_consulta` y `aplicacion.valoracion`. No cambia ningún contrato CTR-00x.

## Endpoint

`GET /metricas?desde=AAAA-MM-DD&hasta=AAAA-MM-DD` con sesión de rol `admin` (401 sin sesión, 403 si no es
admin, 422 si una fecha no es válida o `desde` es posterior a `hasta`). Ambas fechas son opcionales e
incluyen el día completo.

Devuelve `total`, `por_estado`, `latencia_ms` (`mediana`, `p95`), `valoraciones` (`total`, `utiles`,
`porcentaje_utiles`), `por_dia`, `documentos` (10 como máximo), `sin_respuesta` (20 como máximo) y el
periodo aplicado (`desde`, `hasta`, `zona`).

## Decisiones

- Solo cuentan las consultas de `/consulta` (`tipo = 'consulta'`), no las búsquedas internas.
- Los días son los de `ARSOFT_ZONA_HORARIA` (por defecto `Europe/Madrid`), no los de UTC.
- «Sin respuesta» son `sin_evidencia`, `fuera_de_ambito` y `error`. Una `aclaracion` es un paso del
  diálogo y solo aparece en el reparto por estado.
- La lista de preguntas no identifica al usuario.
- Las valoraciones se filtran por la fecha de la consulta valorada, no por la del voto.
- «Más citados» cuenta consultas, no fragmentos, y distingue la versión del documento (permite ver si
  se está citando una sustituida).
- El registro solo guarda `chunk_id`: el documento se obtiene del índice activo o del más reciente que lo
  contenga. Un fragmento que ya no esté en ningún índice conservado no se cuenta.
- La evolución solo lista los días con consultas.
- El Frontend oculta el botón según el `rol` que devuelve el login; el control de acceso es del Backend.
