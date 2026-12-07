"""El panel del asignador y el chequeo previo leen el modo de cada grupo (D-061, D-065).

Antes los radios de modo salían de la última corrida (`lp_runs`) y el chequeo de
factibilidad no recibía ningún modo (R1-01: falso 🔴 con 25 bloqueos R11 sobre un
plan que después resolvía). Ahora el modo vive en el grupo: el panel lo precarga
aunque no haya corridas, y el chequeo usa los valores de los radios.

También cubre R1-06: el formulario no muestra el aviso de Streamlit por un widget
con `value=` y estado de sesión a la vez.
"""

from __future__ import annotations

import pytest
from streamlit.elements.lib import policies
from streamlit.testing.v1 import AppTest


@pytest.fixture(autouse=True)
def _aviso_de_streamlit_visible(monkeypatch):
    """Streamlit muestra el aviso "created with a default value but also had
    its value set via the Session State API" una sola vez por proceso y se
    marca en una global: sin esto el test depende de qué corrió antes."""
    monkeypatch.setattr(policies, "_shown_default_value_warning", False)


def _preparar_base(db_path: str, con_corrida: bool) -> None:
    from datetime import date

    from sqlmodel import Session, SQLModel, create_engine

    from src.database.models import (
        CicloDB, GrupoMateriaDB, LPRunDB, PlanificacionCursadaDB,
    )

    engine = create_engine(f"sqlite:///{db_path}")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        if s.get(CicloDB, "2026-1C") is not None:
            return
        s.add(CicloDB(id="2026-1C", anio=2026, numero=1,
                      fecha_inicio=date(2026, 3, 1), fecha_fin=date(2026, 7, 1)))
        s.add(PlanificacionCursadaDB(id="p1", nombre="Plan", ciclo_id="2026-1C"))
        s.add(GrupoMateriaDB(id="g-blando", nombre="Grupo B", modo_asignacion="BLANDO"))
        s.add(GrupoMateriaDB(id="g-duro", nombre="Grupo D", modo_asignacion="DURO"))
        s.commit()
        if con_corrida:
            import json
            s.add(LPRunDB(
                plan_cursada_id="p1", fecha_desde=date(2026, 3, 1), status="optimal",
                details_json=json.dumps({"veredicto": {"restricciones_activas": {
                    "lambda_over": 25.0, "lambda_under": 1.0, "lambda_sede_pref": 15.0,
                    "tol_over": 0.10, "tol_under": 0.35,
                    "margen_min_intersede_minutos": 30,
                    "forzar_misma_sede_por_comision": True,
                    "respetar_ediciones_manuales": True,
                    "timeout_seconds": 300,
                    "modos_por_grupo": {"g-blando": "BLANDO", "g-duro": "DURO"},
                }}}),
            ))
            s.commit()


def _script_form(db_path: str, con_corrida: bool) -> None:
    import streamlit as st
    from sqlmodel import Session, create_engine

    from src.ui.asignacion_panel import _render_config_form
    from tests.test_asignacion_panel_modos import _preparar_base

    _preparar_base(db_path, con_corrida)
    engine = create_engine(f"sqlite:///{db_path}")
    with Session(engine) as s:
        st.session_state["config"] = _render_config_form(s, "p1", "asig")


def _abrir(tmp_path, con_corrida: bool) -> AppTest:
    at = AppTest.from_function(
        _script_form, args=(str(tmp_path / "db.sqlite"), con_corrida), default_timeout=60,
    )
    at.run()
    assert not at.exception
    return at


def _radio(at: AppTest, grupo_id: str):
    return next(r for r in at.radio if r.key == f"asig_modo_grupo_{grupo_id}")


class TestRadiosDeModo:
    def test_sin_corridas_los_radios_traen_el_modo_del_grupo(self, tmp_path):
        at = _abrir(tmp_path, con_corrida=False)
        assert _radio(at, "g-blando").value == "BLANDO"
        assert _radio(at, "g-duro").value == "DURO"

    def test_con_corrida_los_radios_siguen_el_modo_del_grupo(self, tmp_path):
        """El grupo manda: se cambió el modo del grupo después de la corrida."""
        from sqlmodel import Session, create_engine

        from src.database.models import GrupoMateriaDB

        _preparar_base(str(tmp_path / "db.sqlite"), con_corrida=True)
        engine = create_engine(f"sqlite:///{tmp_path / 'db.sqlite'}")
        with Session(engine) as s:
            g = s.get(GrupoMateriaDB, "g-duro")
            g.modo_asignacion = "BLANDO"
            s.add(g)
            s.commit()
        at = _abrir(tmp_path, con_corrida=True)
        assert _radio(at, "g-duro").value == "BLANDO"


class TestSinAvisoDeStreamlit:
    def test_el_formulario_no_muestra_el_aviso_de_valor_por_defecto(self, tmp_path):
        at = _abrir(tmp_path, con_corrida=True)
        textos = [w.value for w in at.warning] + [e.value for e in at.exception]
        assert not any("created with a default value" in str(t) for t in textos), textos


