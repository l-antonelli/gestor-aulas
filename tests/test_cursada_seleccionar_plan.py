"""Hallazgo fuera de alcance de la auditoría de comisiones (D-043): en Cursada,
el botón "Seleccionar" de un plan hacía `st.session_state[PLAN_KEY] = plan.id`
con el selector de plan de la barra lateral ya dibujado en esa corrida, y
Streamlit levanta `StreamlitAPIException: st.session_state.planes_plan_activo
cannot be modified after the widget with key ... is instantiated`.

Lo mismo pasaba al borrar el plan activo y al confirmar el asistente de
generación (ciclo y plan). Regla: nadie asigna esas keys después de dibujar la
barra lateral; se pide con `pedir_plan_activo` y la barra lateral lo aplica al
principio de la siguiente corrida, antes de crear los selectores.
"""
from __future__ import annotations

from pathlib import Path

from streamlit.testing.v1 import AppTest

RAIZ = Path(__file__).resolve().parent.parent


def _script(db_path: str, modo: str) -> None:
    from datetime import date

    import streamlit as st
    from sqlmodel import Session, SQLModel, create_engine

    from src.database.models import CicloDB, PlanificacionCursadaDB
    from src.ui import planes_sidebar as sb

    engine = create_engine(f"sqlite:///{db_path}")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        if s.get(CicloDB, "2026-1C") is None:
            for cid, num in (("2026-1C", 1), ("2026-2C", 2)):
                s.add(CicloDB(id=cid, anio=2026, numero=num,
                              fecha_inicio=date(2026, 3, 1), fecha_fin=date(2026, 7, 1)))
            s.add(PlanificacionCursadaDB(id="p1", nombre="Plan 1", ciclo_id="2026-1C"))
            s.add(PlanificacionCursadaDB(id="p2", nombre="Plan 2", ciclo_id="2026-1C"))
            s.commit()
        sb.render_ciclo_plan_sidebar(s)     # dibuja los selectores (como la página)

    # --- lo que hace el cuerpo de la página al apretar "Seleccionar" ---
    if st.button("Seleccionar p2", key="sel"):
        if modo == "directo":                       # el código viejo
            st.session_state[sb.PLAN_KEY] = "p2"
        else:                                       # el código nuevo
            sb.pedir_plan_activo("p2")
        st.rerun()
    if st.button("Asistente", key="wiz"):
        if modo == "directo":
            st.session_state[sb.CICLO_KEY] = "2026-2C"
            st.session_state[sb.PLAN_KEY] = None
        else:
            sb.pedir_plan_activo("p1", ciclo_id="2026-1C")
        st.rerun()
    if st.button("Borrar activo", key="del"):
        if modo == "directo":
            st.session_state[sb.PLAN_KEY] = None
        else:
            sb.pedir_plan_activo(None)
        st.rerun()


def _app(tmp_path, modo):
    at = AppTest.from_function(
        _script, args=(str(tmp_path / "db.sqlite"), modo), default_timeout=60,
    )
    at.session_state["planes_ciclo_activo"] = "2026-1C"   # ciclo ya elegido
    at.run()
    assert not at.exception
    return at


def test_asignar_la_key_del_widget_despues_de_dibujarlo_falla_como_en_el_bug(tmp_path):
    """Reproduce el error original (el código viejo)."""
    at = _app(tmp_path, "directo")
    at.button(key="sel").click().run()
    assert at.exception
    assert "cannot be modified after the widget" in at.exception[0].message


def test_seleccionar_un_plan_con_el_pedido_no_falla_y_queda_elegido(tmp_path):
    from src.ui.planes_sidebar import PLAN_KEY

    at = _app(tmp_path, "pedido")
    at.button(key="sel").click().run()
    assert not at.exception
    assert at.session_state[PLAN_KEY] == "p2"
    assert at.selectbox(key=PLAN_KEY).value == "p2"


def test_los_selectores_no_llevan_un_index_propio_cuando_la_key_la_fija_session_state():
    """Con la key fijada por session_state, un `index` distinto de 0 hace que
    Streamlit muestre en la barra lateral "The widget with key ... was created
    with a default value but also had its value set via the Session State API"
    (se vio en Chrome real tras elegir el plan; AppTest no dibuja ese aviso).
    El valor actual ya vive en la key: el `index` es redundante."""
    import re

    texto = (RAIZ / "src/ui/planes_sidebar.py").read_text(encoding="utf-8")
    bloques = re.findall(r"st\.selectbox\((.*?)key=(?:CICLO_KEY|PLAN_KEY)", texto, re.S)
    assert len(bloques) == 2
    for b in bloques:
        assert "index=0," in b and ".index(" not in b


def test_el_asistente_puede_fijar_ciclo_y_plan(tmp_path):
    from src.ui.planes_sidebar import CICLO_KEY, PLAN_KEY

    at = _app(tmp_path, "pedido")
    at.selectbox(key=CICLO_KEY).select("2026-2C").run()      # estaba en otro ciclo
    at.button(key="wiz").click().run()
    assert not at.exception
    assert at.session_state[CICLO_KEY] == "2026-1C"
    assert at.session_state[PLAN_KEY] == "p1"


def test_borrar_el_plan_activo_lo_deja_sin_seleccion(tmp_path):
    from src.ui.planes_sidebar import PLAN_KEY

    at = _app(tmp_path, "pedido")
    at.button(key="sel").click().run()
    assert at.session_state[PLAN_KEY] == "p2"
    at.button(key="del").click().run()
    assert not at.exception
    assert at.session_state[PLAN_KEY] is None


def test_la_pagina_de_cursada_no_asigna_las_keys_de_la_barra_lateral():
    """Guarda estructural: ninguna asignación directa a las keys de los
    selectores del sidebar en la página (se usa `pedir_plan_activo`)."""
    import re

    texto = (RAIZ / "app/pages/5_📊_Cursada.py").read_text(encoding="utf-8")
    asignaciones = re.findall(
        r"st\.session_state\[(?:_PK|PLAN_KEY|CICLO_KEY)\]\s*=", texto,
    )
    assert asignaciones == []
