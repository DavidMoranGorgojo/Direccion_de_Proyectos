# Backend — Asistente conversacional RAG (ThermoDrive HTM-240)

Estructura según el diseño «Arquitectura del backend» (§7.3). PostgreSQL + pgvector, el Backend y Agentes se ejecutan con Apptainer; la lógica RAG vive en Agentes (opción B). El Backend recibe las consultas de Frontend, las reenvía a Agentes, guarda el historial y el registro, y ofrece a Agentes las búsquedas sobre pgvector.

| Carpeta | Contenido |
|---|---|
| `api/` | FastAPI: pasarela hacia Agentes, login, historial, registro, valoración, incidencias, métricas, usuarios, documentos, procedimientos, búsquedas para Agentes y la interfaz web (`api/app/web_client.html`). |
| `db/init/` | `01_conocimiento.sql`: esquema único e idempotente para `conocimiento` y `aplicacion`, con embeddings `vector(1024)`. |
| `ingesta/` | PDF → fragmentos con metadatos y embeddings bge-m3 → pgvector. Ver [`ingesta/README.md`](ingesta/README.md). |
| `apptainer/` | Definiciones de las imágenes `postgres.def`, `backend.def` e `ingesta.def`. |
| `scripts/` | `bench_carga_rag.py`: pruebas de carga de las búsquedas. |

Los PDF de ARSOFT (`data/manuales`), las credenciales y las salidas de la ingesta no se versionan.

## Arranque

El único camino de arranque es Apptainer, en Ubuntu o WSL2. Desde la raíz del repositorio:

```bash
bash apptainer/start-all.sh
```

Qué hace, en orden:

1. En el primer uso genera `~/.config/arsoft/local.env` (Backend y PostgreSQL) y `~/.config/arsoft/agentes.env` (Agentes) con permisos privados y secretos aleatorios. En los siguientes arranques los reutiliza.
2. Construye las imágenes SIF que falten en `~/arsoft-images` (`postgres`, `backend`, `ingesta`, `agentes` y `frontend`).
3. Arranca PostgreSQL + pgvector (instancia `arsoft-db`) y aplica `db/init/01_conocimiento.sql`. Es idempotente, así que también actualiza las bases ya creadas. Después comprueba que existen las tablas y que `embedding` es `vector(1024)`.
4. Arranca el Backend (instancia `arsoft-api`) y espera a `/health`.
5. Ejecuta la ingesta si hay PDF nuevos en `data/manuales` (o en `ARSOFT_MANUALES_DIR`).
6. Crea los usuarios de prueba, salvo con `ARSOFT_SEED_DEV_USERS=0`.
7. Arranca Agentes (instancia `arsoft-agentes`), comprueba login e historial y abre el Frontend PySide6 conectado al Backend.

Al cerrar la ventana o pulsar Ctrl+C se detienen las instancias que arrancó el propio comando. La base de datos, las imágenes y las cachés de modelos se conservan en `~/arsoft-state` y `~/arsoft-images`.

| Servicio | Dirección | Instancia |
|---|---|---|
| Backend (API y cliente web) | `http://127.0.0.1:8000` (`/docs` muestra las rutas) | `arsoft-api` |
| Agentes | `http://127.0.0.1:8001` | `arsoft-agentes` |
| PostgreSQL + pgvector | `127.0.0.1:5432` | `arsoft-db` |

Todo escucha solo en `127.0.0.1`. Para acceder desde otra máquina se usa un túnel o un proxy autorizado.

Arranque por partes:
- `bash apptainer/start-local.sh`: solo PostgreSQL y Backend. Lee `apptainer/.env.local` o el archivo que indique `ARSOFT_LOCAL_ENV`.
- `bash apptainer/stop-local.sh`: detiene las instancias.

Ollama, la ingesta, el Frontend y la ejecución en Slurm se explican en [`apptainer/README.md`](../apptainer/README.md).

> **Bases ya creadas.** `start-local.sh` reaplica `01_conocimiento.sql` en cada arranque, así que las tablas nuevas, como `aplicacion.valoracion`, se crean solas. Si se arranca PostgreSQL de otra forma, hay que ejecutar una vez `psql "$DATABASE_URL" -f Backend/db/init/01_conocimiento.sql` (es idempotente).

