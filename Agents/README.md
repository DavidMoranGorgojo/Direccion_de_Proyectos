# Agentes: Asistente Conversacional RAG (ThermoDrive HTM-240)

Este módulo implementa la lógica completa del sistema multiagente RAG para el asistente técnico automotriz ThermoDrive HTM-240:
- **Agente 1 (`Agents/agente1/`):** Agente conversacional, preprocesamiento léxico/DTC/REF, extracción del Query JSON formal (CTR-004), adaptador universal bidireccional, verificación estricta de citas y respaldo extractivo anti-alucinación, cliente HTTP de Backend (CTR-003/CTR-007) y auditoría local JSONL.
- **Agente 2 (`Agents/Agent_2/`):** Agente de recuperación híbrida (vectorial BGE-M3 + léxica BM25), fusión recíproca de rankings (RRF), filtrado por vigencia/obsolescencia, modelo reranker (bge-reranker-v2-m3) y construcción de evidencias trazables.
- **Servicio Unificado (`Agents/service.py`):** Pasarela HTTP FastAPI que orquesta ambos agentes bajo el contrato oficial CTR-001 interno (`/agentes/consulta`).

---

## 1. Requisitos e Instalación

Desde la raíz del repositorio:

```bash
# Dependencias base del servicio de Agentes
pip install -r Agents/requirements.txt

# Dependencias específicas de Agente 2 (recuperación y embeddings)
pip install -r Agents/Agent_2/requirements.txt

# Dependencias para pruebas unitarias y de integración
pip install pytest
```

---

## 2. Variables de Entorno

Configurar las variables de entorno antes de arrancar los servicios (o definirlas en `.env`):

| Variable | Valor por defecto | Descripción |
| :--- | :--- | :--- |
| `OLLAMA_URL` | `http://localhost:11434/v1` | URL base de la API de Ollama (compatible con OpenAI). |
| `OLLAMA_MODEL` | `qwen2.5:14b` | Modelo LLM utilizado para razonamiento y redacción técnica. |
| `OLLAMA_TIMEOUT_S` | `10` (`start-all.sh`: `150`) | Presupuesto LLM de todo el turno, en segundos. Con el clúster manda `LLM_TIMEOUT_S` si está definida. |
| `ARSOFT_SERVICE_TOKEN` | *(vacío en dev)* | Token de autenticación Bearer entre Backend y Agentes (CTR-001/007). |
| `USE_REAL_AGENT2` | `0` | `1` activa el pipeline real de Agente 2; `0` usa el simulador integrado en A1. |
| `BACKEND_URL` | `http://localhost:8000` | URL del Backend real para leer el historial (CTR-007). El registro de consultas (CTR-003) lo escribe Backend en `POST /consulta`; Agentes no lo envía. |
| `AGENT2_BACKEND_BASE_URL` | `http://localhost:8000` | URL del Backend para búsqueda vectorial/léxica en Agente 2. |
| `ARSOFT_AUDIT_PATH` | `agente1_registros.jsonl` | Auditoría técnica local de Agentes (una línea por `trace_id`: estado, estado de A2, `chunk_id` y latencia; sin pregunta ni respuesta). |

La respuesta interna de `/agentes/consulta` lleva además `uso_llm` (opcional): los tokens de entrada y salida de cada rol del clúster. Backend los guarda en el registro de consultas y no se los envía al cliente.

---

## 3. Cómo Arrancar los Agentes

> **Arranque oficial:** con Apptainer, `bash apptainer/start-all.sh` (ver [`apptainer/README.md`](../apptainer/README.md)); en el clúster, `apptainer/cluster/agentes.sbatch`. Lo que sigue es para **desarrollo y pruebas locales sin contenedor**.

### Opción A: Servicio HTTP conjunto (desarrollo / integración con Backend)

Levanta la pasarela HTTP de Agentes (`Agents/service.py`) en el puerto 8001:

```bash
# Con Agente 2 simulado (pruebas locales rápidas sin base de datos)
uvicorn Agents.service:app --host 0.0.0.0 --port 8001

# Con Agente 2 real (conectado a PostgreSQL / pgvector del Backend)
USE_REAL_AGENT2=1 ARSOFT_SERVICE_TOKEN="tu-token-secreto" uvicorn Agents.service:app --host 0.0.0.0 --port 8001
```

**Endpoints expuestos:**
- `POST /agentes/consulta` (CTR-001): Recibe `{"conversacion_id": "...", "pregunta": "..."}` y devuelve la respuesta verificada con fuentes.
- `DELETE /agentes/conversaciones/{conversacion_id}`: Libera la memoria temporal de la conversación.
- `GET /agentes/salud`: Comprueba el estado de Ollama y del pipeline de Agente 2.

---

### Opción B: Agente 1 en Modo Consola / Interactivo

Para depurar el flujo paso a paso en terminal (preprocesamiento → Query JSON → recuperación → verificación de citas):

```bash
# Bucle interactivo por consola
python -m Agents.agente1.core
```

O desde código Python:
```python
from Agents.agente1.core import ejecutar_paso_a_paso

resultado = ejecutar_paso_a_paso("¿Cada cuántos km se sustituye el refrigerante?")
print(resultado["respuesta_ctr001"]["texto"])
```

---

### Opción C: Agente 2 Standalone

Para evaluar o calibrar la recuperación de evidencias de Agente 2 de forma aislada:

```bash
python -m Agents.Agent_2
```

---

## 4. Batería de Pruebas Automatizadas (Pytest)

Ejecutar la suite completa de pruebas unitarias y de integración de Agente 1:

```bash
pytest Test/test_Agents -v
```

