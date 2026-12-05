"""Valores viejos en la página de Ciclos (D-029, B1).

Un control con `key` conserva su valor en `session_state` aunque la base
cambie por otro camino (otra sesión, otra página). Antes eso mostraba el
valor viejo y, peor, "Aplicar cambios" (o el interruptor de la carrera)
lo escribía de vuelta pisando el cambio ajeno.

Regla nueva: el control muestra siempre el valor de la base salvo que la
persona lo haya editado en esta sesión; si la base cambió debajo de una
edición, no se pisa: se avisa y el control vuelve al valor de la base.
"""

from __future__ import annotations

import uuid
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy.pool import NullPool
from sqlmodel import Session, SQLModel, create_engine, select
from streamlit.testing.v1 import AppTest

from src.database import connection
from src.database.models import (
    CarreraDB, CicloDB, CicloPlanVersionDB, DictadoDB, MateriaDB,
    PlanCarreraVersionDB, PlanEstudioDB, SedeDB,
)
from src.services.dictado_service import create_dictados_for_ciclo
from src.ui.estado_widget import reconciliar_widget, registrar_base

PAGINA = str(
    Path(__file__).resolve().parents[1] / "app" / "pages" / "4_📆_Ciclos.py"
)
SELLO = "SIN_BASE"


# ---------------------------------------------------------------------------
# Helper puro
# ---------------------------------------------------------------------------

class TestReconciliarWidget:
    def test_clave_nueva_registra_la_base_y_no_toca_el_estado(self):
        estado, base = {}, {}
        assert reconciliar_widget(estado, base, "k", "No") == "nuevo"
        assert base == {"k": "No"} and estado == {}

    def test_sin_cambios_en_la_base_queda_sincronizado(self):
        estado, base = {"k": "No"}, {"k": "No"}
        assert reconciliar_widget(estado, base, "k", "No") == "sincronizado"

    def test_base_cambio_y_no_se_edito_refresca_el_control(self):
        estado, base = {"k": "Según Carrera"}, {"k": "Según Carrera"}
        assert reconciliar_widget(estado, base, "k", "No") == "refrescado"
        assert estado["k"] == "No" and base["k"] == "No"

    def test_edicion_propia_sin_cambio_en_la_base_es_pendiente(self):
        estado, base = {"k": "Sí"}, {"k": "Según Carrera"}
        assert reconciliar_widget(estado, base, "k", "Según Carrera") == "editado"
        assert estado["k"] == "Sí"

    def test_base_cambio_debajo_de_una_edicion_es_conflicto(self):
        estado, base = {"k": "Sí"}, {"k": "Según Carrera"}
        assert reconciliar_widget(estado, base, "k", "No") == "conflicto"
        assert estado["k"] == "Sí"  # no se pisa lo que escribió la persona
        assert base["k"] == "Según Carrera"  # la base vista no se mueve

    def test_la_edicion_que_coincide_con_la_base_nueva_queda_sincronizada(self):
        estado, base = {"k": "No"}, {"k": "Según Carrera"}
        assert reconciliar_widget(estado, base, "k", "No") == "sincronizado"
        assert base["k"] == "No"

    def test_control_sin_base_registrada_toma_la_de_la_base(self):
        estado, base = {"k": "Sí"}, {}
        assert reconciliar_widget(estado, base, "k", "Según Carrera") == "editado"
        assert base["k"] == "Según Carrera"

    def test_registrar_base_no_pisa_una_base_existente(self):
        base = {"k": "A"}
        registrar_base(base, "k", "B")
        registrar_base(base, "otra", "C")
        assert base == {"k": "A", "otra": "C"}


# ---------------------------------------------------------------------------
# Página real con una base temporal (nunca data/)
# ---------------------------------------------------------------------------

