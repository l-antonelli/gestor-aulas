"""Arreglos de la revisión Opus de fix/asignador-mapa (D-097, D-098).

1. El inspector de franja usa los mismos modos DURO/BLANDO que el mapa.
2. El "No probado por tiempo" del diagnóstico sale en palabras y sólo si hay
   una causa principal (sin causa, `texto_sin_causa_iis` ya lo dice).
3. El campo "Aplicar desde la fecha" ya no está en la interfaz (no hay clases
   con fecha); la corrida deja `fecha_desde` en None.
5. El 1/1 no se pinta verde en el modo Ocupación (ahí 1/1 es "ocupado").
6. Si el cálculo en vivo no da nada, el mapa avisa y no usa el de una corrida
   vieja.
7. Un cambio del radio DURO/BLANDO se ve en el mapa; la ayuda de la vista
   Preferida describe la regla actual.
"""

from __future__ import annotations

import pytest
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine
from streamlit.testing.v1 import AppTest

from src.services.asignacion_aulas_helpers import (
    nombre_prueba_iis,
    texto_no_probados_con_causa,
)
from src.ui import asignacion_resultado_ui as ui


# ------------------------------------------------- 2 · textos del diagnóstico

def test_las_combinaciones_se_traducen_con_su_eje():
    assert nombre_prueba_iis("Grupo X + sin_forzar_misma_sede") == (
        "Grupo X + sin forzar misma sede por comisión"
    )
    assert nombre_prueba_iis("Grupo X + margen_cero") == (
        "Grupo X + margen entre sedes en 0"
    )


def test_el_aviso_de_no_probados_usa_palabras():
    texto = texto_no_probados_con_causa(["R8 · Ingenieria Civil", "R11"])
    assert "restricción de sede · Ingenieria Civil, sedes consecutivas" in texto
    assert "R8" not in texto and "R11" not in texto
    assert "No probado por tiempo" in texto


def test_sin_pruebas_pendientes_no_agrega_nada():
    assert texto_no_probados_con_causa([]) == ""


def test_con_corrida_sin_causa_el_aviso_de_no_probados_no_se_repite(tmp_path):
    """Sin causa principal, `texto_sin_causa_iis` ya lista lo no probado:
    `error_message` no lo repite (ni muestra "R8" crudo)."""
    from tests.test_iis_presupuesto import _seed_materia_con_particion_imposible
    from src.services.asignacion_aulas_service import LPConfig, run_lp

    eng = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(eng)
    with Session(eng) as s:
        _seed_materia_con_particion_imposible(s)
        run = run_lp(s, "plan-1", LPConfig(
            timeout_seconds=30, iis_presupuesto_seconds=0,
        ))
    mensaje = run.error_message or ""
    assert mensaje.count("No probado por tiempo") <= 1
    assert "R8," not in mensaje and "R11," not in mensaje


# --------------------------------------------- 5 · Ocupación sin falso verde

def test_ratio_de_celda_en_ocupacion_no_toca_el_1_a_1():
    assert ui.ratio_de_celda(1, 1.0, "ocupacion") == 1.0


def test_ratio_de_celda_en_saturacion_si_aplica_la_regla():
    assert ui.ratio_de_celda(1, 1.0, "saturacion") <= 0.8


# ----------------------------------- 1, 6, 7 · panel con grupos DURO y BLANDO

def _script_panel(db_path: str, todo_virtual: bool) -> None:
    import json
    from datetime import date

    from sqlmodel import Session, SQLModel, create_engine

    from src.database.models import AulaDB, LPRunDB, MateriaDB, SedeDB
    from src.services.grupo_materia_service import create_grupo
    from src.ui.asignacion_panel import render_panel
    from tests.test_asignacion_aulas_service import (
        _add_comision_horario, _add_materia_con_serie, _seed_basic,
    )

    engine = create_engine(f"sqlite:///{db_path}")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        if s.get(SedeDB, "S1") is None:
            ctx = _seed_basic(s)
            s.add(SedeDB(id="S2", nombre="Sede 2"))
            s.add_all([
                AulaDB(id="a1", sede_id="S1", codigo_aula="a1", nombre="A1", capacidad=30),
                AulaDB(id="a2", sede_id="S1", codigo_aula="a2", nombre="A2", capacidad=30),
                AulaDB(id="b1", sede_id="S2", codigo_aula="b1", nombre="B1", capacidad=30),
            ])
            s.commit()
            gd = create_grupo(s, "GD", sedes_duras=["S1"], modo_asignacion="DURO")
            gb = create_grupo(
                s, "GB", sedes_duras=["S1"],
                sedes_blandas_ordenadas=["S2", "S1"], modo_asignacion="BLANDO",
            )
            for codigo, grupo in (("MD", gd), ("MB", gb)):
                _add_materia_con_serie(s, codigo, ctx["ciclo"], esperados=20)
                mat = s.get(MateriaDB, codigo)
                mat.grupo_id = grupo.id
                mat.virtual = todo_virtual
                s.add(mat)
                s.commit()
                _add_comision_horario(s, "plan-1", codigo, "Lunes", 8, 10)
            s.add(LPRunDB(
                plan_cursada_id="plan-1", fecha_desde=date(2026, 3, 9),
                status="optimal",
                # Mapa viejo de una corrida anterior: no tiene que usarse.
                details_json=json.dumps({"heatmap_por_sede": {
                    "sedes": [{"sede_id": "S1", "sede_nombre": "VIEJA",
                               "n_aulas_teoricas": 1, "n_aulas_laboratorio": 0,
                               "tiene_demanda": True}],
                    "dias": [], "slots": [], "data": {},
                }}),
            ))
            s.commit()
        render_panel(s, "plan-1", "asig")


