"""Constantes de la búsqueda vectorial."""

import os

# CTR-002 §3: el vector de la consulta tiene exactamente 1024 floats (BAAI/bge-m3).
DIMENSIONES = 1024

# CTR-002 §3: k es obligatorio y su valor inicial es 30. El tope evita peticiones desmesuradas.
K_MAX_POR_DEFECTO = 200


def k_max(valor: str | None) -> int:
    """Tope de k desde BUSQUEDA_K_MAX. Un valor ausente, no numérico o menor que 1 usa 200, en lugar de
    impedir que arranque el Backend (antes, BUSQUEDA_K_MAX=200x daba ValueError al importar)."""
    try:
        k = int(valor) if valor is not None else K_MAX_POR_DEFECTO
    except ValueError:
        return K_MAX_POR_DEFECTO
    return k if k >= 1 else K_MAX_POR_DEFECTO


K_MAX = k_max(os.getenv("BUSQUEDA_K_MAX"))