## Variables de entorno

### Backend (`local.env`)

`start-local.sh` carga `local.env` y arranca el Backend con `--cleanenv`. Por eso al contenedor solo le llegan las variables de esta tabla. Las marcadas como opcionales se pasan únicamente si `local.env` les da un valor; si no, se usa el valor por defecto. Se leen **solo de `local.env`**: si están exportadas en el shell del host, `start-local.sh` las descarta.

| Variable | Por defecto | Para qué sirve |
|---|---|---|
| `POSTGRES_USER`, `POSTGRES_DB`, `POSTGRES_PASSWORD` | `arsoft`, `arsoft`, generada | Credenciales de PostgreSQL. `database-url.sh` construye con ellas `DATABASE_URL` (`postgresql://…@127.0.0.1:5432/…`), que es lo que lee el Backend. |
| `ARSOFT_SERVICE_TOKEN` | generado (**obligatorio**) | Token de servicio entre Backend y Agentes: `/consulta` → Agentes, `/conocimiento/*`, `/catalogos/*` y CTR-007. Tiene que ser el mismo en `local.env` y en `agentes.env`. |
| `ARSOFT_JWT_SECRET` | aleatoria (la genera `start-all.sh`) | Clave con la que se firman las sesiones de login. `start-all.sh` genera una aleatoria y la guarda en `local.env`. Solo si se deja vacía (por ejemplo, con `start-local.sh` y un `local.env` propio) se deriva de `ARSOFT_SERVICE_TOKEN`. Cambiarla cierra las sesiones de todos. Rotar el token de servicio no las cierra, salvo que la clave esté vacía. |
| `ARSOFT_SESSION_MINUTES` | `480` (opcional) | Duración de la sesión (el JWT) en minutos. Un valor no numérico o menor que 1 usa 480. |
| `AGENTES_URL` | `http://127.0.0.1:8001` | Dirección del servicio de Agentes. |
| `ARSOFT_AGENT_TIMEOUT_SECONDS` | `210` con `start-all.sh`; `25` con `start-local.sh` directo o si el Backend arranca sin la variable | Tiempo máximo de espera de una respuesta de Agentes. Al vencer, `/consulta` devuelve `tiempo_agotado`. |
| `ARSOFT_CONSULTAS_POR_MINUTO` | `20` (opcional) | Consultas por usuario en 60 s antes de responder 429 `demasiadas_consultas`. |
| `ARSOFT_VALORACIONES_POR_MINUTO` | `60` (opcional) | Valoraciones por usuario en 60 s antes de responder 429 `demasiadas_valoraciones`. |
| `BUSQUEDA_K_MAX` | `200` (opcional) | `k` máximo de la búsqueda **vectorial** (`/conocimiento/vectorial`). Un valor no numérico o menor que 1 usa 200. La léxica tiene su propio tope fijo de 200 (`K_MAXIMO` en `api/app/busqueda.py`), que esta variable no cambia. |
| `FORWARDED_ALLOW_IPS` | `127.0.0.1` (opcional) | IPs desde las que uvicorn acepta `X-Forwarded-For`. El Backend escucha en `127.0.0.1`, así que a un proxy solo se llega desde la propia máquina o por un túnel, y uvicorn ve la IP de esa conexión. Esa es la IP que hay que poner, sin quitar `127.0.0.1`. Nunca `*`: cualquiera que entre por el túnel podría falsear su IP y saltarse el límite de login. |
| `ARSOFT_SEED_DEV_USERS` | `1` | `start-all.sh` crea los usuarios de prueba. Con `0` no los crea; en producción siempre `0`. |
| `ARSOFT_INGESTA` | `auto` | `auto`: indexa si los PDF cambiaron o no hay índice activo · `siempre` · `nunca`. |
| `ARSOFT_MANUALES_DIR` | `data/manuales` | Carpeta de los PDF que indexa la ingesta. |

