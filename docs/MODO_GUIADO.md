# Modo guiado de procedimientos

- `GET /procedimientos` reconstruye los PRC vigentes desde el índice activo, con el texto literal y sin modelo de lenguaje.
  Si falta una sección de seguridad o un paso, devuelve error en vez de un texto parcial.
- En la app: condiciones previas, pasos marcables, medidas y observaciones, y parte de intervención guardado en fichero local.
- No añade tablas. Sin probar a mano en la app.
