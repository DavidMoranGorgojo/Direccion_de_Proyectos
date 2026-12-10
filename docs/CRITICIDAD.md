# Criticidad de las consultas

Cada respuesta del chat muestra, cuando hay dato documentado, un distintivo **baja / media / alta / muy alta**
con la acción recomendada y el documento que lo justifica. Determinista, sin LLM.

## Dónde se calcula: en el Frontend

CTR-001 (ed. 2.0) fija los campos de la respuesta, y añadir uno, aunque sea opcional, es un cambio de contrato
que se propone a Dirección. Calculándolo en el Frontend no cambian CTR-001, Backend, Agentes ni la base de datos,
y también funciona al abrir el historial. Contrapartida: la interfaz web del Backend no lo muestra y las tablas
están copiadas de los documentos (si cambian, hay que actualizar `Frontend/models/criticality.py`).

## Qué se clasifica

La **pregunta del técnico** (más las anteriores si hubo repreguntas), no la respuesta del asistente, que nombra
testigos y códigos en condicional. No se muestra en `fuera_de_ambito`; sí en `error` o `sin_evidencia`, porque el
dato no depende del modelo.

## Reglas

| Dato | Nivel | Fuente |
|---|---|---|
| Código DTC | El mayor entre severidad y riesgo de continuar («Medio a alto» cuenta como alto) | HTM240-DTC-001 v1.0 |
| HTM-0405 | Muy alta (remite a ADV-001: tres o más testigos) | DTC-001 y ADV-001 |
| TES-05, TES-01 rojo o tres o más testigos | Muy alta | HTM240-ADV-001 v1.1, ap. 3 y 4 |
| Luz roja parpadeando sin identificar | Muy alta | HTM240-DIC-001 |
| Dos testigos | Alta | ADV-001, ap. 4 |
| TES-06 o TES-08 | Alta | ADV-001 |
| TES-02 rojo / amarillo | Alta / media | ADV-001, ap. 1 |
| TES-01 amarillo, TES-03, TES-04, TES-07 | Media | ADV-001 |

La acción es la del apartado 4 de ADV-001 para el nivel, más la instrucción propia del DTC (0101, 0201, 0207) y el
aviso de alta tensión (TES-05, HTM-0207).

## Sin dato suficiente no hay distintivo

Color de TES-01 o TES-02 sin indicar, testigo sin identificar («el testigo de temperatura»), código desconocido o
reservado (HTM-0090). Con una duda así solo se muestra el nivel si ya es muy alta.

**Que no haya distintivo no significa que no sea urgente.**

## Limitaciones

- La detección es por patrones: reconoce códigos `HTM-xxxx`, `TES-0x` y los nombres de los testigos precedidos de
  «testigo», «luz», «piloto», «chivato» o «indicador». Otras formas («testigo de motor», síntomas como humo u
  olor) no se clasifican.
- Solo entiende negaciones inmediatas («no TES-05», «sin TES-05»). «Ya no sale HTM-0101» se sigue clasificando.
- Una pregunta teórica («¿qué significa TES-05?») muestra el nivel de lo consultado.
- Una continuación sin datos («¿y puedo seguir?») tras una respuesta normal no repite el distintivo.

## Discrepancia en la documentación (para el equipo)

DIC-001 dice que una luz roja parpadeando es urgencia **muy alta**; ADV-001 da **alta** a TES-02 en rojo
(parpadeante). Para TES-02 se sigue ADV-001, que es el manual de testigos. Conviene confirmarlo.