La suite tiene 313 casos (12-12-2026). Los principales ficheros:
- `test_agente1.py` (28 tests): Preprocesador, regex DTC/REF, normalizador universal CTR-004, verificación de citas.
- `test_cliente_backend.py` (11 tests): lectura del registro CTR-003, login CTR-005 e historial CTR-007 contra un simulador con el formato real del Backend.
- `test_bloque3_integracion.py` (19 tests): sin envíos a rutas inexistentes, auditoría JSONL idempotente por `trace_id` y una sola lectura de historial por sesión, entre otros.
- `test_integracion_pr8_pr9.py` (50 tests): Integración completa A1 ↔ A2, contratos, oráculo y benchmark.
- `test_revision_final.py` (34 tests): Robustez ante ambigüedades, límites de aclaración y obsolescencia.
- `test_bloque2_agente1.py` (45) y `test_precision.py` (36): comportamiento y precisión de las respuestas.
- `test_cliente_cluster.py` (16), `test_memoria_conversacion.py` (14) y `test_uso_tokens.py` (7): clúster, conversación y tokens.

---

## 5. Batería Oficial de Benchmark CJ-02 (40 Preguntas)

Ejecución y evaluación automática de las 40 preguntas contractuales:

```bash
# Ejecutar la batería completa sobre el pipeline integrado
python scripts/ejecutar_benchmark_cj02_real.py

# Verificar las métricas oficiales con el evaluador
python Test/test_Models/evaluar_benchmark.py \
  --respuestas Test/test_Models/respuestas_reales_cj02.json \
  --salida Test/test_Models/metricas_cj02_real_resultado.json
```

**Última medida (11-12-2026, con el clúster Legio y el Agente 2 real):** 36 de 36 preguntas puntuadas correctas sobre las 40, sin respuestas incorrectas ni incompletas; tiempo mediano 5,1 s y máximo 11,0 s. En tres tandas de preguntas a mano contrastadas con el corpus, 17 de 18 bien (falla «aceite del motor» dentro de un chat, que sale «sin evidencia» en vez de «fuera de ámbito»). Se midió con un corrector propio que no está en el repositorio, y las 40 preguntas se usaron para ajustar el agente: no garantiza que no haya alucinaciones.

El informe técnico [INFORME_BENCHMARK_CJ02.md](../INFORME_BENCHMARK_CJ02.md) es anterior a esta medida.

---

## 6. Conexión con Clúster Legio (GVIS - Universidad de León)

Para entornos donde la inferencia se delega a los modelos alojados en el clúster Legio:

### Arquitectura y Reparto de Carga
- **Recuperación:** la hace el Agente 2 en local. Con `USE_REAL_AGENT2=1` usa BGE-M3, BM25 y el reranker sobre el índice del Backend (PostgreSQL + pgvector); con `0`, el simulador. El clúster solo pone los modelos de lenguaje.
- **Inferencia en clúster:** Las llamadas LLM se realizan a través de un túnel SSH hacia `http://localhost:4000/v1` (endpoint compatible con OpenAI).
- **Abstracción por roles dinámicos:**
  - Rol `"rapido"`: Extracción de intención, entidades (DTC/versión/componente) y generación de Query JSON CTR-004.
  - Rol `"potente"`: Razonamiento, redacción técnica con citas obligatorias `[chunk_id]` y verificación extractiva A1-07.
  - **Juez:** con el clúster, además de las reglas deterministas, un modelo comprueba cada frase contra el fragmento que cita (primero `rapido`; las rechazadas tienen una segunda opinión de `potente`).
  - El rol `"texto"` y los nombres fijos de modelos están estrictamente deshabilitados.

### Precauciones Operativas de Recursos
- **Nodo de acceso (`legio2`):** Cuota estricta de **4 GiB de RAM y 1 CPU por usuario**. Queda terminantemente prohibido ejecutar procesos de inferencia pesados o ingestas masivas en este nodo; solo se utiliza como pasarela para el túnel SSH.
- **GPUs compartidas:** Mantener siempre `temperature=0.0`, `max_tokens=512` y `stream=False`. No lanzar ráfagas de miles de peticiones automáticas.

### Variables de Entorno del Clúster

| Variable | Valor por defecto | Descripción |
| :--- | :--- | :--- |
| `LLM_PROVIDER` | *(sin definir: Ollama)* | `legio` (o `cluster`) activa el conector del clúster en `Agente1`. |
| `LLM_KEY` | *(archivo)* | API Key (se lee de `~/.config/llm-gvis/api_key` si no está definida). |
| `LLM_BASE_URL` | `http://localhost:4000/v1` | URL base del endpoint a través del túnel SSH. |
| `LLM_ROL_RAPIDO` | `rapido` | Alias para tareas ligeras y extracción de intención. |
| `LLM_ROL_POTENTE`| `potente` | Alias para redacción técnica con citas obligatorias. |
| `LLM_TIMEOUT_S` | *(sin definir: `OLLAMA_TIMEOUT_S`)* | Presupuesto LLM de todo el turno con el clúster, en segundos. |

### Puesta en Marcha

1. **Abrir el túnel SSH en una terminal independiente:**
   ```bash
   # Si estás fuera del campus, activa primero la VPN de la ULE:
   ssh -L 4000:localhost:4000 juan.pinos@193.146.98.97
   ```

2. **Comprobar la conexión y diagnóstico:**
   ```bash
   python scripts/probar_conexion_cluster.py
   ```

3. **Ejecutar el flujo RAG completo integrado:**
   ```bash
   python scripts/probar_rag_cluster.py --pregunta "¿A qué temperatura inicial abre el termostato CMP-08?"
   ```
