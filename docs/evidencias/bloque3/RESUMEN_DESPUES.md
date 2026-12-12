# Bloque 3 — Resultado (después de los cambios)

Rama `fixes-bloque3`, 6 commits sobre `fixes` (`af2283a`). Mismo equipo y entorno que la línea base.

## Tests

| Entorno | Antes | Después |
|---|---|---|
| Sin variables LLM | 1 failed (Backend, inestable por tiempos), 195 passed, 80 skipped | **0 failed, 208 passed**, 80 skipped |
| Con variables de Legio ficticias | 4 failed, 192 passed | 4 failed (**los mismos**), 204 passed |

- Se quitan 18 tests que probaban métodos eliminados (envío a `POST /registros`, `POST /chats`, `POST /chats/{id}/mensajes`) y se añaden 30: 11 en `test_cliente_backend.py` reescrito y 19 en `test_bloque3_integracion.py`.
- Los 4 fallos con variables de Legio son la incidencia 4.1 (tests que dependen del entorno) y corresponden al **Bloque 4**; son idénticos antes y después.
- Ficheros: `tests_despues.txt`, `tests_despues_con_env_legio.txt`.

## Regresiones que reproducían los fallos (rojas antes, verdes después)

| Test | Antes |
|---|---|
| `RegistroUnicoCTR003::test_service_no_envia_registros_al_backend` | **2 POST `/registros` con el mismo `trace_id`** (los dos 404 del log); uno incluía la pregunta del usuario |
| `RegistroUnicoCTR003::test_core_no_envia_registros_al_backend` | 1 POST `/registros` desde `core.py` |
| `AuditoriaIdempotente::test_mismo_trace_id_se_escribe_una_vez` | 2 líneas JSONL con el mismo `trace_id` |
| `HistorialUnaVez::test_chat_nuevo_lee_historial_una_sola_vez` | 2 × `GET /chats/{id}` en el primer turno |
| `RutasRealesDelBackend::test_cliente_solo_usa_rutas_expuestas_por_backend` | el cliente tenía 4 métodos hacia rutas inexistentes |
| `SaludAgentes::test_legio_configurado_no_consulta_ollama` | `/agentes/salud` consultaba Ollama con Legio configurado |
| `PresupuestoTemporal::test_legio_usa_llm_timeout_s` | con Legio se ignoraba `LLM_TIMEOUT_S` |

## Imagen de Agentes

- `%files` incluye `cliente_cluster.py` y `cliente_backend.py`; del Agente 2 solo `src/`, `fixtures/` y `requirements.txt`.
- `%test` comprueba las importaciones y que no haya `.env`, claves ni `*.jsonl`. Verificado copiando exactamente los `%files` y ejecutando el `%test`: pasa, y **falla si falta `cliente_cluster.py`** (el caso de la imagen del 24-nov).
- Con `--cleanenv`, el contenedor ve el `$HOME` de Ubuntu (comprobado con la imagen existente), así que `~/.config/llm-gvis/api_key` sirve como alternativa a `LLM_KEY`.

## Scripts

- `start-all.sh` y `start-local.sh`: `bash -n` correcto. La detección de CRLF se ha probado en Ubuntu: avisa si `database-url.sh` o el propio script tienen CRLF, y no molesta con LF.
- El bucle que pasa variables a Agentes se ha probado con `set -eo pipefail`: las vacías no se exportan y al final se limpian todas. El aviso de presupuesto salta con 180 s y no con 150 s (para `ARSOFT_AGENT_TIMEOUT_SECONDS=210`).

## Pendiente de validar en real (necesita túnel a Legio, índice activo y reconstruir la imagen)

1. `bash apptainer/build-all.sh agentes` → el `%test` nuevo pasa en Apptainer.
2. Con `LLM_PROVIDER=legio` y `USE_REAL_AGENT2=1`: `start-all.sh` muestra `proveedor: legio`, `llm: operativo`, `agente2: ok`, `indice: v20261201-153904`.
3. **Confirmar qué devuelve Legio en `GET /v1/models`** (200 con `rapido`/`potente`, o 404). Si da 200 pero con otros nombres de modelo, la salud diría `modelo_no_encontrado`: habría que ajustar `LLM_ROL_RAPIDO` y `LLM_ROL_POTENTE`.
4. Login → consulta CMP-08 por `POST /consulta` → **ningún 404 a `/registros`** en el log de Agentes → `GET /consultas/mias` devuelve **1** fila con ese `trace_id` → una sola línea en `~/arsoft-state/agents/state/agente1_registros.jsonl`.
5. `GET /ready` del Backend → `agentes: ok`. Cerrar el túnel → `agentes: unavailable`.
6. Cambiar una variable en `agentes.env` y volver a lanzar `start-all.sh` → reinicia Agentes.

## Integración con los otros bloques (comprobado en una copia temporal, sin tocar ramas)

- `fixes-bloque1` se fusiona con `fixes-bloque3` **sin conflictos**. Dos tests de `test_bloque1_ctr004.py` fallan, pero **fallan igual en `fixes-bloque1` sola**: no los causa la fusión.
- `fixes-bloque2` choca en `core.py` en **un solo punto trivial**: los dos marcan `_memoria_restaurada = True` en `restaurar_memoria_desde_backend()` con distinto comentario. Vale cualquiera de las dos versiones.
- `fixes-bloque1` y `fixes-bloque2` **chocan entre sí** en 8 puntos de `core.py` (aclaraciones de versión y códigos de error del LLM). Eso no es del Bloque 3.
