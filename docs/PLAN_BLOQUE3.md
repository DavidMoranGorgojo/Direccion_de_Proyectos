# Plan de trabajo — Bloque 3 (integración, CTR-003 y despliegue)

Rama: `fixes-bloque3` (sale de `fixes`). La PR va **hacia `fixes`**, nunca hacia `main`.

Regla general: cada fase termina con una **comprobación** y un **commit propio**. No se pasa a la
siguiente fase si la comprobación falla.

---

## Diagnóstico inicial (lo que ya se ha verificado en el código)

| # | Hallazgo | Dónde |
|---|----------|-------|
| D1 | El turno se envía **dos veces** a `POST /registros`: una desde `consultar_asistente()` y otra desde el servicio. Por eso salen **dos 404 con el mismo `trace_id`**. | `Agents/agente1/core.py:1733`, `Agents/service.py:162` |
| D2 | Backend **no tiene** `POST /registros`. CTR-003 en Backend es `GET /consultas/mias` y `GET /consultas`, y el registro lo hace `guardar()` dentro de `/consulta`. | `Backend/api/app/registro.py:18`, `Backend/api/app/main.py:259` |
| D3 | Un 404 cae en la rama 4xx de `registrar_turno()` → se descarta y **no** se guarda offline. `auditoria_offline.jsonl` en la práctica nunca se usa contra el Backend real. | `Agents/agente1/cliente_backend.py:253` |
| D4 | `crear_chat()` (`POST /chats`) y `guardar_mensaje()` (`POST /chats/{id}/mensajes`) apuntan a rutas que Backend **no expone**. No se llaman desde código de producción (solo tests y simulador). `GET /chats/{id}` **sí existe** con token de servicio (CTR-007) y se mantiene. | `cliente_backend.py:409-450`, `Backend/api/app/historial.py:133` |
| D4b | **Lectura de historial duplicada**: `_crear_agente()` restaura memoria al crear la sesión, pero no marca `_memoria_restaurada`; si el chat es nuevo (historial vacío), `consultar_asistente()` vuelve a hacer `GET /chats/{id}` en el primer turno. | `Agents/service.py:39`, `core.py:1666-1670` |
| D5 | Inconsistencia de variables: `Agente1.__init__` crea el cliente si existe `ARSOFT_BACKEND_URL`, pero el cliente lee `BACKEND_URL`. | `core.py:435`, `cliente_backend.py:100` |
| D6 | `/agentes/salud` siempre consulta `OLLAMA_URL/models` aunque el proveedor sea Legio → 503 → Backend `/ready` marca `agentes: unavailable`. | `Agents/service.py:205-226` |
| D7 | Backend `/ready` llama a `/agentes/salud` con **timeout 3 s**; si la salud de A2 tarda (carga de modelos), da falso negativo. | `Backend/api/app/main.py:200` |
| D8 | `agentes.def` **no copia** `cliente_backend.py` ni `cliente_cluster.py` → la imagen oficial no puede usar Legio (`core.py:47` importa `cliente_cluster`). | `Agents/apptainer/agentes.def` (%files) |
| D9 | `start-all.sh` arranca Agentes con `--cleanenv` y solo exporta variables `OLLAMA_*`, `USE_REAL_AGENT2`, `AGENT2_BACKEND_BASE_URL` y el token. **No llegan** `LLM_PROVIDER`, `LLM_BASE_URL`, `LLM_KEY`, `LLM_ROL_*`, `LLM_TIMEOUT_S`, `BACKEND_URL`. Además la clave en `~/.config/llm-gvis/api_key` no existe dentro del contenedor. | `apptainer/start-all.sh:268-291` |
| D10 | `USE_REAL_AGENT2=0` por defecto en las plantillas → el simulador se activa en silencio. | `start-all.sh:166,176`, `service.py:28` |
| D11 | `.gitattributes` ya fuerza LF en `*.sh`/`*.def`, pero las copias ya clonadas con CRLF no se corrigen solas. | `.gitattributes` |
| D12 | `usuarios_prueba --desarrollo` solo se ejecuta en `start-all.sh` (con `ARSOFT_SEED_DEV_USERS=1`); el arranque manual del Backend no lo hace. | `start-all.sh:264` |

---

## Fase 0 — Línea base (sin tocar código)

1. Ejecutar los tests actuales y **guardar el resultado** (número de passed/failed) para comparar al final:
   - `pytest Test/test_Agents Test/test_Backend Test/test_Integracion -q`
   - Hacerlo **sin** variables de Legio y **con** ellas (anotar si algo cambia: eso es el Bloque 4, solo se anota).
2. Reproducir los fallos en el entorno real (WSL/Linux + Apptainer):
   - Una consulta por `/consulta` → anotar en el log de Agentes los **2 × 404** con el mismo `trace_id`.
   - `GET /ready` del Backend → anotar `agentes: unavailable` con proveedor Legio.
3. Listar qué hay dentro de la imagen actual: `apptainer exec agentes.sif ls -R /opt/arsoft/Agents/agente1`.

✅ **Comprobación:** tenemos capturado el "antes" (tests + logs + `/ready`) en `docs/evidencias/`.

