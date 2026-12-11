"""La opción ``inferir_filtros`` limita qué filtros se deducen del texto."""
import pytest

from Agents.Agent_2.src.services.pipeline import filtros_inferidos


def test_sin_opcion_se_conservan_todos():
    inferidos = {"version": "V1.1", "componente": "bateria", "codigos": ["HTM-0201"]}
    assert filtros_inferidos(inferidos, None) == inferidos


@pytest.mark.parametrize("permitidos, esperado", [(["version"], {"version": "V1.1"}), ([], {})])
def test_solo_los_permitidos(permitidos, esperado):
    inferidos = {"version": "V1.1", "componente": "bateria", "codigos": ["HTM-0201"]}
    assert filtros_inferidos(inferidos, permitidos) == esperado


def test_opcion_mal_formada():
    with pytest.raises(ValueError):
        filtros_inferidos({}, "version")
