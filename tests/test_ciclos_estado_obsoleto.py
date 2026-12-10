"""Valores viejos en la página de Ciclos (D-029 B1, reencuadrado por D-032).

Criterio: tras cualquier acción, cada control muestra lo que hay en la base.

Causa real (reproducida en el navegador): un control con `key` cuya clave ya
no está en `session_state` (por ejemplo porque la acción terminó en
`st.rerun()` antes de dibujarlo) se vuelve a crear con `index=`/`value=`,
pero el navegador conserva el valor viejo de ese control: el servidor cree
que muestra "No" y la pantalla sigue en "Como la carrera". Sólo asignar
`session_state[key]` antes de crear el control le avisa al navegador
(`set_value` del protocolo). AppTest no ve el navegador, así que los tests
miran ese indicador.

El cambio pendiente de la persona (selector tocado y sin aplicar) se
conserva, salvo que otra acción cambie la base: entonces gana la base.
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
from src.ui.estado_widget import reconciliar_widget

PAGINA = str(
    Path(__file__).resolve().parents[1] / "app" / "pages" / "4_📆_Ciclos.py"
)
SELLO = "SIN_BASE"


# ---------------------------------------------------------------------------
# Helper puro
# ---------------------------------------------------------------------------

class TestReconciliarWidget:
    def test_clave_nueva_se_fija_al_valor_de_la_base(self):
        estado, base = {}, {}
        assert reconciliar_widget(estado, base, "k", "No") == "nuevo"
        # Fijarla explícitamente es lo que obliga al navegador a mostrarla.
        assert estado == {"k": "No"} and base == {"k": "No"}

    def test_sin_cambios_en_la_base_queda_sincronizado(self):
        estado, base = {"k": "No"}, {"k": "No"}
        assert reconciliar_widget(estado, base, "k", "No") == "sincronizado"

    def test_base_cambio_y_no_se_edito_refresca_el_control(self):
        estado, base = {"k": "Como la carrera"}, {"k": "Como la carrera"}
        assert reconciliar_widget(estado, base, "k", "No") == "refrescado"
        assert estado["k"] == "No" and base["k"] == "No"

    def test_edicion_propia_sin_cambio_en_la_base_es_pendiente(self):
        estado, base = {"k": "Sí"}, {"k": "Como la carrera"}
        assert reconciliar_widget(estado, base, "k", "Como la carrera") == "editado"
        assert estado["k"] == "Sí"

    def test_si_la_base_cambia_debajo_de_una_edicion_gana_la_base(self):
        estado, base = {"k": "Sí"}, {"k": "Como la carrera"}
        assert reconciliar_widget(estado, base, "k", "No") == "reemplazado"
        assert estado["k"] == "No" and base["k"] == "No"

    def test_la_edicion_que_coincide_con_la_base_nueva_queda_sincronizada(self):
        estado, base = {"k": "No"}, {"k": "Como la carrera"}
        assert reconciliar_widget(estado, base, "k", "No") == "sincronizado"
        assert base["k"] == "No"

    def test_control_sin_base_registrada_toma_la_de_la_base(self):
        estado, base = {"k": "Sí"}, {}
        assert reconciliar_widget(estado, base, "k", "Como la carrera") == "editado"
        assert base["k"] == "Como la carrera"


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


def _abrir(todas: bool = True) -> AppTest:
    """Abre Dictados en el ciclo 2026-1C. Por defecto la página no dibuja
    ninguna carrera (R5-06, D-094): `todas=True` aprieta "Abrir todas" para
    que se vean los controles de las materias."""
    at = AppTest.from_file(PAGINA, default_timeout=120)
    at.run()
    at.selectbox(key="sel_ciclo_dictados").select("2026-1C")
    at.run()
    assert not at.exception, at.exception
    if todas:
        at.button(key="dict_open_all").click()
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
    return any("Cambios sin guardar" in m.value for m in at.markdown)


def test_si_otra_sesion_cambia_la_base_el_selector_muestra_el_valor_nuevo(base_temporal):
    eng, _ = base_temporal
    at = _abrir()
    assert _rec(at).value == "Como la carrera"
    _otra_sesion(eng, lambda s: setattr(s.get(MateriaDB, "M1"), "dicta_recursado", False))
    at.run()
    assert _rec(at).value == "No"
    assert not _pendientes(at)


def test_si_la_base_cambia_debajo_de_un_cambio_pendiente_gana_la_base(base_temporal):
    eng, _ = base_temporal
    at = _abrir()
    _rec(at).select("Sí")
    at.run()
    assert _pendientes(at)
    _otra_sesion(eng, lambda s: setattr(s.get(MateriaDB, "M1"), "dicta_recursado", False))
    at.run()
    assert _rec(at).value == "No"
    assert not _pendientes(at)
    assert _materia(eng).dicta_recursado is False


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


def test_virtual_tambien_muestra_la_base_tras_un_cambio(base_temporal):
    eng, _ = base_temporal
    # (Se usa True porque la migración de `init_db()` normaliza a "Como la materia" los
    # dictados cuyo valor coincide con el de la materia, que acá es False.)
    at = _abrir()
    _virt(at).select("Presencial")
    at.run()
    _otra_sesion(eng, lambda s: setattr(
        s.exec(select(DictadoDB)).first(), "virtual", True,
    ))
    at.run()
    assert _virt(at).value == "Virtual"
    assert not _pendientes(at)


def test_el_interruptor_de_la_carrera_no_revierte_un_cambio_de_la_base(base_temporal):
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


@pytest.fixture
def con_materia_sin_dictado(base_temporal):
    """M2: materia del 2C en un ciclo 1C todavía sin dictado (aparece en el panel)."""
    eng, ids = base_temporal
    with Session(eng) as s:
        s.add(MateriaDB(codigo="M2", nombre="Materia 2", periodo="cuatrimestral", active=True))
        s.flush()
        s.add(PlanEstudioDB(
            plan_version_id=ids["pv1"], materia_codigo="M2",
            carrera_codigo="K", anio_plan=1, cuatrimestre_plan="2C",
        ))
        s.commit()
    return eng


def _rec_m2(at: AppTest):
    return next(
        s for s in at.selectbox
        if s.key and s.key.startswith("rec_mat_") and s.key.endswith("_M2")
    )


def test_tras_omitir_en_regla_el_selector_se_actualiza_sin_salir_de_la_pagina(con_materia_sin_dictado):
    """El síntoma: 'omití una regla y el selector de Recursado sigue con el valor viejo'."""
    eng = con_materia_sin_dictado
    at = _abrir()
    assert _rec_m2(at).value == "Como la carrera"
    at.button(key="btn_skip_rule_2026-1C_M2").click()
    at.run()
    with Session(eng) as s:
        assert s.get(MateriaDB, "M2").dicta_recursado is False
    assert _rec_m2(at).value == "No"
    # Sin esto el navegador sigue mostrando "Como la carrera" (ver docstring).
    assert _rec_m2(at).proto.set_value is True


def test_tras_promover_a_regla_tambien(con_materia_sin_dictado):
    eng = con_materia_sin_dictado
    at = _abrir()
    at.button(key="btn_skip_rule_2026-1C_M2").click()
    at.run()
    # Una segunda acción sobre la misma materia (otro valor) vuelve a reflejarse.
    with Session(eng) as s:
        s.get(MateriaDB, "M2").dicta_recursado = None
        s.commit()
    at.run()
    assert _rec_m2(at).value == "Como la carrera"
    assert _rec_m2(at).proto.set_value is True


def test_una_accion_del_panel_gana_sobre_un_cambio_pendiente_de_esa_materia(con_materia_sin_dictado):
    eng = con_materia_sin_dictado
    at = _abrir()
    _rec_m2(at).select("Sí")
    at.run()
    assert _pendientes(at)
    at.button(key="btn_skip_rule_2026-1C_M2").click()
    at.run()
    assert _rec_m2(at).value == "No"
    assert not _pendientes(at)
    with Session(eng) as s:
        assert s.get(MateriaDB, "M2").dicta_recursado is False


def test_descartar_cambios_vuelve_a_mostrar_la_base(base_temporal):
    at = _abrir()
    _rec(at).select("Sí")
    at.run()
    assert _pendientes(at)
    at.button(key="btn_discard_batch_pending").click()
    at.run()
    assert _rec(at).value == "Como la carrera"
    assert _rec(at).proto.set_value is True
    assert not _pendientes(at)


def test_tras_aplicar_cambios_el_selector_muestra_lo_aplicado(base_temporal):
    eng, _ = base_temporal
    at = _abrir()
    _rec(at).select("No")
    at.run()
    at.button(key="btn_apply_batch_pending").click()
    at.run()
    assert _materia(eng).dicta_recursado is False
    assert _rec(at).value == "No"
    assert _rec(at).proto.set_value is True
    assert not _pendientes(at)


def test_el_interruptor_de_la_carrera_se_actualiza_al_instante(base_temporal):
    eng, _ = base_temporal
    at = _abrir()
    at.toggle(key="cfg_carr_rec_K").set_value(False)
    at.run()
    with Session(eng) as s:
        assert s.get(CarreraDB, "K").dicta_recursado is False
    assert at.toggle(key="cfg_carr_rec_K").value is False


def test_virtual_puede_volver_a_heredar_desde_la_pagina(base_temporal):
    """D-034: elegir 'Heredar' y aplicar tiene que guardar NULL (antes se ignoraba)."""
    eng, _ = base_temporal
    _otra_sesion(eng, lambda s: setattr(s.exec(select(DictadoDB)).first(), "virtual", True))
    at = _abrir()
    assert _virt(at).value == "Virtual"
    _virt(at).select("Como la materia")
    at.run()
    at.button(key="btn_apply_batch_pending").click()
    at.run()
    with Session(eng) as s:
        assert s.exec(select(DictadoDB)).first().virtual is None
    assert _virt(at).value == "Como la materia"
    assert not _pendientes(at)
