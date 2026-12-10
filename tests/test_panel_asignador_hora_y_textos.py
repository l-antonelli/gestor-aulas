"""Hora local de la corrida, fecha por defecto y textos del panel del
asignador (hallazgos 5, 12 y 13 de la revisión, 2026-12-09).

- 5: la corrida guarda `run_at` en UTC y la pantalla lo mostraba tal cual:
  una corrida de las 14:23 hora argentina figuraba como 17:23.
- 13: "Aplicar desde la fecha" arrancaba en hoy aunque el ciclo ya estuviera
  cursado.
- 12: λ, R4, R10, "pigeonhole" y "Hall" en los textos de pantalla.
"""

from __future__ import annotations

import time
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine
from streamlit.testing.v1 import AppTest

from src.services.tiempo import formatear_hora_local, utc_a_local
from tests.test_mapa_saturacion_textos import JERGA, RAIZ, _textos_de_pantalla

BUENOS_AIRES = ZoneInfo("America/Argentina/Buenos_Aires")
sin_tzset = pytest.mark.skipif(
    not hasattr(time, "tzset"), reason="time.tzset no existe en Windows",
)


@pytest.fixture
def zona_argentina(monkeypatch):
    """La zona horaria del equipo = Buenos Aires (como la PC de la demo)."""
    monkeypatch.setenv("TZ", "America/Argentina/Buenos_Aires")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


# ------------------------------------------------------------------ hallazgo 5

def test_utc_a_local_resta_las_tres_horas_de_argentina():
    local = utc_a_local(datetime(2026, 12, 9, 17, 29), BUENOS_AIRES)
    assert (local.hour, local.minute) == (14, 29)


def test_utc_a_local_toma_el_valor_sin_zona_como_utc():
    sin_zona = utc_a_local(datetime(2026, 12, 9, 0, 30), BUENOS_AIRES)
    assert sin_zona.day == 8 and sin_zona.hour == 21


def test_formatear_hora_local_formato_de_la_pantalla():
    assert formatear_hora_local(
        datetime(2026, 12, 9, 17, 29), BUENOS_AIRES,
    ) == "2026-12-09 14:29"


@sin_tzset
def test_sin_zona_explicita_usa_la_del_equipo(zona_argentina):
    assert formatear_hora_local(datetime(2026, 12, 9, 17, 29)) == "2026-12-09 14:29"


def _script_resumen() -> None:
    from datetime import date, datetime

    from src.database.models import LPRunDB
    from src.ui.asignacion_panel import _render_summary

    _render_summary(LPRunDB(
        plan_cursada_id="p1", fecha_desde=date(2026, 3, 1), status="optimal",
        run_at=datetime(2026, 12, 9, 17, 29), details_json="{}",
    ))


@sin_tzset
def test_el_resumen_de_la_corrida_muestra_la_hora_local(zona_argentina):
    at = AppTest.from_function(_script_resumen, default_timeout=60)
    at.run()
    assert not at.exception
    texto = " ".join(m.value for m in at.markdown)
    assert "2026-12-09 14:29" in texto
    assert "17:29" not in texto


@sin_tzset
def test_las_metricas_muestran_la_hora_local_de_la_ultima_corrida(zona_argentina):
    from src.database.models import LPRunDB
    from src.services.metricas_calidad_service import compute_metricas_calidad
    from tests.test_metricas_calidad_service import _seed_plan

    eng = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(eng)
    with Session(eng) as s:
        _seed_plan(s)
        s.add(LPRunDB(
            plan_cursada_id="plan-1", fecha_desde=date(2026, 3, 9),
            status="optimal", run_at=datetime(2026, 12, 9, 17, 29),
            details_json="{}",
        ))
        s.commit()
        m = compute_metricas_calidad(s, "plan-1")
    assert m.lp.fecha_ultima_corrida == "2026-12-09 14:29"


# ----------------------------------------------------------------- hallazgo 13

def _script_form(db_path: str) -> None:
    from sqlmodel import Session, create_engine

    from src.ui.asignacion_panel import _render_config_form
    from tests.test_asignacion_panel_modos import _preparar_base

    _preparar_base(db_path, False)
    with Session(create_engine(f"sqlite:///{db_path}")) as s:
        _render_config_form(s, "p1", "asig")


def test_aplicar_desde_arranca_en_el_inicio_del_ciclo(tmp_path):
    at = AppTest.from_function(
        _script_form, args=(str(tmp_path / "db.sqlite"),), default_timeout=60,
    )
    at.run()
    assert not at.exception
    campo = next(d for d in at.date_input if d.key == "asig_fecha_desde")
    # El ciclo de la base de prueba es 2026-1C: 1/3/2026 al 1/7/2026.
    assert campo.value == date(2026, 3, 1)


# ----------------------------------------------------------------- hallazgo 12

def test_los_textos_de_pantalla_del_panel_no_tienen_jerga():
    ruta = RAIZ / "src" / "ui" / "asignacion_panel.py"
    con_jerga = [
        (n, t[:70]) for n, t in _textos_de_pantalla(ruta) if JERGA.search(t)
    ]
    assert con_jerga == []
