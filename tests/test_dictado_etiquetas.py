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
