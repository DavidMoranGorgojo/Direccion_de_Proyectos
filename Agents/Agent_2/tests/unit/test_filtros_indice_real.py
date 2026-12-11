"""Filtros contra los metadatos del índice real (fallos observados en la aplicación)."""

import pytest

from Agents.Agent_2.src.services import filter_inference
from Agents.Agent_2.src.services.filters import filter_chunks

CATALOGOS = {"code_by_key": {}, "component_id_by_key": {}}


def _chunk(cid, documento, texto, tipo="procedimiento", referencias=()):
    return {"chunk_id": cid, "documento": documento, "texto": texto, "seccion": "s",
            "tipo_documento": tipo, "ids_referenciados": list(referencias)}


def _ids(chunks, codigos):
    return [c["chunk_id"] for c in filter_chunks(chunks, {"codigos": codigos})]


def test_codigo_corto_encuentra_su_documento():
    chunks = [_chunk("a", "HTM240-PRC-009", "HTM240-PRC-009 — Comprobación de presión"),
              _chunk("b", "HTM240-PRC-005", "HTM240-PRC-005 — Electroventilador")]

    assert _ids(chunks, ["PRC-009"]) == ["a"]


def test_trozos_del_mismo_procedimiento_acompanan_al_que_cita_el_codigo():
    chunks = [_chunk("pasos", "HTM240-PRC-011", "Desmontar el filtro CMP-24."),
              _chunk("valores", "HTM240-PRC-011", "Caudal restablecido a 8-14 l/min."),
              _chunk("otro", "HTM240-PRC-005", "Comprobar el electroventilador.")]

    assert _ids(chunks, ["CMP-24"]) == ["pasos", "valores"]


def test_fuera_de_los_procedimientos_el_codigo_sigue_filtrando_por_trozo():
    # En un catálogo cada sección describe un componente distinto.
    chunks = [_chunk("cmp08", "HTM240-CAT-001", "CMP-08 — Termostato", tipo="catalogo"),
              _chunk("cmp09", "HTM240-CAT-001", "CMP-09 — Electroventilador", tipo="catalogo")]

    assert _ids(chunks, ["CMP-08"]) == ["cmp08"]


@pytest.fixture
def sin_catalogos(monkeypatch):
    monkeypatch.setattr(filter_inference, "load_catalogs", lambda *a, **k: CATALOGOS)


@pytest.mark.parametrize("pregunta", [
    "¿Cada cuántos kilómetros se cambia el refrigerante?",
    "¿Qué hace la calefacción?",
    "Fallo de la TCU",
    "Revisa el sistema de seguridad",
])
def test_no_se_infiere_un_componente_que_el_indice_no_tiene(sin_catalogos, pregunta):
    # El Backend responde HTTP 400 ante un componente ausente del índice.
    assert "componente" not in filter_inference.infer_filters(pregunta)


def test_componente_presente_en_el_indice_se_infiere(sin_catalogos):
    assert filter_inference.infer_filters("Presión del circuito del motor")["componente"] == "motor"


def test_no_se_infiere_un_tipo_de_documento_que_el_indice_no_tiene(sin_catalogos):
    assert "tipo_documento" not in filter_inference.infer_filters("Revisa los casos de servicio")
    assert filter_inference.infer_filters("Según el boletín")["tipo_documento"] == ["boletin"]
