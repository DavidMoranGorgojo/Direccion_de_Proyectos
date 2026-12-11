# Contexto de trabajo: rama `mejoras-agentes` (cierre del 10-12-2026)

Documento de traspaso para continuar en una sesión nueva de Claude Code.

## 0. Antes de hacer nada

- **Consulta el grafo de graphify** (`graphify-out/GRAPH_REPORT.md`, o `graphify query "..."`). Tras cambiar código: `graphify update .`
- **Usa el conector de Google Drive** para especificaciones, contratos, diseño y seguimientos (apartado 10). No des por supuesto un requisito sin comprobarlo.
- Lee la memoria persistente (`MEMORY.md`).
- Responder en español.

**Reglas:** no subir a GitHub, abrir PR, fusionar ni borrar ramas remotas sin que se pida. Integrar con merge, no rebase. Los PR del equipo van a la rama `fixes`. La clave de Legio no se pide en el chat: se escribe en la terminal. Los programas que no hayas arrancado tú (p. ej. los Docker `crixol`) no se paran: se le pide al usuario.

## 1. La aplicación

ARSOFT / «Mr Bot»: asistente RAG para técnicos de taller sobre el sistema térmico **ThermoDrive HTM-240** (corpus ficticio de 33 PDF, versiones de vehículo V1.0, V1.1 y V2.0).

```
Frontend (PySide6) → Backend FastAPI :8000 → Agentes FastAPI :8001
                           │                    ├─ Agente 1: clasifica, redacta y verifica
                     PostgreSQL+pgvector :5432  └─ Agente 2: BGE-M3 + reranker
LLM: clúster Legio (alias «rapido» y «potente») por túnel SSH en localhost:4000
Ejecución: Apptainer en WSL Ubuntu-24.04 (la distro «Ubuntu» NO tiene Apptainer). GPU RTX 4070.
```

**Objetivo pedido:** un RAG de verdad: que use el clúster, sea preciso y fiable, sin alucinaciones, redacte bien, tarde poco, **generalice a preguntas nuevas** (sin sobreajustar a las de prueba) y **siga una conversación** (seguimientos y cambios de tema).

**Especificaciones relevantes:** Backend→Agentes 25 s (RF-BE-02) · 10 s por llamada LLM (RNF-REN-01) · búsqueda <1 s (RNF-PERF-01) · ≥80 % en 40 preguntas de control (RNF-CAL-01) · ≥90 % en preguntas trampa de versión (RNF-CAL-02) · cero alucinaciones. La instalación actual permite hasta 210 s.

## 2. Estado al cerrar el 10-12

Todo está integrado en `mejoras-agentes`, subida a GitHub. No hay PR de esta rama y no se ha fusionado nada en GitHub.

- Contiene: mejoras del agente, las seis funcionalidades, la PR #76 y lo necesario de la #79 (#78 y #80 ya estaban dentro).
- No quedan PR abiertas.
- Los worktrees se eliminaron. Las ramas `feat/*` quedan solo en local y ya están contenidas: se pueden borrar.
- `graphify-out/` no está versionado.

## 3. Siguiente sesión (11-12)

1. Arrancar la aplicación completa (apartado 9). **Comprobar que las imágenes de Apptainer se reconstruyen:** el visor
   añade `pymupdf` y cambian `backend.def` y `frontend.def`. No se ha probado todavía.
2. Repasar a ojo las seis funciones con los usuarios de prueba (`Backend/api/app/usuarios_prueba.py`).
3. Probar la voz (micrófono): no se ha probado.
4. Si va bien, decidir la PR hacia `fixes` (los PR del equipo van a esa rama).

## 4. Las seis funcionalidades

| Función | Quién | Notas |
|---|---|---|
| Distintivo de criticidad | todos | Determinista, en el Frontend (`docs/CRITICIDAD.md`). Sin distintivo no significa que no sea urgente. |
| Vehículo simulado | todos | 8 escenarios; envía el caso al chat. |
| Visor de fuentes | todos | PDF con las frases subrayadas; `GET /documentos/{codigo}`. |
| Modo guiado y parte | todos | Procedimientos PRC con texto literal; `GET /procedimientos`. |
| Escalado e incidencias | todos | Tabla `aplicacion.incidencia`. La resuelve su autor; el admin solo si ese usuario se borró. |
| Panel de métricas | solo admin | `GET /metricas`. |

Probadas el 10-12 en la aplicación real manejada por script (contra una copia de la base, ya borrada), no a mano.

## 5. Pruebas

- Batería con base de datos sobre la rama unificada: **1623 pasan, 0 fallan** (48 omitidos). API: 19 pasan, 11 omitidos.
- Intermitente: `test_limite_de_intentos_purga_y_tiene_tope` (1 de 8). Parece que `sesiones._anotar_fallo` puede guardar
  una entrada más que `MAX_CLAVES`; es código de la aplicación y no se ha tocado (pendiente de decidir).

## 6. El agente

**Última medición (v21):** CJ-02 36/36, ninguna mal, mediana 4,9 s, máximo 10,1 s; situaciones de seguridad correctas.
Anteriores: inicial 8/36 (~33 s), v13 35/36, v16 36/36.