---

## Fase 1 — CTR-003: registro único (3.1, 3.2, 3.3)

**Decisión propuesta:** Backend es el **único** responsable de persistir la consulta del usuario
(ya lo hace en `/consulta → guardar()`). Agentes conserva **solo** su auditoría técnica local
(`agente1_registros.jsonl`, con latencias, estado de A2 y `chunk_id`).

Antes de tocar nada, comprobar en los contratos originales (CTR-003) si se exige contingencia
offline del lado de Agentes. Si la exige, la contingencia pasa a ser la auditoría JSONL local
(ya existe y no depende del Backend), no un reenvío a una ruta que no existe.

Cambios (todos en Agentes):
1. Quitar el envío a Backend en **los dos sitios**: `core.py:1730-1736` y `service.py:160-170`.
   Se mantiene `registrar_turno_auditoria()` (JSONL técnico, una línea por turno).
2. `cliente_backend.py`: retirar o marcar como no usados `registrar_turno`, `sincronizar_pendientes`,
   `_guardar_registro_offline`, `formatear_registro_ctr003`, `crear_chat`, `guardar_mensaje` y
   `RUTA_REGISTROS`. Mantener `obtener_historial` (CTR-007), `obtener_consultas_*` y `login`.
3. Corregir D5: una sola variable para la URL del Backend (`BACKEND_URL`).
3b. Corregir D4b: una sola lectura de historial por sesión (marcar `_memoria_restaurada` dentro de
   `restaurar_memoria_desde_backend()`, o quitar una de las dos llamadas). Test: primer turno de un
   chat nuevo ⇒ **1** `GET /chats/{id}`, turnos siguientes ⇒ **0**. (No tocar el `historial.clear()`
   de `core.py:477`: eso es pérdida de memoria y es del Bloque 2.)
3c. Idempotencia del JSONL técnico: no escribir dos líneas con el mismo `trace_id` (test que llame
   dos veces y compruebe una sola línea).
4. Actualizar `simulador_backend.py` para que refleje las rutas **reales** del Backend (si no, los tests
   seguirán pasando contra rutas inventadas).
5. Revisar permisos/retención del JSONL (`0o700` en el directorio ya está; comprobar el fichero y que
   no guarde pregunta ni respuesta: la "lista cerrada" de `core.py:1725`).

Tests de regresión:
- Una consulta completa ⇒ **0 peticiones** a `/registros` y **exactamente 1** línea en el JSONL por `trace_id`.
- Una consulta por Backend ⇒ **1 fila** en `aplicacion.registro_consulta` (test de Backend ya existente; verificar).
- Ningún método del cliente apunta a rutas que no estén en la app FastAPI del Backend (test que
  compara las rutas del cliente con `app.routes`).

Propuesta separada para Backend/contratos (no se implementa aquí): texto de CTR-003 actualizado
diciendo "registra Backend; Agentes mantiene auditoría técnica local". → `docs/PROPUESTA_CTR003.md`.

✅ **Comprobación:** tests en verde + consulta real sin ningún 404 en el log de Agentes + fila en
`GET /consultas/mias`.

⚠️ **Coordinación:** `core.py` lo tocan también los Bloques 1 y 2. Cambiar en `core.py` solo esas
líneas y avisar en el grupo antes de abrir la PR para minimizar conflictos.

---

## Fase 2 — Salud real de Agentes (3.4)

**Importante:** Backend `/ready` solo mira el **código HTTP** (`raise_for_status`), no el cuerpo.
Por tanto `/agentes/salud` debe seguir devolviendo **503** si el proveedor LLM o A2 real no están
disponibles; el detalle va en el cuerpo, pero el código manda.

**Antes de implementar:** verificar en el entorno real que Legio (`http://localhost:4000/v1`, por el
túnel) expone `GET /v1/models` y que exige la clave (probar con y sin `Authorization`). Si no existe,
buscar otro chequeo barato que no sea una inferencia.

`/agentes/salud` debe comprobar **el proveedor configurado**, sin inferencias:
- `ollama` → lo actual (`GET {OLLAMA_URL}/models` + modelo presente).
- `legio` → `GET {LLM_BASE_URL}/models` con la clave (listar modelos, **no** `chat/completions`).
  Ojo: `cliente_cluster.py:467` hace una consulta de 10 tokens para probar; **no** usar eso en la salud.
- Respuesta con detalle: `http: ok`, `config: ok|error`, `llm: ok|unavailable`, `proveedor`,
  `recuperacion: agente2|mock`, `indice`/`modelos` (de `check_readiness()` de A2).
- Que sea rápida (< 3 s, por D7). Si `check_readiness()` es lenta, cachear el resultado unos segundos.
  Si aun así no cabe, proponer a Backend subir ese timeout (propuesta separada).

Tests: salud con proveedor Legio mockeado ok/caído, Ollama ok/caído, A2 sin índice, sin clave.

✅ **Comprobación:** con Legio configurado, `GET /ready` del Backend ⇒ `agentes: ok`; apagando el
túnel ⇒ `unavailable` (no un OK incondicional).

---

