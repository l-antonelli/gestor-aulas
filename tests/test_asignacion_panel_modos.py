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

    from src.ui.asignacion_panel import _render_check_factibilidad, _render_config_form
    from tests.test_asignacion_panel_modos import _preparar_base

    _preparar_base(db_path, con_corrida)
    engine = create_engine(f"sqlite:///{db_path}")
    with Session(engine) as s:
        st.session_state["config"] = _render_config_form(s, "p1", "asig")
        # El chequeo vive en su propio expander, después del formulario (hallazgo 9).
        _render_check_factibilidad(s, "p1", "asig")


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


def _preparar_r11(db_path: str) -> None:
    """Dos materias del mismo año de una carrera, en horarios seguidos del lunes,
    cuyos grupos tienen sedes duras distintas: en DURO no hay sede común (R11),
    en BLANDO sí."""
    from datetime import date

    from sqlmodel import Session, SQLModel, create_engine

    from src.database.models import (
        AulaDB, CarreraDB, CicloPlanVersionDB, GrupoMateriaDB, GrupoMateriaSedeDB,
        MateriaDB, PlanCarreraVersionDB, PlanEstudioDB, SedeDB,
    )
    from tests.test_asignacion_aulas_service import (
        _add_comision_horario, _add_materia_con_serie, _seed_basic,
    )

    engine = create_engine(f"sqlite:///{db_path}")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        if s.get(SedeDB, "S1") is not None:
            return
        ctx = _seed_basic(s)
        s.add(SedeDB(id="S2", nombre="Otra sede"))
        s.add_all([
            GrupoMateriaDB(id="GA", nombre="Grupo A", modo_asignacion="BLANDO"),
            GrupoMateriaDB(id="GB", nombre="Grupo B", modo_asignacion="BLANDO"),
            GrupoMateriaSedeDB(grupo_id="GA", sede_id="S1", tipo="DURO", orden=0),
            GrupoMateriaSedeDB(grupo_id="GB", sede_id="S2", tipo="DURO", orden=0),
            CarreraDB(codigo="C1", nombre="Carrera 1"),
            PlanCarreraVersionDB(id="pv1", carrera_codigo="C1", nombre="Plan",
                                 fecha_creacion=date(2026, 1, 1), active=True),
            CicloPlanVersionDB(ciclo_id=ctx["ciclo"].id, plan_version_id="pv1"),
            AulaDB(id="a1", sede_id="S1", codigo_aula="a1", nombre="Aula 1", capacidad=30),
            AulaDB(id="a2", sede_id="S2", codigo_aula="a2", nombre="Aula 2", capacidad=30),
        ])
        s.commit()
        for codigo, grupo in (("MA", "GA"), ("MB", "GB")):
            _add_materia_con_serie(s, codigo, ctx["ciclo"], esperados=20)
            mat = s.get(MateriaDB, codigo)
            mat.grupo_id = grupo
            s.add(mat)
            s.add(PlanEstudioDB(plan_version_id="pv1", materia_codigo=codigo,
                                carrera_codigo="C1", anio_plan=1, cuatrimestre_plan="1C"))
        s.commit()
        _add_comision_horario(s, "plan-1", "MA", "Lunes", 8, 10)
        _add_comision_horario(s, "plan-1", "MB", "Lunes", 10, 12)


def _script_r11(db_path: str) -> None:
    import streamlit as st
    from sqlmodel import Session, create_engine

    from src.ui.asignacion_panel import _render_check_factibilidad, _render_config_form
    from tests.test_asignacion_panel_modos import _preparar_r11

    _preparar_r11(db_path)
    engine = create_engine(f"sqlite:///{db_path}")
    with Session(engine) as s:
        st.session_state["config"] = _render_config_form(s, "plan-1", "asig")
        _render_check_factibilidad(s, "plan-1", "asig")


def _veredicto_del_chequeo(at: AppTest) -> str:
    return "\n".join(
        [e.value for e in at.error] + [e.value for e in at.success] + [e.value for e in at.markdown]
    )