Variables de los scripts, no del contenedor:
- `ARSOFT_CONFIG_DIR`: `~/.config/arsoft`.
- `ARSOFT_LOCAL_ENV`: `~/.config/arsoft/local.env` con `start-all.sh`, y `apptainer/.env.local` con `start-local.sh` directo.
- `ARSOFT_AGENTS_ENV`: `~/.config/arsoft/agentes.env`.
- `ARSOFT_IMAGES_DIR`: `~/arsoft-images`.
- `ARSOFT_STATE_DIR`: `~/arsoft-state`.
- `ARSOFT_APPTAINER_GPU=1`: arranca Agentes con GPU.

### Agentes (`agentes.env`)

`ARSOFT_SERVICE_TOKEN` (el mismo que en Backend), `OLLAMA_URL` (`http://127.0.0.1:11434/v1`; en WSL, una dirección del host Windows accesible desde Ubuntu), `OLLAMA_MODEL` (`qwen2.5:14b`), `OLLAMA_TIMEOUT_S` (`180`), `OLLAMA_REASONING_EFFORT` (`none`), `USE_REAL_AGENT2` (`0` = simulador de recuperación; `1` = Agente 2 real, que necesita un índice activo y los modelos), `AGENT2_BACKEND_BASE_URL` (`http://127.0.0.1:8000`) y `ARSOFT_ENV` (`production`). La caché de modelos está fijada en `/models/huggingface` por `Agents/apptainer/agentes.def`, y `start-all.sh` la monta desde `~/arsoft-state/agents`; cambiar `HF_HOME` en `agentes.env` no tiene efecto. Detalles en [`apptainer/README.md`](../apptainer/README.md).

### Ingesta

`DATABASE_URL`, `EMBEDDING_MODEL` (`BAAI/bge-m3`), `EMBEDDING_PREFIX` (`passage: `), `MAX_TOKENS_CHUNK` (`500`), `INGESTA_ENTRADA` y `INGESTA_SALIDA`. Ver [`ingesta/README.md`](ingesta/README.md).

> Con Apptainer (`run-ingesta.sh` o `start-all.sh`) la imagen se ejecuta con `--cleanenv` y **solo recibe `DATABASE_URL`**. Las rutas están fijadas en `ingesta.def` (`/data/manuales` y `/data/salida`), y `EMBEDDING_MODEL`, `EMBEDDING_PREFIX` y `MAX_TOKENS_CHUNK` usan sus valores por defecto. Esas tres solo se pueden cambiar ejecutando la ingesta con Python en el host. Además, cambiarlas obliga a reindexar en una versión nueva, porque Agentes tiene que consultar con el mismo modelo y el prefijo simétrico (`query:`).

## Rutas definitivas

Los errores de las rutas de usuario tienen el formato `{"codigo_error", "mensaje"}`. **Excepción, CTR-002:** las rutas de Agentes (`/conocimiento/*` y `/catalogos/*`) usan `{"codigo", "mensaje"}` (en `peticion_invalida`, también `errores`), como fija ese contrato. También usa `codigo` el 503 `indice_no_disponible` que da la API cuando falla PostgreSQL en una ruta que no lo trata por su cuenta. Hay tres tipos de acceso: **sesión** (`Authorization: Bearer <token>` de `/auth/login`), **servicio** (`Authorization: Bearer <ARSOFT_SERVICE_TOKEN>`, solo entre Backend y Agentes) y **libre**.