## Fase 3 — Imagen de Agentes completa (3.5)

1. Añadir a `%files` de `agentes.def`: `cliente_backend.py`, `cliente_cluster.py` (y lo que se
   necesite en tiempo de ejecución; `simulador_backend.py` solo si lo importa producción).
2. Añadir sección `%test` que importe `Agents.service`, `Agents.agente1.cliente_cluster`,
   `Agents.agente1.cliente_backend` y `Agents.Agent_2.src.services.pipeline`.
3. Comprobar que la imagen no lleva `.env*`, claves, `*.jsonl` de auditoría ni `__pycache__`.

✅ **Comprobación:** `apptainer build` pasa el `%test`; arrancar la imagen **sin** definición local
modificada.

---

## Fase 4 — Legio, A2 real y timeouts (3.6, 3.7, 3.8)

1. Inventario de variables **que el código lee de verdad** (ya hecho): `LLM_PROVIDER`, `LLM_BASE_URL`,
   `LLM_KEY`, `LLM_ROL_RAPIDO`, `LLM_ROL_POTENTE`, `LLM_TIMEOUT_S`, `OLLAMA_URL`, `OLLAMA_MODEL`,
   `OLLAMA_MODEL_REDACTOR`, `OLLAMA_TIMEOUT_S`, `OLLAMA_REASONING_EFFORT`, `USE_REAL_AGENT2`,
   `ARSOFT_SERVICE_TOKEN`, `BACKEND_URL`, `AGENT2_BACKEND_BASE_URL`, `ARSOFT_AUDIT_PATH`.
2. `start-all.sh`: exportar como `APPTAINERENV_*` las de Legio y `BACKEND_URL`, leídas de
   `.env.agentes` (fuera de git). Actualizar `.env.agentes.example` **sin valores reales**.
   La clave nunca en scripts, imágenes ni logs (revisar que no se imprima en `log`).
3. Simulador explícito: si `ARSOFT_ENV=production` y `USE_REAL_AGENT2=0`, avisar claramente en el
   arranque y en `/agentes/salud` (`recuperacion: mock`). Si `USE_REAL_AGENT2=1` y faltan modelos o
   índice ⇒ error claro, nunca caer al simulador en silencio.
3b. `start-all.sh` solo crea `arsoft-agentes` si la instancia no existe (`start-all.sh:267`): si ya
   está arrancada, las nuevas `APPTAINERENV_*` **no llegan**. Añadir reinicio explícito (opción
   `--restart-agentes`) o avisar de que la instancia ya existía con otra configuración.
4. Tabla de timeouts encadenados (Frontend > Backend `ARSOFT_AGENT_TIMEOUT_SECONDS=210` > A1 LLM +
   A2 recuperación). Que cada nivel sea menor que el de arriba para que el error llegue como
   `tiempo_agotado` y no como corte del cliente. **No subir todos a ciegas.**

✅ **Comprobación:** `start-all.sh` con `.env.agentes` de Legio y `USE_REAL_AGENT2=1` ⇒ consulta CMP-08
llega a Legio y a A2 real (mirar log: proveedor, modelos, índice `v20261201-153904`).

---

## Fase 5 — Windows/WSL y usuarios de desarrollo (3.9, 3.10)

1. Comprobación al inicio de los scripts: si el propio script o `database-url.sh` contiene `\r`,
   abortar con mensaje y el comando para arreglarlo (`git add --renormalize .` / `dos2unix`).
2. Documentar en `GUIA_INSTALACION_WINDOWS.md`: el túnel SSH a Legio se abre **desde Ubuntu (WSL)**,
   no desde Windows.
3. Documentar el arranque manual del Backend con `python -m app.usuarios_prueba --desarrollo`, y
   verificar que no se ejecuta con `ARSOFT_ENV=production`.
4. Revisar que los servicios escuchan en `127.0.0.1` y que los `.env` se crean con permisos `600`.

✅ **Comprobación:** instalación limpia en WSL siguiendo solo la guía, sin editar archivos versionados.

---

## Fase 6 — Validación final del bloque y PR

1. Repetir la Fase 0 y comparar: tests (mismos o más passed), 0 × 404, `/ready` ok, imagen completa.
2. Prueba real por la API del Backend: login → consulta CMP-08 → `GET /consultas/mias` (1 registro)
   → `GET /ready`. **No aceptar HTTP 200 si el cuerpo trae `estado: error`.**
3. `git fetch && git merge origin/fixes` y repetir los tests.
4. PR `fixes-bloque3 → fixes` con: cambios, tests añadidos, evidencias antes/después y las
   propuestas separadas para Backend (`PROPUESTA_CTR003.md`, timeout de `/ready` si hace falta).

---

## Dependencias con otros bloques

- **Bloque 1 / 2:** tocan `core.py`. Nuestro cambio allí es pequeño (quitar el envío CTR-003);
  avisar y mergear pronto para reducir conflictos.
- **Bloque 2 (memoria):** usa `obtener_historial` (`GET /chats/{id}`); **no se elimina**.
- **Bloque 4:** reutilizará nuestros tests de rutas reales y de salud; avisar cuando estén.
