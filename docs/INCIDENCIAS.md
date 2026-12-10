# Escalado e histórico de incidencias

- `POST /incidencias` escala un chat propio; `GET /incidencias` (histórico con filtro y búsqueda), `GET /incidencias/{id}`,
  `PATCH /incidencias/{id}` (estado; para resolver exige causa y solución) y `GET /incidencias/referencias` (casos de HTM240-HIS-001).
- Tabla nueva `aplicacion.incidencia` (idempotente, en `Backend/db/init/01_conocimiento.sql`).
- La conversación se copia al escalar: borrar el chat no borra la incidencia. Como mucho una sin resolver por conversación.
- El resumen se genera sin modelo de lenguaje.

## Quién resuelve
- La resuelve el técnico que la abrió. El administrador ve todas y puede cambiar su estado, pero no cerrarlas,
  salvo que el usuario que la abrió se haya borrado: entonces la cierra el administrador.
