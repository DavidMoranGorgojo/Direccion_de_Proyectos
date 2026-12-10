# Contexto de trabajo: rama `mejoras-agentes` y ramas de funcionalidades (10-12-2026)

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

## 2. Ramas

**Nada subido a GitHub.** `mejoras-agentes` parte de `origin/main` (4f08f8c) e incluye `fix/flujo-completo-agente2`, `fixes-bloque2` (PR #78), `fixes-bloque3` (PR #80) y los commits propios. **Sin integrar:** PR #79 (tenía 2 tests propios en rojo) y PR #76.

Cada funcionalidad está en su worktree, en `Escritorio\Direccion_de_Proyectos_worktrees\<nombre>`, partiendo de `3646829`:

| Worktree | Rama | Commit | Qué hace |
|---|---|---|---|
| (repo principal) | `mejoras-agentes` | `3646829` + este README | Agente RAG |
| `panel-metricas` | `feat/panel-metricas` | `4245427` | Panel solo admin: `GET /metricas` y ventana (estados, latencia mediana/p95, valoraciones, evolución, documentos citados, sin respuesta). **Imprescindible para Pablo** |
| `criticidad` | `feat/criticidad` | `039c5c4` | Distintivo baja/media/alta/muy alta con acción. Determinista, en el Frontend, a partir de la pregunta (`docs/CRITICIDAD.md`) |
| `incidencias` | `feat/incidencias` | `b730c48` | Escalado a un técnico + histórico. Tabla nueva `aplicacion.incidencia` |
| `vehiculo-simulado` | `feat/vehiculo-simulado` | `73f489a` | Diagnosis HTM-xxxx y sensores simulados, 8 escenarios, envía el caso al chat |
| `visor-fuentes` | `feat/visor-fuentes` | `b61c840` | PDF dentro de la app con frases subrayadas; `GET /documentos/{codigo}`; dependencia PyMuPDF |
| `modo-guiado` | `feat/modo-guiado` | `521a697` | Procedimientos PRC paso a paso con texto literal y parte de intervención |

**Plan de integración acordado** (unir por lo que comparten, sin tocar las seis ramas originales):
- Diagnóstico: `criticidad` + `vehiculo-simulado` (el vehículo simulado puede mostrar la criticidad).
- Documentos: `visor-fuentes` + `modo-guiado` (el modo guiado puede abrir el visor).
- Gestión: `panel-metricas` + `incidencias` (el panel puede contar incidencias).

Conflictos esperables: `Backend/api/app/main.py`, `Frontend/views/main_window.py`, `Frontend/main.py` (panel y modo guiado) y `Frontend/assets/style.qss`. Después, **un Haiku revisa** las tres ramas conjuntas y la del agente, y Claude verifica lo que señale.

## 3. Estado de las pruebas

Con base de datos real aislada (`arsoft_test`), batería completa por rama:

| Rama | Pasan | Fallan |
|---|---|---|
| panel-metricas | 1469 | 4 (integración, ver abajo) |
| incidencias | 1477 | 5 (4 de integración + micrófono, **ya arreglado después** en el arnés Qt) |
| visor-fuentes | 1461 | 4 (integración) |
| modo-guiado | 1473 | 4 (integración) |

- **3 de los de `test_integracion_agentes.py` vienen de antes**: fallan igual en `a50f2a5` (antes de lo de hoy). Son `…agente2_real_recupera_de_pgvector…`, `…consulta_historial_y_registro…` y `…segundo_turno…`: acaban en `error_verificacion`. Estaban ocultos porque sin base de datos se saltan. **Pendiente de arreglar.**
- `test_agentes_caido` pasa solo y falla en la batería completa (`tiempo_agotado` en vez de `servicio_no_disponible`). Causa sin comprobar.
- Intermitentes: `test_ruta_interna_de_agentes_no_es_publica` y `test_limite_de_intentos_purga_y_tiene_tope` (pasan al repetirlos).
- `criticidad` y `vehiculo-simulado`: solo pasados **sin** base de datos (1427+1 intermitente y 1419).
- **Ninguna pantalla nueva se ha probado a mano** ni con las imágenes reconstruidas.

## 4. Resultados del agente (CJ-02; 36 evaluables)

| Pasada | Bien | Contesta mal | Sin responder | Mediana / máx. |
|---|---|---|---|---|
| Inicial | 8 | 6 | 22 | ~33 s |
| v9 (sesión anterior) | 35 | 0 | 1 | 7,7 / 16 s |
| v10 (`decf3b0`) | 36 | 0 | 0 | 6,8 / 9,6 s |
| v11 (arreglo de listas) | 36 | 0 | 0 | 5,1 / 6,9 s |
| v13 (casi `3646829`) | 35 | 0 | 1 (012) | 7,0 / 12,3 s |
| **v16 (segunda opinión del juez)** | **36** | **0** | 0 | 5,0 / 9,5 s |

- v13 no incluye el último arreglo del commit («cuatro vías» en las respuestas «no indicado»).
- Cautelas: las 40 se usaron para ajustar; el corrector es propio; hay variación entre pasadas; no se puede garantizar cero alucinaciones.

**Conversaciones nuevas** (`herramientas/generaliza.py`, escritas desde documentos poco usados, no desde CJ-02):
- Grupo **DEV** (7 conversaciones): se puede mirar para corregir causas generales.
- Grupo **RESERVADO** (6): solo puntúa. **Resultados guardados y sin abrir** (`generaliza-v12-reservado.log` antes de los arreglos, `generaliza-v13-reservado.log` después). No abrir sus respuestas para corregir.

## 5. Cambios de esta sesión en el agente (commit `3646829`)

| Problema | Causa | Solución |
|---|---|---|
| Respuestas con pasos numerados rechazadas al azar | «2.» se tomaba como cifra sin respaldo | Se quita la numeración antes de verificar |
| Se perdía el contexto | El redactor veía 2 intercambios; respuestas cortadas a 600 caracteres | Ventana de **10 intercambios**, 1500 caracteres; un fallo de verificación conserva lo que dijo el técnico |
| «No está indicado» salía como error | El verificador exigía una afirmación comprobada | Se responde como sin evidencia |
| Preguntas legítimas «fuera de ámbito» (red CAN de la TCU) | Ámbito del clasificador incompleto | Descripción ampliada; ante la duda, busca |
| Razonamiento del modelo en pantalla («We need INCOMPLETA») | Cualquier texto se trataba como repregunta | Solo se muestra una pregunta bien formada; si no, se busca |
| Detener el vehículo no salía primero; casos HIS como norma | Prompt del redactor | Reglas añadidas |

## 6. Segunda opinión del modelo potente (decidido y con commit)

- **Verificador: se queda.** Lo que rechaza el juez rápido (o todo, si no da veredicto) lo revisa el potente y solo se descarta lo que rechazan los dos. v16: CJ-02 36/36, DEV sin errores. 10 afirmaciones falsas ×3: rechazadas las 30. Casos sencillos y escritos a mano: no garantiza cero alucinaciones.
- **Clasificador: descartada.** El potente rechazaba como ajena «Tengo tres testigos encendidos a la vez» y convertía seguimientos sin contexto en «fuera de ámbito».
- **Probado y descartado:** decir en el prompt que los testigos del cuadro son del sistema. No cambió nada en ese caso (sigue repreguntando) y la pasada (v15) salió 34/36.

## 6b. Seguridad y verificador (resuelto el 10-12)

- **Tres testigos (v20):** la búsqueda tras una repregunta arrastra lo dicho antes, y al hablar de testigos se traen los criterios de parada. 15/15 situaciones de seguridad correctas; CJ-02 36/36, 4,7/10,8 s.
- **Huecos del verificador (v19):** órdenes pegadas a «no indicado», dispensas sin apoyo y cifras respaldadas por el número de página.
- **Descartado (v17):** reglas nuevas en los prompts. Empeoraba DEV y tiempos.
- **Sin arreglar:** HTM-0505 a veces presenta la causa de un caso antiguo como la documentada; «¿Cuánto cuesta la bomba auxiliar A?» se rechaza como fuera de ámbito; reservado: «¿cuándo sé que está bien purgado?» acaba a veces en error.
- Las ramas conjuntas `feat/diagnostico`, `feat/documentos` y `feat/gestion` ya existen. La incidencia la resuelve su autor (el admin solo si el autor se borró).

## 7. Falta por hacer (en orden)

Hecho el 10-12 (noche): ramas conjuntas, revisión con Haiku, verificador, tres testigos y prueba de las pantallas
nuevas en la aplicación real, manejada por script (Backend de cada rama contra una copia de la base).

1. **Probar a mano** la voz (micrófono) y dar un repaso visual a las pantallas.
2. ~~Tests de integración~~: arreglados (el modelo falso copiaba la cabecera de la evidencia; y `test_conexion_real` dejaba el límite del Backend en 1,5 s). Batería con base de datos: 1474 pasan, 0 fallan.
3. Revisar tiempos frente a la especificación (25 s / 10 s) y ajustar los 210 s.
4. Decidir cómo subir. PR (10-12): #78 y #80 estaban incluidas y #79 adaptada en lo necesario (versión del vehículo), las tres ya cerradas. La #76 está fusionada en local y sigue abierta en GitHub: no se ha aceptado. No borrar las ramas remotas de esas PR hasta subir `mejoras-agentes`.
5. **Despliegue local / on-prem:** al final (el Agente 1 ya admite Ollama; falta medir la precisión).
6. Descartadas o aparcadas: multilingüe y reconocimiento de testigos por imagen.

El visor dibuja las páginas en el hilo de la interfaz: 0,07 s para el documento mayor del corpus; no se ha cambiado.

## 8. Cambios y decisiones que comentar con el equipo

- El verificador ya no es solo determinista (REQ-AG1-04): hay un juez LLM.
- Ya no se pide aclarar la versión antes de contestar: se dan los valores por versión.
- Se indexan los documentos sustituidos. Índice activo `v20261210-115512`; el anterior `v20261210-093906` se conserva.
- **El corpus se contradice en la presión del circuito motor:** MAN-001 1,0-1,6 bar; CAT-001 (CMP-23) 1,4-2,0; DTC-001 activa código fuera de 0,6-1,8. El simulador usa MAN-001.
- **CJ02-005 del banco está mal:** espera 60.000 km; `MNT-001 v1.1` fija 30.000 km / 24 meses.
- Criticidad se calcula en el Frontend para no cambiar CTR-001; las tablas están copiadas de los documentos. Que no haya distintivo no significa que no sea urgente.
- Incidencias: la resuelve su autor; el administrador solo si el autor se borró.
- Endpoints nuevos (`/metricas`, `/incidencias`, `/documentos`, `/procedimientos`) sin contrato CTR.

## 9. Cómo ejecutar y medir

Al cerrar la sesión: base de datos y API paradas; túnel, VPN y `desarrollo.sh` los puede cerrar Pablo.

**Arrancar la app** (VPN y túnel a Legio abiertos, contenedores `crixol` parados porque ocupan 5432/8000, `desarrollo.sh` cerrado):

```powershell
wsl -d Ubuntu-24.04 -- bash /home/ruizm/arsoft-mejoras/arrancar.sh
```

**Modo desarrollo** (lo lanza Pablo porque pide la clave; arranca también base de datos y API): `~/arsoft-mejoras/desarrollo.sh`

**Medir** (con desarrollo en marcha), en `~/arsoft-mejoras/herramientas/`:
- `medir.sh <nombre>` (40 preguntas) · `todo.sh <nombre>` (+ conversaciones). Resultados en `~/arsoft-mejoras/resultados/`.
- `generaliza.sh dev|reservado <nombre>`.
- Medir sin commit: sustituir en `medir.sh` la rama por el sha de `git stash create`.
- `trazar.sh 012,020` (borradores y veredictos) · `casos_traza.py` · `robustez.py`.
- Desde Git Bash: `MSYS_NO_PATHCONV=1 wsl …` y meter los comandos en un script (wsl expande las `$`).

**Tests en Windows** (desde la raíz de cada worktree, `QT_QPA_PLATFORM=offscreen`):

```bash
$LOCALAPPDATA/arsoft-pruebas/venv/Scripts/python.exe -m pytest Test/test_Agents Test/test_Frontend Test/test_Backend Agents/Agent_2/tests/unit -q -p no:cacheprovider
# y en 3.11 (el del contenedor), sin Frontend, con venv311
```

**Tests con base de datos** (con `arsoft-db` en marcha): `bash herramientas/crear-bd-test.sh` en WSL y desde Windows
`python.exe \\wsl.localhost\Ubuntu-24.04\home\ruizm\arsoft-mejoras\herramientas\con_bd.py <rutas de tests>` (con el python del venv). Usa solo `arsoft_test`: los tests borran esquemas.

## 10. Documentos en Drive

Carpeta raíz `DIRECCION_PROYECTOS` (`1wrfpTnreeiyGN-tup6RWvt-Ib5ea6skl`): `0_DIRECCION`, `1_FRONTEND`, `2_AGENTES`, `3_BACKEND`, `4_DOCUMENTACION`, `Contratos` (`1zSoXTsJKSNbZdqsZmIiDgwUMuw2lyMbq`).

- «03 - Especificaciones del sistema (rev 9-12)»: `1ag6yE9zFUPgckXd7CjSZqLg3KIDJQtUv`
- CTR-002: `1d0eWggQVA7ppS7Yohn2E7fUGE4JxvN6M` · CTR-003: `1phPIft14svd-C3KgeQluv-QrmemVryeO` · CTR-006: `1O5BNLy3JIMvKj0sC5M11doVJnbQpSaWw`
- ARSOFT-DIS-001: `1T-vuwtZ3zaVQyB73hG0N3bjNsRy1f1uT` · DIS-003: `1dtUn0t4nTKzTA9kxyX6m_SMhKOseNjLX`

El listado es muy grande: buscar por título.
