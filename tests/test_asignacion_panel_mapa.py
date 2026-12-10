"""El mapa de saturación se ve antes de la primera corrida y el chequeo de
factibilidad tiene su propio expander (hallazgos 1, 8 y 9 de la revisión del
asignador, 2026-12-09).

Antes el panel decía que el mapa servía para anticipar "antes de correr el
asignador" y, sin corrida, sólo mostraba "Corré la asignación arriba para ver
el detalle del mapa". El chequeo 🚦 vivía dentro del expander "Correr la
asignación" y, con una corrida hecha, quedaba escondido.
"""

from __future__ import annotations

import pytest
from sqlmodel import Session, create_engine
from streamlit.testing.v1 import AppTest


def _script_panel(db_path: str, con_corrida: bool) -> None:
    from datetime import date

    from sqlmodel import Session, SQLModel, create_engine

    from src.database.models import (
        AulaDB, LPRunDB, SedeDB,
    )
    from src.ui.asignacion_panel import render_panel
    from tests.test_asignacion_aulas_service import (
        _add_comision_horario, _add_materia_con_serie, _seed_basic,
    )

    engine = create_engine(f"sqlite:///{db_path}")
    SQLModel.metadata.create_all(engine)

    with Session(engine) as s:
        if s.get(SedeDB, "S1") is None:
            ctx = _seed_basic(s)
            s.add(AulaDB(id="a1", sede_id="S1", codigo_aula="a1",
                         nombre="A1", capacidad=30))
            s.commit()
            _add_materia_con_serie(s, "MAT", ctx["ciclo"], esperados=20)
            _add_comision_horario(s, "plan-1", "MAT", "Lunes", 8, 10)
            if con_corrida:
                s.add(LPRunDB(
                    plan_cursada_id="plan-1", fecha_desde=date(2026, 3, 9),
                    status="optimal", details_json="{}",
                ))
                s.commit()
        render_panel(s, "plan-1", "asig")


@pytest.fixture(autouse=True)
def _base_de_prueba(tmp_path, monkeypatch):
    """El fragmento del mapa abre su propia sesión con ``get_session``: se
    apunta a la base de prueba y se restaura al terminar cada test."""
    import src.database.connection as conexion

    engine = create_engine(f"sqlite:///{tmp_path / 'db.sqlite'}")

    def _sesion():
        with Session(engine) as s:
            yield s

    monkeypatch.setattr(conexion, "get_session", _sesion)


def _abrir(tmp_path, con_corrida: bool) -> AppTest:
    at = AppTest.from_function(
        _script_panel, args=(str(tmp_path / "db.sqlite"), con_corrida),
        default_timeout=60,
    )
    at.run()
    assert not at.exception
    return at


def _textos(at: AppTest) -> str:
    return " ".join(
        [m.value for m in at.markdown] + [c.value for c in at.caption]
        + [i.value for i in at.info]
    )


def test_sin_corrida_el_panel_incluye_el_mapa(tmp_path):
    at = _abrir(tmp_path, con_corrida=False)
    claves = {r.key for r in at.radio}
    assert "asig_res_heatsede_vista" in claves
    assert "Corré la asignación arriba para ver el detalle del mapa" not in _textos(at)


def test_sin_corrida_el_mapa_no_ofrece_ocupacion(tmp_path):
    at = _abrir(tmp_path, con_corrida=False)
    assert "asig_res_heatmap_modo" not in {r.key for r in at.radio}


def test_con_corrida_el_mapa_ofrece_saturacion_y_ocupacion(tmp_path):
    at = _abrir(tmp_path, con_corrida=True)
    modo = next(r for r in at.radio if r.key == "asig_res_heatmap_modo")
    assert len(modo.options) == 2


def test_el_chequeo_de_factibilidad_tiene_su_propio_expander(tmp_path):
    at = _abrir(tmp_path, con_corrida=True)
    etiquetas = [e.label for e in at.expander]
    assert any(e.startswith("🚦 Chequeo de factibilidad") for e in etiquetas)
    correr = next(e for e in at.expander if e.label.startswith("🚀 Correr"))
    assert "Chequeo de factibilidad estructural" not in " ".join(
        m.value for m in correr.markdown
    )


def test_el_texto_de_correr_manda_al_chequeo_de_abajo(tmp_path):
    at = _abrir(tmp_path, con_corrida=False)
    texto = _textos(at)
    assert "chequeo de factibilidad estructural abajo" in texto
    assert "chequeo de factibilidad estructural arriba" not in texto
