"""D-053: los expanders no se cierran al cambiar su título (V1) y las
excepciones y las virtuales se cuentan igual en toda la pantalla (V2)."""

from __future__ import annotations

import pytest
from sqlmodel import Session, select

from src.database.models import DictadoDB, MateriaDB
from src.ui.expander_estado import expanded_tras_cambio

from tests.test_ciclos_entrada import (  # noqa: F401  (fixtures y helpers)
    _abrir, _dictado_virtual, _hijos, _nuevas, _titulo_carrera, base_temporal,
)


# --- V1: helper puro ----------------------------------------------------------

def test_el_primer_render_no_abre_nada():
    estado: dict = {}
    assert expanded_tras_cambio(estado, "K", "firma", "titulo 1") is False


def test_mismo_titulo_no_abre():
    estado: dict = {}
    expanded_tras_cambio(estado, "K", "f", "t")
    assert expanded_tras_cambio(estado, "K", "f", "t") is False


def test_un_titulo_distinto_con_los_mismos_filtros_abre_y_queda_abierto():
    estado: dict = {}
    expanded_tras_cambio(estado, "K", "f", "t1")
    assert expanded_tras_cambio(estado, "K", "f", "t2") is True
    assert expanded_tras_cambio(estado, "K", "f", "t2") is True  # no se cierra solo


def test_solo_se_abre_el_expander_que_cambio():
    estado: dict = {}
    for k in ("K", "J"):
        expanded_tras_cambio(estado, k, "f", "t")
    assert expanded_tras_cambio(estado, "K", "f", "t nuevo") is True
    assert expanded_tras_cambio(estado, "J", "f", "t") is False


def test_cambiar_los_filtros_no_abre_y_cierra_lo_abierto():
    estado: dict = {}
    expanded_tras_cambio(estado, "K", "f1", "t1")
    expanded_tras_cambio(estado, "K", "f1", "t2")           # abierto por una acción
    assert expanded_tras_cambio(estado, "K", "f2", "t3") is False  # filtros nuevos: base limpia


# --- V1: en la página -------------------------------------------------------------

def _expander_k(at):
    return next(e for e in at.expander if e.label.startswith("🎓 K"))


def test_tras_crear_los_que_faltan_la_carrera_queda_abierta(base_temporal):
    eng, ids = base_temporal
    _nuevas(eng, ids, carrera_dicta=True)  # M3 y M4 sin dictado
    at = _abrir()
    assert _expander_k(at).proto.expanded is False
    at.button(key="btn_create_dictados").click()
    at.run()
    assert not at.exception, at.exception
    assert _expander_k(at).proto.expanded is True


def test_tras_cambiar_la_modalidad_guardada_la_carrera_queda_abierta(base_temporal):
    at = _abrir()
    assert _expander_k(at).proto.expanded is False
    at.selectbox(key=next(s.key for s in at.selectbox if s.key and s.key.startswith("virtual_"))).select("Virtual")
    at.run()
    at.button(key="btn_apply_batch_pending").click()
    at.run()
    assert not at.exception, at.exception
    assert "🌐 1 virtual" in _titulo_carrera(at)
    assert _expander_k(at).proto.expanded is True


def test_una_nueva_pasada_sin_cambios_no_abre_la_carrera(base_temporal):
    at = _abrir()
    at.run()
    assert _expander_k(at).proto.expanded is False


def test_cambiar_un_filtro_no_abre_las_carreras(base_temporal):
    at = _abrir()
    at.multiselect(key="dict_modal").unselect("Presencial")
    at.run()
    assert _expander_k(at).proto.expanded is False


# --- V2: una sola cuenta de excepciones --------------------------------------------

def _textos_pagina(at) -> str:
    partes = [m.value for m in at.markdown] + [w.value for w in at.warning]
    partes += [c.value for c in at.success] + [e.label for e in at.expander]
    return "\n".join(partes)


def _metrica(at, rotulo):
    return next(m.value for m in at.metric if m.label == rotulo)


def test_todas_las_cuentas_de_excepciones_coinciden(base_temporal):
    eng, ids = base_temporal
    _nuevas(eng, ids, carrera_dicta=False)       # M2: excepción de Recursado (M3, M4 faltan)
    _dictado_virtual(eng, "M1", True)             # M1: excepción de modalidad
    at = _abrir()
    texto = _textos_pagina(at)
    assert _metrica(at, "🔶 Excepciones") == "2"
    assert "🔶 2 excepciones" in _titulo_carrera(at)
    aviso = next(w.value for w in at.warning if "no coincide con el plan" in w.value)
    assert "🔶 2 excepciones" in aviso
    assert "### ⚠️ El ciclo no coincide con el plan: faltan 1 dictado · sobran 0 · 🔶 2 excepciones" in texto


def test_una_excepcion_solo_de_modalidad_se_cuenta_en_el_resumen_y_el_panel(base_temporal):
    eng, _ = base_temporal
    _dictado_virtual(eng, "M1", True)
    at = _abrir()
    texto = _textos_pagina(at)
    assert _metrica(at, "🔶 Excepciones") == "1"
    assert "✅ El ciclo coincide con el plan · 🔶 1 excepción" in texto
    assert "🔶 1 excepción (deliberada)" in texto
    assert not any("no coincide con el plan" in w.value for w in at.warning)


# --- V2: nombres que no se confunden ------------------------------------------------

def test_la_metrica_de_virtuales_cuenta_la_modalidad_efectiva_como_los_titulos(base_temporal):
    eng, _ = base_temporal
    with Session(eng) as s:
        s.get(MateriaDB, "M1").virtual = True  # hereda: virtual sin marca propia
        s.commit()
    at = _abrir()
    assert "Marcados como virtuales" not in {m.label for m in at.metric}
    assert _metrica(at, "🌐 Dictados virtuales") == "1"
    assert "🌐 1 virtual" in _titulo_carrera(at)
