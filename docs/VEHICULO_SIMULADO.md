# Vehículo simulado (rama `feat/vehiculo-simulado`)

Botón «Vehículo simulado» en la cabecera del chat: abre un panel con versión (V1.0, V1.1, V2.0),
escenario, códigos HTM, testigos y lecturas frente a su rango documentado. «Enviar el caso al chat»
lo manda como una pregunta de texto normal. No hay cambios en Backend, Agentes ni contratos.

Código: `Frontend/models/vehicle_sim.py` (datos), `Frontend/views/vehicle_panel.py` (panel) y dos
líneas en `main_window.py`. Tests: `Test/test_Frontend/test_vehiculo_simulado.py`.

## Decisiones

- **Rangos, códigos y testigos** salen del corpus; el documento aparece junto a cada lectura.
  **Las lecturas son inventadas** y el panel lo indica siempre.
- Rango «normal»: MAN-001 §5. Corriente de bomba A: 3-5 A en V1.0 y 3-6 A en V1.1/V2.0 (BOL-002).
  Bomba B: 2-5 A (CAT-001). Delta entre módulos: máximo 8 °C (DTC-001, HTM-0205).
- HTM-0142 cambia de significado y de lecturas según la versión (BOL-003).
- Solo se simula lo que tiene un umbral o valor documentado. Quedan fuera, entre otros, aislamiento
  de alta tensión, PTC y comunicación CAN.
- TES-01 se muestra sin color (amarillo o rojo parpadeante): el corpus no fija a qué temperatura
  cambia.
- Cada caso se envía en un **chat nuevo**, para que no se mezcle con otra versión o avería, y sin
  borrar lo que el usuario tuviera escrito. Con una operación en curso no se envía y se avisa.
- La pregunta empieza por «Simulación V…» para que el historial la identifique.
- El panel va integrado a la derecha del chat (se cierra con la ventana). Con la ventana al tamaño
  mínimo, el chat queda muy estrecho mientras el panel está abierto.

## Para comentar con el equipo

- Presión del circuito motor: MAN-001 da 1.0-1.6 bar como rango normal, pero CAT-001 (CMP-23) da
  1.4-2.0 bar como presión de trabajo y DTC-001 solo activa código por debajo de 0.6 o por encima
  de 1.8 bar. Se usa el del manual general.

## Sin verificar

Las respuestas del asistente real a estas preguntas (no se ha usado el clúster ni el stack).