- Grupo reservado (v16): 19/21 turnos. Sus respuestas ya se han leído, así que como prueba limpia vale menos.
- Cautelas: las 40 de CJ-02 se usaron para ajustar, el corrector es propio y hay variación entre pasadas. No se puede
  garantizar cero alucinaciones.

Hecho el 10-12: segunda opinión del modelo potente en el verificador; huecos del verificador cerrados (órdenes pegadas
a «no indicado», dispensas sin apoyo, páginas como cifras); con tres testigos se dice que hay que detenerse; la versión
del vehículo solo sale de lo que dice el técnico.

**Descartado (no repetir):** segunda opinión en el clasificador (rechazaba consultas válidas) y reglas nuevas en los
prompts (empeoraban DEV y tiempos). Medir siempre antes de aceptar un cambio de prompt.

**Fallos conocidos sin arreglar:**
- HTM-0505: a veces presenta la causa de un caso antiguo como la documentada.
- «¿Cuánto cuesta la bomba auxiliar A?» se rechaza como fuera de ámbito.
- «¿Cuándo sé que está bien purgado?» (batería) acaba a veces en error.

**Más adelante:** tiempos frente a la especificación (25 s / 10 s) y ajustar los 210 s; despliegue on-prem con Ollama
(falta medir la precisión). Aparcado: multilingüe y reconocimiento de testigos por imagen.

## 7. Cambios que comentar con el equipo

- El verificador ya no es solo determinista (REQ-AG1-04): hay un juez LLM.
- Ya no se pide aclarar la versión antes de contestar: se dan los valores por versión.
- Se indexan los documentos sustituidos. Índice activo `v20261210-115512`; el anterior `v20261210-093906` se conserva.
- El corpus se contradice en la presión del circuito motor: MAN-001 1,0-1,6 bar; CAT-001 (CMP-23) 1,4-2,0; DTC-001
  activa código fuera de 0,6-1,8. El simulador usa MAN-001.
- CJ02-005 del banco está mal: espera 60.000 km; `MNT-001 v1.1` fija 30.000 km / 24 meses.
- Los endpoints nuevos (`/metricas`, `/incidencias`, `/documentos`, `/procedimientos`) no tienen contrato CTR.

## 9. Cómo ejecutar y medir

**Túnel al clúster:** desde Ubuntu y en otra ventana; ver `apptainer/README.md`, paso 1.

**Arrancar la app completa** (túnel abierto, contenedores ajenos que ocupen 5432/8000 parados, `desarrollo.sh`
cerrado). Copia `mejoras-agentes` y construye desde ella:

```powershell
wsl -d Ubuntu-24.04 -- bash -lc '~/arsoft-mejoras/arrancar.sh'
```

**Modo desarrollo** (pide la clave; arranca base de datos, API y Agentes): `~/arsoft-mejoras/desarrollo.sh`

**Medir** (con desarrollo en marcha), en `~/arsoft-mejoras/herramientas/`: `medir.sh <nombre>` (40 preguntas),
`todo.sh <nombre>` (+ conversaciones), `generaliza.sh dev|reservado <nombre>`, `robustez.py`, `trazar.sh 012,020`.
`medir.sh` archiva la rama: para medir sin commit, sustituirla por el sha de `git stash create`.

**Tests en Windows** (desde la raíz, `QT_QPA_PLATFORM=offscreen`):

```bash
$LOCALAPPDATA/arsoft-pruebas/venv/Scripts/python.exe -m pytest Test/test_Agents Test/test_Frontend Test/test_Backend Agents/Agent_2/tests/unit -q -p no:cacheprovider
```

**Tests con base de datos** (con `arsoft-db` en marcha): `herramientas/crear-bd-test.sh` en WSL y
`herramientas/con_bd.py <rutas>` desde Windows con el python del venv. Usa solo `arsoft_test`: los tests borran esquemas.

## 10. Documentos en Drive

Carpeta raíz `DIRECCION_PROYECTOS` (`1wrfpTnreeiyGN-tup6RWvt-Ib5ea6skl`): `0_DIRECCION`, `1_FRONTEND`, `2_AGENTES`, `3_BACKEND`, `4_DOCUMENTACION`, `Contratos` (`1zSoXTsJKSNbZdqsZmIiDgwUMuw2lyMbq`).

- «03 - Especificaciones del sistema (rev 9-12)»: `1ag6yE9zFUPgckXd7CjSZqLg3KIDJQtUv`
- CTR-002: `1d0eWggQVA7ppS7Yohn2E7fUGE4JxvN6M` · CTR-003: `1phPIft14svd-C3KgeQluv-QrmemVryeO` · CTR-006: `1O5BNLy3JIMvKj0sC5M11doVJnbQpSaWw`
- ARSOFT-DIS-001: `1T-vuwtZ3zaVQyB73hG0N3bjNsRy1f1uT` · DIS-003: `1dtUn0t4nTKzTA9kxyX6m_SMhKOseNjLX`

El listado es muy grande: buscar por título.
