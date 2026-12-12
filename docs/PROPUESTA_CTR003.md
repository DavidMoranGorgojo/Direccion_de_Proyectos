# Propuesta para Backend — CTR-003 (registro de consultas)

**Estado:** pendiente de aprobación por el departamento de Backend.
**No requiere cambios de código en Backend ni en PostgreSQL.**

## Problema

Agentes enviaba cada turno a `POST /registros`, ruta que Backend no expone. Además lo hacía dos
veces por turno (desde `Agents/service.py` y desde `Agents/agente1/core.py`), lo que producía dos
HTTP 404 con el mismo `trace_id` en cada consulta. El 404 se trataba como "datos inválidos", así
que esos registros se descartaban sin guardarse. Uno de los dos envíos incluía además la pregunta
del usuario, que la auditoría técnica de Agentes excluye a propósito.

Al usuario no le afectaba, porque Backend ya registra cada turno él mismo.

## Situación real del Backend (versión auditada)

- `POST /consulta` → `guardar()` → `registro.registrar()` inserta en `aplicacion.registro_consulta`:
  `trace_id`, pregunta, estado, código de error, `chunk_id` citados, latencia, usuario y conversación.
- `GET /consultas/mias` y `GET /consultas` (admin) permiten leer el registro.
- No existe `POST /registros`, ni `POST /chats`, ni `POST /chats/{id}/mensajes`.

## Texto propuesto para CTR-003

> El registro de consultas de usuario lo persiste **exclusivamente Backend** dentro de
> `POST /consulta`, una fila por turno identificada por `trace_id`. Se consulta mediante
> `GET /consultas/mias` (usuario) y `GET /consultas` (administrador).
>
> Agentes no envía registros a Backend. Conserva una **auditoría técnica local** en JSONL
> (`ARSOFT_AUDIT_PATH`), con una línea por `trace_id` (estado, estado de Agente 2, `chunk_id`
> y latencia, sin pregunta ni respuesta), para evaluar la trazabilidad y las latencias.

## Contingencia

- Si PostgreSQL falla al guardar el turno, Backend entrega igualmente la respuesta y lo anota en su
  log (comportamiento actual de `guardar()`). El `trace_id` sigue presente en la auditoría local de
  Agentes, lo que permite reconstruir qué pasó en ese turno.
- Si Backend considera necesaria una cola de reintento para esas filas, sería un cambio interno
  suyo (no de Agentes) y queda fuera de esta propuesta.

## Cambios hechos en Agentes (rama `fixes-bloque3`)

- Eliminados los dos envíos a `POST /registros` y los métodos del cliente que apuntaban a rutas
  inexistentes (`registrar_turno`, `sincronizar_pendientes`, `crear_chat`, `guardar_mensaje`).
- La auditoría JSONL es idempotente por `trace_id`.
- El historial se lee una sola vez por sesión.
- Test que comprueba que el cliente solo usa rutas que existen en `Backend.api.app.main.app`.
