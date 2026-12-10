# Contexto de trabajo: rama `mejoras-agentes` (10-12-2026)

Documento de traspaso para continuar en una sesión nueva de Claude Code.

## 0. Antes de hacer nada

- **Consulta el grafo de graphify** (`graphify-out/GRAPH_REPORT.md`, o `graphify query "..."`) para ver la arquitectura y las dependencias. Está actualizado a esta rama. Tras cambiar código: `graphify update .`
- **Usa el conector de Google Drive** para leer especificaciones, contratos, diseño, seguimientos y cualquier otra información del proyecto (ids en el apartado 9). No des por supuesto un requisito sin comprobarlo allí.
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

**Objetivo pedido:** usar el clúster y que sea lo más preciso y fiable posible, sin alucinaciones, que redacte bien y tarde poco. Un compañero (Juan Miguel) había comentado que funcionaba pero no acertaba siempre y sugería depurar los agentes antes que la base de datos. Después se autorizó tocar la base de datos si mejora algo.

**Especificaciones relevantes:** Backend→Agentes 25 s (RF-BE-02) · 10 s por llamada LLM (RNF-REN-01) · búsqueda <1 s (RNF-PERF-01) · ≥80 % en 40 preguntas de control (RNF-CAL-01) · ≥90 % en preguntas trampa de versión (RNF-CAL-02) · cero alucinaciones. La instalación actual permite hasta 210 s.

## 2. La rama

