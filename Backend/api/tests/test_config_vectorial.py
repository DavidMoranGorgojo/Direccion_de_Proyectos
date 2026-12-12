"""BUSQUEDA_K_MAX: un valor no válido no puede impedir que arranque el Backend."""

import importlib
import os
from unittest.mock import patch

import pytest

from app.vectorial import config


@pytest.mark.parametrize("valor, esperado", [
    (None, 200), ("", 200), ("200x", 200), ("abc", 200), ("0", 200), ("-5", 200), ("1", 1), ("50", 50),
])
def test_k_max(valor, esperado):
    assert config.k_max(valor) == esperado


def test_valor_no_valido_al_importar_no_tumba_el_backend():
    with patch.dict(os.environ, {"BUSQUEDA_K_MAX": "200x"}):
        assert importlib.reload(config).K_MAX == 200
    importlib.reload(config)