@pytest.fixture(autouse=True)
def _base_de_prueba(tmp_path, monkeypatch):
    """El fragmento del mapa y el inspector abren su propia sesión."""
    import src.database.connection as conexion

    engine = create_engine(f"sqlite:///{tmp_path / 'db.sqlite'}")

    def _sesion():
        with Session(engine) as s:
            yield s

    monkeypatch.setattr(conexion, "get_session", _sesion)


def _abrir(tmp_path, todo_virtual: bool = False) -> AppTest:
    at = AppTest.from_function(
        _script_panel, args=(str(tmp_path / "db.sqlite"), todo_virtual),
        default_timeout=90,
    )
    at.run()
    assert not at.exception, at.exception
    return at


def _encabezado(at: AppTest, sede: str) -> str:
    return next(e.label for e in at.expander if sede in e.label and "peor" in e.label)


def _radio_de_grupo(at: AppTest, nombre: str):
    return next(
        r for r in at.radio
        if r.key.startswith("asig_modo_grupo_") and nombre in (r.label or "")
    )


def test_cambiar_el_radio_de_modo_cambia_el_mapa(tmp_path):
    at = _abrir(tmp_path)
    at.radio(key="asig_res_heatsede_vista").set_value("dura").run()
    # GB en BLANDO: sólo MD (DURO) cuenta como Dura en S1: 1 de 2 aulas.
    assert "peor 1/2" in _encabezado(at, "Sede Test")
    grupos = [r for r in at.radio if r.key.startswith("asig_modo_grupo_")]
    assert len(grupos) == 2
    for r in grupos:
        r.set_value("DURO")
    at.run()
    # Con los dos en DURO, las dos materias son Dura en S1: 2/2.
    assert "peor 2/2" in _encabezado(at, "Sede Test")


def test_la_ayuda_de_la_vista_describe_la_sede_preferida_actual(tmp_path):
    at = _abrir(tmp_path)
    ayuda = at.radio(key="asig_res_heatsede_vista").help
    assert "lab-first" not in ayuda
    assert "lista blanda" in ayuda
    # D-099: Dura y Total son condiciones de factibilidad; Preferida es el
    # "plan feliz" y no cuenta las clases sin sede preferida.
    assert "no suman" in ayuda
    assert "condición" in ayuda


def test_con_el_mapa_en_vivo_vacio_avisa_y_no_usa_el_de_la_corrida(tmp_path):
    at = _abrir(tmp_path, todo_virtual=True)
    textos = " ".join(i.value for i in at.info)
    assert "no tiene horarios presenciales" in textos
    assert "asig_res_heatsede_vista" not in {r.key for r in at.radio}
    assert not any("VIEJA" in e.label for e in at.expander)


# ---------------------------------------------- 1 · el inspector y los modos

def test_el_inspector_usa_los_modos_que_recibe(tmp_path, monkeypatch):
    recibidos: list = []

    def _grabar(heatmap_sede, plan_id, key_ns, modos_por_grupo=None):
        recibidos.append(modos_por_grupo)

    monkeypatch.setattr(ui, "_render_inspector_franja", _grabar)
    at = AppTest.from_function(
        _script_panel, args=(str(tmp_path / "db.sqlite"), False),
        default_timeout=90,
    )
    at.session_state["asig_res_ver_detalle_toggle"] = True
    at.run()
    assert not at.exception, at.exception
    assert recibidos, "el panel no llamó al inspector"
    assert set(recibidos[-1].values()) == {"DURO", "BLANDO"}


# ------------------------------------------------ 3 · sin "Aplicar desde"

def _script_form(db_path: str) -> None:
    import streamlit as st
    from sqlmodel import Session, create_engine

    from src.ui.asignacion_panel import _render_config_form
    from tests.test_asignacion_panel_modos import _preparar_base

    _preparar_base(db_path, False)
    with Session(create_engine(f"sqlite:///{db_path}")) as s:
        st.session_state["config"] = _render_config_form(s, "p1", "asig")


def test_el_formulario_no_tiene_aplicar_desde_la_fecha(tmp_path):
    at = AppTest.from_function(
        _script_form, args=(str(tmp_path / "db.sqlite"),), default_timeout=60,
    )
    at.run()
    assert not at.exception
    assert not [d for d in at.date_input]
    assert "Aplicar desde la fecha" not in " ".join(
        [str(w.label) for w in at.date_input] + [m.value for m in at.markdown]
    )


def test_la_corrida_queda_sin_fecha_explicita(tmp_path):
    at = AppTest.from_function(
        _script_form, args=(str(tmp_path / "db.sqlite"),), default_timeout=60,
    )
    at.run()
    boton = next(b for b in at.button if "Asignar aulas" in (b.label or ""))
    boton.click().run()
    config = at.session_state["config"]
    assert config is not None
    assert config.fecha_desde is None


def test_el_panel_ya_no_menciona_aplicar_desde_la_fecha():
    """Ni el campo del formulario ni la fila de "Configuración aplicada"."""
    from tests.test_mapa_saturacion_textos import RAIZ, _textos_de_pantalla

    ruta = RAIZ / "src" / "ui" / "asignacion_panel.py"
    assert [
        n for n, t in _textos_de_pantalla(ruta)
        if t.strip() == "Aplicar desde la fecha"
    ] == []