| Método y ruta | Quién la usa | Acceso | Contrato |
|---|---|---|---|
| `GET /` | Navegador (cliente web adaptable a móvil) | libre | — |
| `GET /health` | Arranque y Frontend | libre | — |
| `GET /ready` | Operación: comprueba PostgreSQL y Agentes | libre | — |
| `POST /auth/login` | Frontend | libre | CTR-005 |
| `GET /auth/me` | Frontend | sesión | CTR-005 |
| `POST /consulta` | Frontend | sesión | CTR-001 |
| `POST /valoracion` | Frontend | sesión | CTR-001 |
| `GET /chats` | Frontend | sesión | CTR-006 |
| `GET` · `PATCH` · `DELETE /chats/{conversacion_id}` | Frontend | sesión (solo los chats propios) | CTR-006 |
| `GET /chats/{conversacion_id}?limit=N` | Agentes | servicio (solo lectura) | CTR-007 |
| `GET /consultas/mias` | Usuario | sesión | CTR-003 |
| `GET /consultas` | Administrador | sesión con rol `admin` | CTR-003 |
| `GET /documentos/{codigo}?obsoleto&version` | Frontend (visor de fuentes) | sesión | CTR-008 |
| `GET /procedimientos` · `GET /procedimientos/{codigo}` | Frontend (modo guiado) | sesión | CTR-008 |
| `POST` · `GET /incidencias`, `GET /incidencias/referencias` | Frontend | sesión | CTR-008 |
| `GET` · `PATCH /incidencias/{id}` | Frontend | sesión (las que lleva; `admin`, todas) | CTR-008 |
| `GET /metricas?desde&hasta` | Frontend | sesión con rol `admin` | CTR-008 |
| `GET` · `POST /usuarios`, `POST /usuarios/{id}/baja` | Frontend | sesión con rol `admin` | CTR-008 |
| `GET /conocimiento/info` | Agentes | servicio | CTR-002 |
| `POST /conocimiento/vectorial` | Agentes | servicio | CTR-002 |
| `POST /conocimiento/lexica` | Agentes | servicio | CTR-002 |
| `GET /conocimiento/chunks/{chunk_id}?vecinos=0\|1` | Agentes | servicio | CTR-002 |
| `GET /catalogos/{codigos\|terminos\|vehiculos\|componentes}` | Agentes | servicio | CTR-002 |

Rutas de Agentes que llama el Backend, con el token de servicio:
- `POST {AGENTES_URL}/agentes/consulta`: reenvío de cada consulta.
- `DELETE {AGENTES_URL}/agentes/conversaciones/{id}`: al borrar un chat o tras un tiempo agotado.
- `GET {AGENTES_URL}/agentes/salud`: desde `/ready`.

## Login, historial, registro y valoración (CTR-005, CTR-006, CTR-003 y CTR-001)

Código en `api/app/sesiones.py`, `historial.py`, `registro.py`, `valoracion.py` y `limite_consultas.py`. Las tablas están en el esquema `aplicacion` de `db/init/01_conocimiento.sql`.

**Usuarios de prueba.**

> ⚠️ **Nunca en producción.** Las contraseñas de abajo son públicas y `admin` puede leer todo el registro de consultas. `start-all.sh` los crea salvo con `ARSOFT_SEED_DEV_USERS=0`. A mano, el script se niega a ejecutarse sin `--desarrollo`. En producción los usuarios se crean con contraseñas propias.

```bash
apptainer exec instance://arsoft-api python -m app.usuarios_prueba --desarrollo
```

| Usuario  | Contraseña | Rol     | Nota                          |
|----------|------------|---------|-------------------------------|
| admin    | admin123   | admin   | puede ver todo el registro    |
| usuario1 | usuario123 | usuario |                               |
| usuario2 | usuario123 | usuario | para probar el aislamiento    |
| inactivo | usuario123 | usuario | desactivado, el login falla   |

**Sesión.** `POST /auth/login` devuelve un `token` (JWT) que Frontend envía como `Authorization: Bearer`. Se firma con `ARSOFT_JWT_SECRET`, que `start-all.sh` genera aleatoria en `local.env`, o con una clave derivada de `ARSOFT_SERVICE_TOKEN` si se deja vacía. Exige `exp` y `sub`, y dura `ARSOFT_SESSION_MINUTES` (480 por defecto).

- **Una sesión no se puede revocar antes de que caduque**: no hay lista de sesiones ni cierre de sesión en el servidor. Desactivar el usuario (`activo = false`) sí la corta, porque se comprueba en cada petición (403). Cambiar `ARSOFT_JWT_SECRET` cierra las sesiones de todos.
- **Límite de intentos de login** (en memoria): 5 fallos en 5 minutos por usuario e IP, y 20 por IP con cualquier usuario. Guarda como mucho 10.000 claves y purga las caducadas. La IP es la que ve uvicorn. Detrás de un proxy, uvicorn solo usa `X-Forwarded-For` si la conexión llega desde una IP de `FORWARDED_ALLOW_IPS` (por defecto `127.0.0.1`, que ya cubre un proxy en la misma máquina). Con varias réplicas, el límite habría que llevarlo a la base.