class TestChequeoPrevioUsaLosModos:
    def test_modos_efectivos_toma_los_radios_y_cae_al_modo_del_grupo(self, tmp_path):
        from sqlmodel import Session, create_engine

        from src.ui.asignacion_panel import _modos_efectivos

        _preparar_base(str(tmp_path / "db.sqlite"), con_corrida=False)
        engine = create_engine(f"sqlite:///{tmp_path / 'db.sqlite'}")
        with Session(engine) as s:
            # Sin radios en el estado: modo guardado en el grupo.
            assert _modos_efectivos(s, "asig", {}) == {
                "g-blando": "BLANDO", "g-duro": "DURO",
            }
            # Con el radio de un grupo cambiado en el formulario: gana el radio.
            estado = {"asig_modo_grupo_g-duro": "BLANDO"}
            assert _modos_efectivos(s, "asig", estado) == {
                "g-blando": "BLANDO", "g-duro": "BLANDO",
            }
            # Un valor ajeno en el estado no se cuela.
            assert _modos_efectivos(
                s, "asig", {"asig_modo_grupo_g-duro": "MEDIO"},
            )["g-duro"] == "DURO"


def _script_editor(db_path: str) -> None:
    import streamlit as st
    from sqlmodel import Session, create_engine, select

    from src.database.models import CarreraDB, SedeDB
    from src.ui.asignacion_panel import _render_config_form  # noqa: F401
    from src.ui.grupo_materia_editor import _render_editor_grupo
    from tests.test_asignacion_panel_modos import _preparar_base

    _preparar_base(db_path, False)
    engine = create_engine(f"sqlite:///{db_path}")
    st.session_state["grupo_materia_seleccionado"] = "g-duro"
    with Session(engine) as s:
        sedes = list(s.exec(select(SedeDB)).all())
        carreras = list(s.exec(select(CarreraDB)).all())
        _render_editor_grupo(s, sedes, carreras)


class TestEditorDeGrupo:
    def test_el_editor_guarda_el_modo_del_grupo(self, tmp_path):
        from sqlmodel import Session, create_engine

        from src.database.models import GrupoMateriaDB

        db = str(tmp_path / "db.sqlite")
        at = AppTest.from_function(_script_editor, args=(db,), default_timeout=60)
        at.run()
        assert not at.exception
        radio = next(r for r in at.radio if r.key == "grupo_modo_g-duro")
        assert radio.value == "DURO"
        radio.set_value("BLANDO").run()
        next(b for b in at.button if b.key == "save_g-duro").click().run()
        assert not at.exception
        with Session(create_engine(f"sqlite:///{db}")) as s:
            assert s.get(GrupoMateriaDB, "g-duro").modo_asignacion == "BLANDO"


class TestValoresDeFabricaDelInforme:
    """D-065: sin corridas previas el formulario arranca con los criterios
    del informe (Tabla 9), no con los de antes del informe."""

    def test_lpconfig_trae_los_valores_del_informe(self):
        from src.services.asignacion_aulas_service import LPConfig

        cfg = LPConfig()
        assert (cfg.lambda_over, cfg.lambda_under, cfg.lambda_sede_pref) == (25.0, 1.0, 15.0)
        assert (cfg.tol_over, cfg.tol_under) == (0.10, 0.35)
        assert cfg.forzar_misma_sede_por_comision is True
        assert cfg.margen_min_intersede_minutos == 30

    def test_el_formulario_sin_corridas_arranca_con_esos_valores(self, tmp_path):
        at = _abrir(tmp_path, con_corrida=False)
        numeros = {n.key: n.value for n in at.number_input}
        assert numeros["asig_lover"] == 25.0
        assert numeros["asig_lunder"] == 1.0
        assert numeros["asig_lsede"] == 15.0
        assert numeros["asig_margen_intersede"] == 30
        sliders = {s.key: s.value for s in at.slider}
        assert sliders["asig_tover"] == 0.10
        assert sliders["asig_tunder"] == 0.35
        toggles = {t.key: t.value for t in at.toggle}
        assert toggles["asig_forzar_misma_sede"] is True
        assert toggles["asig_respetar"] is True
        assert toggles["asig_strict_r5"] is True


class TestDescartarEnElEditorDeGrupo:
    """H4 (D-067): "↺ Descartar" también revierte el radio "Modo al asignar"."""

    def test_descartar_vuelve_el_radio_al_modo_guardado(self, tmp_path):
        db = str(tmp_path / "db.sqlite")
        at = AppTest.from_function(_script_editor, args=(db,), default_timeout=60)
        at.run()
        next(r for r in at.radio if r.key == "grupo_modo_g-duro").set_value("BLANDO").run()
        assert next(r for r in at.radio if r.key == "grupo_modo_g-duro").value == "BLANDO"
        next(b for b in at.button if b.key == "reset_g-duro").click().run()
        assert not at.exception
        assert next(r for r in at.radio if r.key == "grupo_modo_g-duro").value == "DURO"