class TestChequeoVeLosModosSinEnviarElFormulario:
    """H1 (D-067): el chequeo previo usa el modo que se ve en pantalla aunque no
    se haya apretado "Asignar aulas"."""

    def _abrir(self, tmp_path) -> AppTest:
        at = AppTest.from_function(
            _script_r11, args=(str(tmp_path / "db.sqlite"),), default_timeout=90,
        )
        at.run()
        assert not at.exception, at.exception
        return at

    def test_con_los_modos_guardados_en_blando_el_chequeo_pasa(self, tmp_path):
        at = self._abrir(tmp_path)
        at.button(key="asig_check_run").click().run()
        assert not at.exception, at.exception
        assert "El plan pasa las validaciones estructurales" in _veredicto_del_chequeo(at)

    def test_cambiar_un_radio_a_duro_se_ve_en_el_chequeo_sin_enviar(self, tmp_path):
        at = self._abrir(tmp_path)
        for gid in ("GA", "GB"):
            at.radio(key=f"asig_modo_grupo_{gid}").set_value("DURO")
        at.run()
        at.button(key="asig_check_run").click().run()
        assert not at.exception, at.exception
        texto = _veredicto_del_chequeo(at)
        assert "bloqueo(s) detectado(s)" in texto
        assert "margen intersede" in texto

    def test_los_radios_de_modo_no_estan_dentro_del_formulario(self, tmp_path):
        """Dentro de `st.form` el valor no llega a `session_state` hasta enviar:
        por eso el chequeo no los veía."""
        at = self._abrir(tmp_path)
        assert at.radio(key="asig_modo_grupo_GA") is not None
        formularios = [b for b in at.main if getattr(b, "type", "") == "form"]
        dentro = []
        for f in formularios:
            dentro += [r.key for r in f.radio]
        assert "asig_modo_grupo_GA" not in dentro


class TestResultadoDelChequeoViejo:
    """N1 (D-067): si cambia un modo después de chequear, el resultado anterior
    no queda en pantalla como si valiera para los modos nuevos."""

    def _abrir(self, tmp_path) -> AppTest:
        at = AppTest.from_function(
            _script_r11, args=(str(tmp_path / "db.sqlite"),), default_timeout=90,
        )
        at.run()
        assert not at.exception, at.exception
        return at

    def test_si_cambia_un_modo_el_resultado_anterior_se_borra_y_se_avisa(self, tmp_path):
        at = self._abrir(tmp_path)
        at.button(key="asig_check_run").click().run()
        assert "El plan pasa las validaciones estructurales" in _veredicto_del_chequeo(at)

        at.radio(key="asig_modo_grupo_GA").set_value("DURO")
        at.radio(key="asig_modo_grupo_GB").set_value("DURO")
        at.run()

        texto = _veredicto_del_chequeo(at)
        assert "El plan pasa las validaciones estructurales" not in texto
        assert any("cambiaste el modo" in i.value.lower() for i in at.info), [i.value for i in at.info]

    def test_sin_cambios_el_resultado_se_conserva(self, tmp_path):
        at = self._abrir(tmp_path)
        at.button(key="asig_check_run").click().run()
        at.run()
        assert "El plan pasa las validaciones estructurales" in _veredicto_del_chequeo(at)
        assert not any("cambiaste el modo" in i.value.lower() for i in at.info)

    def test_volver_a_chequear_muestra_el_resultado_de_los_modos_nuevos(self, tmp_path):
        at = self._abrir(tmp_path)
        at.button(key="asig_check_run").click().run()
        for gid in ("GA", "GB"):
            at.radio(key=f"asig_modo_grupo_{gid}").set_value("DURO")
        at.run()
        at.button(key="asig_check_run").click().run()
        assert "bloqueo(s) detectado(s)" in _veredicto_del_chequeo(at)
        assert not any("cambiaste el modo" in i.value.lower() for i in at.info)