**Detalle de las rutas de usuario.**

- **CTR-005** `POST /auth/login` `{"usuario", "contrasena"}`
  - 200 `{"estado": "autenticado", "mensaje", "usuario": {"id", "nombre_usuario", "nombre", "rol"}, "token", "token_type", "expires_in"}`
  - 401 `credenciales_invalidas` · 422 `datos_incompletos` · 429 `demasiados_intentos` · 503 `servicio_no_disponible`. Llevan además `"estado": "no_autenticado"`, como espera Frontend.
  - `GET /auth/me`: usuario de la sesión.
- **CTR-001** `POST /consulta` `{"conversacion_id", "pregunta"}` reenvía la pregunta a `POST {AGENTES_URL}/agentes/consulta` y devuelve la respuesta de Agentes con el `conversacion_id` (`{"trace_id", "estado", "texto", "fuentes", "codigo_error", "conversacion_id"}`).
  - El primer mensaje va con `conversacion_id` vacío y Backend lo genera. Antes de llamar a Agentes reserva el chat de forma atómica (`INSERT … ON CONFLICT … WHERE usuario_id`).
  - Errores HTTP del propio Backend: 401 `sesion_caducada` · 403 `acceso_denegado` (usuario desactivado) · 404 `conversacion_no_encontrada` (chat de otro usuario; no se reenvía a Agentes) · 429 `demasiadas_consultas` (lleva `Retry-After`) · 500 `error_interno` (sin detalles; van al log).
  - Los fallos de Agentes (caído, token rechazado o tiempo agotado) llegan como HTTP 200 con `estado: "error"` y `codigo_error` (`servicio_no_disponible`, `tiempo_agotado`). Las respuestas inválidas, o las fuentes sin documento, sección y página positiva, se convierten en `error_verificacion` sin mostrar texto no verificado.
  - Cada turno se guarda en el historial y en el registro. Si la base falla al guardar, la respuesta se entrega igual. El acceso a PostgreSQL va en un hilo aparte (`run_in_threadpool`) para no bloquear el event loop.
- **CTR-001** `POST /valoracion` `{"trace_id", "util", "motivo"?}` guarda si una respuesta fue útil. `util` tiene que ser `true` o `false`; no se admiten `1`, `"true"` ni `null`. `motivo` es opcional (hasta 1000 caracteres) y solo se guarda en un voto negativo, junto con una copia de la respuesta. El Frontend deja votar una sola vez.
  - 200 `{"trace_id", "util"}`. Hay una valoración por usuario y respuesta: valorar otra vez actualiza `util` y `actualizado_en`.
  - Solo se valoran respuestas propias con estado `respuesta` que consten en el registro. Si no es así, devuelve 404 `respuesta_no_encontrada`, sin revelar si existe.
  - 401 · 403 · 422 `entrada_invalida` · 429 `demasiadas_valoraciones` (no gasta el cupo de consultas) · 500 · 503 `servicio_no_disponible`.
- **CTR-006** `GET /chats?limit&offset` → `{"chats": [{"conversacion_id", "titulo", "created_at", "updated_at", "mensajes": [{"message_id", "trace_id", "role", "contenido", "estado", "codigo_error", "timestamp", "fuentes"}]}], "total"}`.
  - También `GET`, `PATCH {"titulo"}` y `DELETE /chats/{conversacion_id}`. Al borrar se pide a Agentes que olvide la conversación.
  - Cada usuario solo ve los suyos; un chat ajeno da 404.
- **CTR-007** Agentes lee una conversación con el token de servicio en `GET /chats/{conversacion_id}?limit=N` (los N últimos mensajes, en orden). Lo usa `Agents/agente1/cliente_backend.py` (`obtener_historial`). Con el token de servicio solo se lee: no se lista, no se modifica, no se borra y no vale como sesión en `/consulta`.
- **CTR-003** `GET /consultas/mias` y `GET /consultas` (solo admin; filtros `usuario_id`, `tipo`, `estado`, `desde` y `hasta`). Guarda el `trace_id`, la pregunta, el estado, el código de error, los `chunk_id` citados, la latencia y, con el clúster, los tokens de entrada y salida de cada rol (`tokens_rapido_*` y `tokens_potente_*`; nulos si no se midieron). Llegan de Agentes en `uso_llm`, que no se devuelve al cliente.
- **CTR-002** Las búsquedas para Agentes (`/conocimiento/*` y `/catalogos/*`) exigen el token de servicio. La vectorial espera vectores de bge-m3 de 1024 dimensiones calculados con el prefijo `query:` (la indexación usa `passage:`).

