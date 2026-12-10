"""D-053: los expanders no se cierran al cambiar su título (V1) y las
excepciones y las virtuales se cuentan igual en toda la pantalla (V2)."""

from __future__ import annotations

import pytest
from sqlmodel import Session, select

from src.database.models import DictadoDB, MateriaDB

from tests.test_ciclos_entrada import (  # noqa: F401  (fixtures y helpers)
    _abrir, _dictado_virtual, _hijos, _nuevas, _titulo_carrera, base_temporal,
)


# --- V1: las carreras elegidas siguen a la vista tras una acción -----------------
#
# D-053 mantenía abierto el expander de la carrera donde se actuó. Desde D-094
# (R5-06) la carrera está a la vista porque la persona la eligió en "Carreras a
# mostrar" y sigue ahí; las que no se eligieron no se dibujan.

def _expander_k(at):
    return next((e for e in at.expander if e.label.startswith("🎓 K")), None)


def test_tras_crear_los_que_faltan_la_carrera_elegida_sigue_abierta(base_temporal):
    eng, ids = base_temporal
    _nuevas(eng, ids, carrera_dicta=True)  # M3 y M4 sin dictado
    at = _abrir(todas=False)
    assert _expander_k(at) is None
    at.button(key="dict_abrir_K").click()
    at.run()
    assert _expander_k(at).proto.expanded is True
    at.button(key="btn_create_dictados").click()
    at.run()
    assert not at.exception, at.exception
    assert _expander_k(at).proto.expanded is True


def test_crear_los_que_faltan_sin_elegir_carreras_no_dibuja_ninguna(base_temporal):
    import uuid
    from datetime import date
    from src.database.models import (
        CarreraDB, CicloPlanVersionDB, PlanCarreraVersionDB, PlanEstudioDB,
    )
    eng, ids = base_temporal
    _nuevas(eng, ids, carrera_dicta=True)  # K: M3 y M4 sin dictado
    with Session(eng) as s:  # K2: una materia exclusiva, también sin dictado
        s.add(CarreraDB(codigo="K2", nombre="Carrera K2"))
        pv3 = PlanCarreraVersionDB(
            id=str(uuid.uuid4()), carrera_codigo="K2", nombre="Plan K2",
            fecha_creacion=date(2025, 1, 1),
        )
        s.add(pv3)
        s.add(MateriaDB(codigo="X1", nombre="Materia X1", periodo="cuatrimestral", active=True))
        s.flush()
        s.add(CicloPlanVersionDB(ciclo_id="2026-1C", plan_version_id=pv3.id))
        s.add(PlanEstudioDB(
            plan_version_id=pv3.id, materia_codigo="X1", carrera_codigo="K2",
            anio_plan=1, cuatrimestre_plan="1C",
        ))
        s.commit()
    at = _abrir(todas=False)
    at.button(key="btn_create_dictados").click()
    at.run()
    assert not at.exception, at.exception
    assert [e for e in at.expander if e.label.startswith("🎓")] == []


def test_tras_cambiar_la_modalidad_guardada_la_carrera_sigue_abierta(base_temporal):
    at = _abrir(todas=False)
    at.button(key="dict_abrir_K").click()
    at.run()
    at.selectbox(key=next(s.key for s in at.selectbox if s.key and s.key.startswith("virtual_"))).select("Virtual")
    at.run()
    at.button(key="btn_apply_batch_pending").click()
    at.run()
    assert not at.exception, at.exception
    assert "🌐 1 virtual" in _titulo_carrera(at)
    assert _expander_k(at).proto.expanded is True


def test_cambiar_un_filtro_no_dibuja_las_carreras_que_no_se_eligieron(base_temporal):
    at = _abrir(todas=False)
    at.multiselect(key="dict_modal").unselect("Presencial")
    at.run()
    assert _expander_k(at) is None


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
    avisos = [m.value for m in at.markdown if "no coincide con el plan" in m.value]
    assert len(avisos) == 1  # una sola vez (R1-08)
    assert "🔶 2 excepciones" in avisos[0]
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
