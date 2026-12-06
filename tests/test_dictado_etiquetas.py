"""Etiquetas del selector y textos de las excepciones 🔶 (D-035 / D-037)."""

import pytest

from src.ui.dictado_etiquetas import (
    EXCEPCION_RECURSADO, REC_OPCIONES, VIRT_OPCIONES, estado_resumen,
    excepcion_modalidad, rec_label, rec_valor, virt_label, virt_valor,
)


def test_las_opciones_dicen_como_la_carrera_y_como_la_materia():
    assert REC_OPCIONES == ["Como la carrera", "Sí", "No"]
    assert VIRT_OPCIONES == ["Como la materia", "Virtual", "Presencial"]


@pytest.mark.parametrize("valor,label", [(None, "Como la carrera"), (True, "Sí"), (False, "No")])
def test_recursado_ida_y_vuelta(valor, label):
    assert rec_label(valor) == label
    assert rec_valor(label) is valor


@pytest.mark.parametrize("valor,label", [(None, "Como la materia"), (True, "Virtual"), (False, "Presencial")])
def test_modalidad_ida_y_vuelta(valor, label):
    assert virt_label(valor) == label
    assert virt_valor(label) is valor


def test_modalidad_igual_a_la_de_la_materia_no_es_excepcion():
    assert excepcion_modalidad(None, True) is None
    assert excepcion_modalidad(True, True) is None
    assert excepcion_modalidad(False, False) is None


def test_modalidad_distinta_dice_cual_es_y_cual_es_la_de_la_materia():
    assert "sólo virtual" in excepcion_modalidad(True, False)
    assert "la materia es presencial" in excepcion_modalidad(True, False)
    assert "sólo presencial" in excepcion_modalidad(False, True)
    assert "la materia es virtual" in excepcion_modalidad(False, True)


def test_la_excepcion_de_recursado_explica_que_recursado_dice_que_no():
    assert "Recursado" in EXCEPCION_RECURSADO and "no se dicta" in EXCEPCION_RECURSADO


@pytest.mark.parametrize("tiene,rec,mod,esperado", [
    (True, False, False, "🟢 Con dictado"),
    (False, False, False, "🔘 Sin dictado"),
    (True, True, False, "🟢 Con dictado · 🔶 Excepción de Recursado"),
    (True, False, True, "🟢 Con dictado · 🔶 Modalidad distinta a la materia"),
    (True, True, True, "🟢 Con dictado · 🔶 Excepción de Recursado y de modalidad"),
])
def test_estado_resumen(tiene, rec, mod, esperado):
    assert estado_resumen(tiene, exc_recursado=rec, exc_modalidad=mod) == esperado


# --- D-050 (C9): singular/plural y cuándo hay discrepancia --------------------

@pytest.mark.parametrize("n,esperado", [(0, "🔶 0 excepciones"), (1, "🔶 1 excepción"), (3, "🔶 3 excepciones")])
def test_etiqueta_excepciones_concuerda_en_numero(n, esperado):
    from src.ui.dictado_etiquetas import etiqueta_excepciones
    assert etiqueta_excepciones(n) == esperado


def test_una_excepcion_sola_no_es_discrepancia_del_plan():
    from src.services.dictado_service import DriftSummary
    exc = DriftSummary(rule_says_skip_but_exists=[{}])
    assert exc.coincide_con_plan and not exc.is_clean
    assert not DriftSummary(to_create=[{}]).coincide_con_plan
    assert not DriftSummary(to_delete=[{}], rule_says_skip_but_exists=[{}]).coincide_con_plan
    assert DriftSummary().coincide_con_plan and DriftSummary().is_clean