@pytest.fixture
def base_temporal(tmp_path, monkeypatch):
    eng = create_engine(
        f"sqlite:///{tmp_path / 'ciclos.db'}",
        poolclass=NullPool, connect_args={"check_same_thread": False},
    )
    SQLModel.metadata.create_all(eng)
    monkeypatch.setattr(connection, "engine", eng)
    with Session(eng) as s:
        # `init_db()` de la página siembra una sede si no hay ninguna y falla
        # sobre una base vacía recién creada: dejamos una sede puesta.
        s.add(SedeDB(id=str(uuid.uuid4()), nombre="Sede de prueba"))
        s.add(CarreraDB(codigo="K", nombre="Carrera K"))
        pv1 = PlanCarreraVersionDB(
            id=str(uuid.uuid4()), carrera_codigo="K", nombre="Plan 1",
            fecha_creacion=date(2025, 1, 1),
        )
        pv2 = PlanCarreraVersionDB(
            id=str(uuid.uuid4()), carrera_codigo="K", nombre="Plan 2",
            fecha_creacion=date(2026, 1, 1),
        )
        s.add_all([pv1, pv2])
        s.add(MateriaDB(
            codigo="M1", nombre="Materia 1", periodo="cuatrimestral",
            active=True,
        ))
        s.flush()
        s.add(CicloDB(
            id="2026-1C", anio=2026, numero=1,
            fecha_inicio=date(2026, 3, 10), fecha_fin=date(2026, 7, 5),
        ))
        s.flush()
        s.add(CicloPlanVersionDB(ciclo_id="2026-1C", plan_version_id=pv1.id))
        for pv in (pv1, pv2):
            s.add(PlanEstudioDB(
                plan_version_id=pv.id, materia_codigo="M1", carrera_codigo="K",
                anio_plan=1, cuatrimestre_plan="1C",
            ))
        s.commit()
        create_dictados_for_ciclo(s, "2026-1C")
        ids = {"pv1": pv1.id, "pv2": pv2.id}
    return eng, ids


def _otra_sesion(eng, fn):
    """Cambia la base como lo haría otra sesión (otro navegador, otra página)."""
    with Session(eng) as s:
        fn(s)
        s.commit()


def _materia(eng) -> MateriaDB:
    with Session(eng) as s:
        return s.get(MateriaDB, "M1")


def _abrir() -> AppTest:
    at = AppTest.from_file(PAGINA, default_timeout=120)
    at.run()
    at.selectbox(key="sel_ciclo_dictados").select("2026-1C")
    at.run()
    assert not at.exception, at.exception
    return at


def _rec(at: AppTest):
    return next(s for s in at.selectbox if s.key and s.key.startswith("rec_mat_") and s.key.endswith("_M1"))


def _virt(at: AppTest):
    return next(s for s in at.selectbox if s.key and s.key.startswith("virtual_"))


def _textos(at: AppTest) -> str:
    partes = [m.value for m in at.markdown] + [c.value for c in at.caption]
    partes += [w.value for w in at.warning] + [e.value for e in at.error]
    partes += [t.value for t in at.toast]
    return "\n".join(partes)


def _pendientes(at: AppTest) -> bool:
    return any("Cambios pendientes" in m.value for m in at.markdown)


def test_si_otra_sesion_cambia_la_base_el_selector_muestra_el_valor_nuevo(base_temporal):
    eng, _ = base_temporal
    at = _abrir()
    assert _rec(at).value == "Según Carrera"
    _otra_sesion(eng, lambda s: setattr(s.get(MateriaDB, "M1"), "dicta_recursado", False))
    at.run()
    assert _rec(at).value == "No"
    assert not _pendientes(at)


def test_aplicar_cambios_no_pisa_lo_que_cambio_otra_sesion(base_temporal):
    eng, _ = base_temporal
    at = _abrir()
    _rec(at).select("Sí")
    at.run()
    assert _pendientes(at)
    _otra_sesion(eng, lambda s: setattr(s.get(MateriaDB, "M1"), "dicta_recursado", False))
    at.run()
    assert _pendientes(at)
    assert "cambió en la base" in _textos(at)
    at.button(key="btn_apply_batch_pending").click()
    at.run()
    assert _materia(eng).dicta_recursado is False  # no se pisó
    assert _rec(at).value == "No"  # el control vuelve al valor de la base
    assert not _pendientes(at)
    assert "otra sesión" in _textos(at)