Parte de `origin/main` (4f08f8c). **Nada subido a GitHub.** Incluye `fix/flujo-completo-agente2`, `fixes-bloque2` (PR #78), `fixes-bloque3` (PR #80) y los commits propios.
**Sin integrar:** PR #79 (bloque 1, tenía 2 tests propios en rojo) y PR #76 (Backend).

## 3. Resultados (40 preguntas CJ-02; 36 evaluables)

| Pasada | Bien | Contesta mal | Sin responder | Tiempo mediano |
|---|---|---|---|---|
| Inicial | 8 | 6 | 22 | ~33 s en las que respondía |
| v7 (índice sin sustituidos) | 34 | 0 | 2 | 7,6 s |
| **v9 (última completa)** | **35** | **0** | 1 (028) | 7,7 s (máx. 16 s) |

- v9 sale como 34 con el corrector de entonces; la 023 era un falso «mal» del corrector, ya arreglado.
- **El último commit (`decf3b0`) NO está medido contra el clúster** (la base de datos y la API se pararon antes).
- 16 preguntas nuevas, 8 sin respuesta o con premisa falsa: no inventó nada (pasadas antes de los últimos cambios).
- Cautelas: se ajustó usando esas mismas 40 preguntas; la nota es de un corrector automático propio; hay algo de variación entre pasadas; no se puede garantizar cero alucinaciones.
- No puntúan 033-035 (multiturno) ni 040 (índice caído).

## 4. Problemas encontrados y solucionados

| Problema | Causa | Solución |
|---|---|---|
| Errores y respuestas vacías; todo salía copiado | Los modelos gastaban los 512 tokens razonando | `rapido`: `reasoning_effort=low`; `potente`: `enable_thinking=false` |
| Repreguntaba vehículo y motorización | Prompt del clasificador genérico | Reescrito para el HTM-240 |
| El documento correcto no llegaba (18/36) | 3 fragmentos, umbral 0,45 y filtros duros por código/componente | 12 fragmentos, sin umbral, sin inferir esos filtros; con versión se suman boletines (31/36) |
| «PRC-003 versión 1.0» filtraba por vehículo V1.0 | Versión de documento confundida con versión de vehículo | Si se nombra un documento no se filtra por versión |
| Texto pegado presentado como respuesta verificada | Respaldo extractivo (1-2 útiles de 14) | Desactivado |
| Rechazaba respuestas correctas | Verificador de reglas rígido; guiones tipográficos (`CMP‑02`) | Cifras, códigos y versiones exactos + un **juez LLM** frase a frase; normalización de guiones |
| «No está fuera de plazo… ha superado el límite» | Sin razonamiento, decidía el sí/no antes de comparar | No empezar por «Sí»/«No»: dato primero, conclusión al final |
| «¿Y eso cómo se arregla?» fallaba | El redactor solo recibía la última frase | Redactor y juez reciben la conversación previa |
| Respuestas cortadas a 512 tokens | Cada frase repetía identificadores de cita larguísimos | Alias `[E1]`, `[E2]` (sin medir aún) |
| El modelo rápido devolvía solo razonamiento | Reintentaba con el mismo | Reintento con `potente` (sin medir aún) |
| El proceso de agentes moría al arrancar | Uso simultáneo de BGE-M3/reranker | Un candado: de uno en uno |
| Agentes no arrancaba | f-string no válida en Python 3.11 (el del contenedor) | Corregido; probar siempre también en 3.11 |
| Identificadores internos en pantalla | El Frontend mostraba los `chunk_id` | Citas `[1]`, `[2]` que remiten a la lista de fuentes |
| No se veían pulgares ni emoji de usuario; micro mudo | Faltaban fuentes de emoji y audio en el contenedor | `frontend.def` y `run-frontend.sh` (**falta que se verifique en la app**) |
| Lento | Todo en CPU | GPU en WSL (`--nv` + `/usr/lib/wsl`) |
| Hugging Face cortado en la red de casa | ISP | Modelos bajados de ModelScope, `HF_HUB_OFFLINE=1` |

## 5. Base de datos

- Auditada contra los PDF: los fragmentos son fieles, sin duplicados; lo que no está es el aviso legal.
- Se indexaron los **documentos sustituidos** (`MNT-001 v1.0`, `PRC-003 v1.0`) con `--incluir-sustituidos`, marcados como obsoletos. Índice activo `v20261210-115512` (199 fragmentos); el anterior `v20261210-093906` (197) se conserva para volver atrás.
- `start-all.sh` ya los incluye (cambia el comportamiento por defecto del equipo, que los excluía).
- Se usa una base aislada en `~/arsoft-mejoras/state`.
- BOL-005 y BOL-007 figuran solo como V2.0 (así lo dice su cabecera); la búsqueda lo compensa.

## 6. Cambios que conviene comentar con el equipo

- El verificador ya no es solo determinista (REQ-AG1-04): hay un juez LLM.
- Ya no se pide aclarar la versión antes de contestar: se dan los valores por versión y se pide confirmarla.
- Se indexan los documentos sustituidos.
- **CJ02-005 del banco de pruebas está mal:** espera 60.000 km; `MNT-001 v1.1` fija 30.000 km / 24 meses para el filtro CMP-24.

## 7. Falta por hacer (en orden)

1. **Medir el commit `decf3b0`** (40 preguntas + conversaciones).
2. Conversaciones que fallaban en v9: «¿Dónde está ubicado ese componente?» (error de modelo) y «Se calienta» → «El motor» → «¿Qué reviso?» (no se verifica y vuelve a repreguntar).
3. CJ02-028 no supera la verificación.
4. **Probar en la app** con `arrancar.sh` (reconstruye imágenes; no probado con estos cambios): pulgares, emoji de usuario, micrófono, citas numeradas.
5. **Visor de fuentes** (decidido, sin spec ni plan): dentro de la app; documento entero con las frases usadas subrayadas y opción de saltar solo entre ellas; se abre desde la lista de fuentes; avisar si está sustituido. Propuesta no acordada en detalle: el Backend sirve los PDF y el Frontend los pinta con PyMuPDF, sin tocar la base de datos.
6. Revisar tiempos frente a la especificación (25 s / 10 s) y ajustar los límites de 210 s.
7. Valorar integrar PR #79 y volver a medir; después, decidir cómo subir la rama.

## 8. Cómo ejecutar y medir

**Arrancar la app** (túnel SSH a Legio abierto, contenedores `crixol` parados porque ocupan 5432/8000, y `desarrollo.sh` cerrado con Ctrl+C):

```powershell
wsl -d Ubuntu-24.04 -- bash /home/ruizm/arsoft-mejoras/arrancar.sh
```

**Modo desarrollo** (recarga solo; lo lanza el usuario porque pide la clave): `~/arsoft-mejoras/desarrollo.sh`

**Medir** (con desarrollo en marcha): `~/arsoft-mejoras/herramientas/`
- `medir.sh <nombre>`: copia la rama, carga modelos, pasa las 40 y corrige. Resultados en `~/arsoft-mejoras/resultados/`.
- `todo.sh <nombre>`: lo anterior más las conversaciones (`conversacion.py`).
- `robustez.py`: 16 preguntas nuevas y trampa · `trazar.sh 012,020`: borradores y veredictos · `vivo.sh`, `estado.sh`, `avisos.sh`: diagnóstico.
- Corrector reutilizable en el repo: `Test/test_Models/medir_cj02.py`.

**Estado al cerrar la sesión:** la base de datos y la API se pararon a las 13:26 (apagado ordenado, no lo hizo ningún script de medición); los agentes de desarrollo seguían en marcha. `medir.sh` necesita ambas levantadas: relanzar `desarrollo.sh`.

**Tests en Windows** (`QT_QPA_PLATFORM=offscreen`):

```bash
$LOCALAPPDATA/arsoft-pruebas/venv/Scripts/python.exe -m pytest Test/test_Agents Test/test_Frontend Test/test_Backend Agents/Agent_2/tests/unit -q
# y en 3.11 (el del contenedor), sin Frontend:
$LOCALAPPDATA/arsoft-pruebas/venv311/Scripts/python.exe -m pytest Test/test_Agents Test/test_Backend Agents/Agent_2/tests/unit -q
```

## 9. Documentos en Drive

Carpeta raíz `DIRECCION_PROYECTOS` (`1wrfpTnreeiyGN-tup6RWvt-Ib5ea6skl`): `0_DIRECCION`, `1_FRONTEND`, `2_AGENTES`, `3_BACKEND`, `4_DOCUMENTACION`, `Contratos` (`1zSoXTsJKSNbZdqsZmIiDgwUMuw2lyMbq`).

- «03 - Especificaciones del sistema (rev 9-12)»: `1ag6yE9zFUPgckXd7CjSZqLg3KIDJQtUv`
- CTR-002: `1d0eWggQVA7ppS7Yohn2E7fUGE4JxvN6M` · CTR-003: `1phPIft14svd-C3KgeQluv-QrmemVryeO` · CTR-006: `1O5BNLy3JIMvKj0sC5M11doVJnbQpSaWw`
- ARSOFT-DIS-001: `1T-vuwtZ3zaVQyB73hG0N3bjNsRy1f1uT` · DIS-003: `1dtUn0t4nTKzTA9kxyX6m_SMhKOseNjLX`

El listado es muy grande: buscar por título.
