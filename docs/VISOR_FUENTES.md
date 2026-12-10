# Visor de fuentes

- Botón «Ver» en cada fuente de una respuesta: abre el PDF entero dentro de la app con las frases usadas subrayadas.
- `GET /documentos/{codigo}` (con sesión) sirve los PDF de `ARSOFT_MANUALES_DIR`, montado en solo lectura; no acepta rutas.
- Pintado y subrayado en el Frontend con PyMuPDF (dependencia nueva). No toca la base de datos.
- Sin probar con las imágenes reconstruidas ni a mano en la app.