def test_la_edicion_normal_sigue_aplicandose(base_temporal):
    eng, _ = base_temporal
    at = _abrir()
    _rec(at).select("Sí")
    at.run()
    at.button(key="btn_apply_batch_pending").click()
    at.run()
    assert _materia(eng).dicta_recursado is True
    assert _rec(at).value == "Sí"
    assert not _pendientes(at)


def test_virtual_tampoco_pisa_cambios_ajenos(base_temporal):
    eng, _ = base_temporal
    # (Se usa True porque la migración de `init_db()` normaliza a "Heredar"
    # los dictados cuyo valor coincide con el de la materia, que acá es False.)
    at = _abrir()
    _virt(at).select("Presencial")
    at.run()
    _otra_sesion(eng, lambda s: setattr(
        s.exec(select(DictadoDB)).first(), "virtual", True,
    ))
    at.run()
    at.button(key="btn_apply_batch_pending").click()
    at.run()
    with Session(eng) as s:
        assert s.exec(select(DictadoDB)).first().virtual is True
    assert _virt(at).value == "Virtual"


def test_el_interruptor_de_la_carrera_no_revierte_un_cambio_ajeno(base_temporal):
    eng, _ = base_temporal
    at = _abrir()
    assert at.toggle(key="cfg_carr_rec_K").value is True
    _otra_sesion(eng, lambda s: setattr(s.get(CarreraDB, "K"), "dicta_recursado", False))
    at.run()
    with Session(eng) as s:
        assert s.get(CarreraDB, "K").dicta_recursado is False  # nadie lo revirtió
    assert at.toggle(key="cfg_carr_rec_K").value is False


def test_el_selector_de_plan_no_cambia_el_plan_por_un_valor_viejo(base_temporal):
    eng, ids = base_temporal
    at = _abrir()
    sel = at.selectbox(key="cfg_carr_pv_K")
    assert sel.value == ids["pv1"]
    # Otra sesión asigna el plan 2 al ciclo.
    def _swap(s):
        for l in s.exec(select(CicloPlanVersionDB)).all():
            s.delete(l)
        s.flush()
        s.add(CicloPlanVersionDB(ciclo_id="2026-1C", plan_version_id=ids["pv2"]))
    _otra_sesion(eng, _swap)
    at.run()
    with Session(eng) as s:
        links = [l.plan_version_id for l in s.exec(select(CicloPlanVersionDB)).all()]
    assert links == [ids["pv2"]]  # no se volvió al plan 1
    assert at.selectbox(key="cfg_carr_pv_K").value == ids["pv2"]


def test_tras_omitir_en_regla_el_selector_se_actualiza_sin_salir_de_la_pagina(base_temporal):
    """Regresión del síntoma: 'al pasar algo a regla no se ve el valor'."""
    eng, ids = base_temporal
    # M2: materia del 2C en un ciclo 1C que todavía no tiene dictado.
    with Session(eng) as s:
        s.add(MateriaDB(codigo="M2", nombre="Materia 2", periodo="cuatrimestral", active=True))
        s.flush()
        s.add(PlanEstudioDB(
            plan_version_id=ids["pv1"], materia_codigo="M2",
            carrera_codigo="K", anio_plan=1, cuatrimestre_plan="2C",
        ))
        s.commit()
    at = _abrir()
    sel = lambda: next(
        s for s in at.selectbox
        if s.key and s.key.startswith("rec_mat_") and s.key.endswith("_M2")
    )
    assert sel().value == "Según Carrera"
    at.button(key="btn_skip_rule_2026-1C_M2").click()
    at.run()
    with Session(eng) as s:
        assert s.get(MateriaDB, "M2").dicta_recursado is False
    assert sel().value == "No"