## Funciones complementarias (CTR-008)

Los errores siguen el formato `{"codigo_error", "mensaje"}`.

- **Documentos** (`api/app/documentos.py`): sirve los PDF de `ARSOFT_MANUALES_DIR`, montado en solo lectura. El cliente da el código del documento, nunca una ruta. 404 `documento_no_disponible`.
- **Procedimientos** (`procedimientos.py`): reconstruye los PRC vigentes desde el índice activo, con el texto literal y sin modelo de lenguaje. Si falta una sección de seguridad o un paso responde 503 `procedimiento_incompleto`.
- **Incidencias** (`incidencias.py`): `POST` escala un chat propio y copia la conversación (borrar el chat no borra la incidencia; como mucho una sin resolver por chat). Para resolverla hacen falta causa y solución, y la resuelve quien la lleva. Ver [`docs/INCIDENCIAS.md`](../docs/INCIDENCIAS.md).
- **Métricas** (`metricas.py`): agregados del registro y de las valoraciones, incluidos `tokens` y `negativas` (sin el nombre de quien votó). Los días son los de `ARSOFT_ZONA_HORARIA` (`Europe/Madrid` por defecto); `start-local.sh` no pasa esa variable al contenedor. Ver [`docs/PANEL_METRICAS.md`](../docs/PANEL_METRICAS.md).
- **Usuarios** (`usuarios.py`): alta (contraseña de 8 caracteres como mínimo) y baja. La baja desactiva la cuenta, no borra nada y no se puede deshacer desde la aplicación. Nadie puede darse de baja a sí mismo y, con incidencias sin resolver, hay que indicar `reasignar_a`.

Las tablas y columnas nuevas (`aplicacion.incidencia`, `aplicacion.valoracion` y los tokens de `registro_consulta`) están en `db/init/01_conocimiento.sql`, que `start-local.sh` reaplica en cada arranque.

## Pruebas

- `Test/test_Backend/test_usuarios_historial_registro.py`: login, historial, CTR-007, registro y errores.
- `Test/test_Backend/test_valoracion.py`: `POST /valoracion`.
- `test_documentos.py`, `test_procedimientos.py`, `test_incidencias.py`, `test_metricas.py`, `test_uso_tokens.py` y `test_usuarios_admin.py` (en `Test/test_Backend/`): las funciones del apartado anterior.
- `Test/test_Backend/test_contrato_ctr002_real.py`: CTR-002 contra el Backend real (arrancado con `start-all.sh` y con el índice cargado). Solo usa la biblioteca estándar: `python3 -m unittest Test.test_Backend.test_contrato_ctr002_real -v`. Se omite si el Backend no responde.
- `Test/test_Backend/test_integracion_agentes.py`: de principio a fin, con el Backend, el servicio real de Agentes y el cliente real de Frontend. Solo se sustituyen el LLM y los modelos bge-m3 y reranker. Con el Agente 2 real comprueba además la pregunta trampa. Necesita PySide6.
- `apptainer/probar-servidor-real.sh`: comprueba un servidor ya desplegado (`ARSOFT_API_URL=… bash apptainer/probar-servidor-real.sh [usuario] [contraseña]`).

Las de base de datos necesitan un PostgreSQL de pruebas vacío **con pgvector**. Las de `Backend/api/tests` se lanzan desde su carpeta, por el `pytest.ini` de la raíz:

```bash
ARSOFT_TEST_DATABASE_URL=postgresql://... PYTHONPATH=.:shared python -m pytest Test/test_Backend
cd Backend/api && PYTHONPATH=.:../../shared python -m pytest -c pyproject.toml
```
