# Bloque 3 — Línea base (antes de los cambios)

Rama `fixes-bloque3` en `af2283a` (igual que `origin/main` y `origin/fixes`). Windows 11, Python 3.12.7 (`.venv`).

## Tests

Comando: `pytest Test/test_Agents Test/test_Backend Test/test_Integracion -q -p no:cacheprovider`

| Entorno | Resultado | Fichero |
|---|---|---|
| Sin variables LLM | 1 failed, 195 passed, 80 skipped, 94 subtests | `tests_antes.txt` |
| Con `LLM_PROVIDER=legio`, `LLM_BASE_URL`, `LLM_KEY` ficticios | 4 failed, 192 passed, 80 skipped | `tests_antes_con_env_legio.txt` |

- El fallo sin variables (`test_usuarios_historial_registro.py::SinBaseDeDatos::test_limite_de_intentos_purga_y_tiene_tope`, 51 > 50) es de **Backend** y ya existía: no lo toca este bloque.
- Los 3 fallos extra con variables de Legio son la incidencia 4.1 (tests dependientes del entorno) → **Bloque 4**.
- Los 80 skipped son tests que requieren PostgreSQL o modelos reales.

## Imagen de Agentes construida (`~/arsoft-images/agentes.sif`, 24-nov)

`/opt/arsoft/Agents/agente1/` solo contiene `__init__.py` y `core.py` → faltan `cliente_backend.py` y `cliente_cluster.py` (D8 confirmado). Ver `imagen_agentes_antes.txt`.

## Pendiente de reproducir en real (Fase 6, requiere túnel a Legio)

- Dos HTTP 404 a `POST /registros` con el mismo `trace_id` en el log de Agentes.
- `GET /ready` del Backend → `agentes: unavailable` con proveedor Legio.
