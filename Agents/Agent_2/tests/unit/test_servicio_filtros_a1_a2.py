"""Frontera CTR-004 del servicio: los filtros libres de A1 no deben romper A2."""

import copy

import pytest

from Agents import service
from Agents.Agent_2.src.services.filter_inference import merge_filters


def _consulta(**filtros):
    base = {"version": None, "componente": None, "tipo_documento": None, "codigos": []}
    return {"trace_id": "t-1", "texto_busqueda": "funcion en el sistema termico",
            "filtros": {**base, **filtros}, "opciones": {"top_k": 3, "incluir_obsoletos": True}}


def _enviada(monkeypatch, consulta):
    """Devuelve la consulta que el servicio real entrega al Agente 2."""
    recibidas = []
    monkeypatch.setattr(service, "recuperar_evidencias",
                        lambda q: recibidas.append(q) or {"estado": "sin_evidencia", "evidencias": []})
    service.consultar_agente2_real(consulta)
    return recibidas[0]


# Valores observados con qwen2.5:3b contra el sistema desplegado.
@pytest.mark.parametrize("componente", ["CMP-04", "termostato", "encendido / inyección"])
def test_componente_no_canonico_pasa_al_texto_de_busqueda(monkeypatch, componente):
    enviada = _enviada(monkeypatch, _consulta(componente=componente))

    assert enviada["filtros"]["componente"] is None
    assert componente.lower() in enviada["texto_busqueda"].lower()
    merge_filters(enviada["filtros"], {})  # A2 ya no rechaza la consulta


def test_componente_ya_presente_en_el_texto_no_se_duplica(monkeypatch):
    consulta = _consulta(componente="Termostato")
    consulta["texto_busqueda"] = "temperatura apertura termostato"

    assert _enviada(monkeypatch, consulta)["texto_busqueda"] == "temperatura apertura termostato"


def test_la_pregunta_original_acompana_a_la_reescritura_de_a1(monkeypatch):
    # A1 resumió «después de cambiar el filtro CMP-24» en «filtro CMP-24» y el trozo
    # de PRC-011 con «8-14 l/min» quedó fuera de los 3 primeros resultados.
    consulta = _consulta()
    consulta["texto_busqueda"] = "caudal recuperar filtro CMP-24"
    consulta["pregunta_original"] = "¿Qué caudal hay que recuperar después de cambiar el filtro CMP-24?"

    texto = _enviada(monkeypatch, consulta)["texto_busqueda"]

    assert texto.startswith("caudal recuperar filtro CMP-24")
    assert texto.endswith(consulta["pregunta_original"])


def test_pregunta_original_ya_contenida_no_se_duplica(monkeypatch):
    consulta = _consulta()
    consulta["texto_busqueda"] = "¿A qué temperatura abre el termostato CMP-08?"
    consulta["pregunta_original"] = "a qué temperatura abre el termostato CMP-08?"

    assert _enviada(monkeypatch, consulta)["texto_busqueda"] == consulta["texto_busqueda"]


@pytest.mark.parametrize("componente, canonico", [("motor", "motor"), ("Batería", "bateria"), ("inversor", "electronica_potencia")])
def test_componente_canonico_o_alias_se_mantiene_como_filtro(monkeypatch, componente, canonico):
    enviada = _enviada(monkeypatch, _consulta(componente=componente))

    assert merge_filters(enviada["filtros"], {})["componente"] == canonico
    assert enviada["texto_busqueda"] == "funcion en el sistema termico"


def test_tipo_documento_sin_equivalente_en_a2_se_retira(monkeypatch):
    # "normativa" es válido para A1 pero A2 no lo admite.
    enviada = _enviada(monkeypatch, _consulta(tipo_documento="normativa"))

    assert enviada["filtros"]["tipo_documento"] is None
    merge_filters(enviada["filtros"], {})


def test_tipo_documento_traducible_se_conserva(monkeypatch):
    enviada = _enviada(monkeypatch, _consulta(tipo_documento="ficha_tecnica"))

    assert enviada["filtros"]["tipo_documento"] == "ficha_tecnica"


@pytest.mark.parametrize("version", ["HTM-240", "1.6 TDI", "ThermoDrive"])
def test_texto_que_no_es_una_version_no_filtra(monkeypatch, version):
    enviada = _enviada(monkeypatch, _consulta(version=version))

    assert enviada["filtros"]["version"] is None
    merge_filters(enviada["filtros"], {})


@pytest.mark.parametrize("version", ["V1.1", "2.0"])
def test_version_valida_se_conserva(monkeypatch, version):
    assert _enviada(monkeypatch, _consulta(version=version))["filtros"]["version"] == version


def test_version_inexistente_pedida_por_el_usuario_no_se_relaja(monkeypatch):
    # "V3" tiene forma de versión: A2 debe seguir rechazándola, no ampliar la búsqueda.
    enviada = _enviada(monkeypatch, _consulta(version="V3"))

    assert enviada["filtros"]["version"] == "V3"
    with pytest.raises(ValueError, match="version"):
        merge_filters(enviada["filtros"], {})


def test_tipo_manual_generico_no_restringe_la_busqueda(monkeypatch):
    # El modelo pone "manual" por defecto y eso oculta el catálogo DTC o los boletines.
    assert _enviada(monkeypatch, _consulta(tipo_documento="manual"))["filtros"]["tipo_documento"] is None


@pytest.mark.parametrize("componente", ["refrigeracion", "calefaccion", "tcu"])
def test_componente_que_el_indice_no_tiene_pasa_al_texto(monkeypatch, componente):
    enviada = _enviada(monkeypatch, _consulta(componente=componente))

    assert enviada["filtros"]["componente"] is None
    assert componente in enviada["texto_busqueda"]


@pytest.mark.parametrize("tipo", ["casos_servicio", "esquemas", "advertencia"])
def test_tipo_que_el_indice_no_tiene_se_retira(monkeypatch, tipo):
    assert _enviada(monkeypatch, _consulta(tipo_documento=tipo))["filtros"]["tipo_documento"] is None


def test_no_modifica_la_consulta_del_agente1(monkeypatch):
    consulta = _consulta(componente="termostato", tipo_documento="normativa")
    original = copy.deepcopy(consulta)

    _enviada(monkeypatch, consulta)

    assert consulta == original
