"""Textos chicos que se veían mal en la demo (R1-08).

- El Inicio ya no anuncia una "Navegación jerárquica" que no existe.
- Las pantallas de Ciclos y de planes de materia dicen "Gestión" y "Año" con
  su tilde.
- En Dictados el resumen "El ciclo no coincide con el plan" aparece una vez,
  no dos seguidas.
"""

from __future__ import annotations

import uuid
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy.pool import NullPool
from sqlmodel import Session, SQLModel, create_engine
from streamlit.testing.v1 import AppTest

from src.database import connection
from src.database.models import (
    CarreraDB, CicloDB, CicloPlanVersionDB, MateriaDB, PlanCarreraVersionDB,
    PlanEstudioDB, SedeDB,
)

RAIZ = Path(__file__).resolve().parents[1]
CICLOS = str(RAIZ / "app" / "pages" / "4_📆_Ciclos.py")
INICIO = str(RAIZ / "app" / "main.py")


@pytest.fixture
def base_temporal(tmp_path, monkeypatch):
    eng = create_engine(
        f"sqlite:///{tmp_path / 'textos.db'}",
        poolclass=NullPool, connect_args={"check_same_thread": False},
    )
    SQLModel.metadata.create_all(eng)
    monkeypatch.setattr(connection, "engine", eng)
    with Session(eng) as s:
        s.add(SedeDB(id=str(uuid.uuid4()), nombre="Sede de prueba"))
        s.add(CarreraDB(codigo="K", nombre="Carrera K"))
        pv = PlanCarreraVersionDB(
            id=str(uuid.uuid4()), carrera_codigo="K", nombre="Plan 1",
            fecha_creacion=date(2025, 1, 1),
        )
        s.add(pv)
        s.add(MateriaDB(codigo="M1", nombre="Materia 1", periodo="cuatrimestral", active=True))
        s.flush()
        s.add(CicloDB(id="2026-1C", anio=2026, numero=1,
                      fecha_inicio=date(2026, 3, 10), fecha_fin=date(2026, 7, 5)))
        s.flush()
        s.add(CicloPlanVersionDB(ciclo_id="2026-1C", plan_version_id=pv.id))
        s.add(PlanEstudioDB(plan_version_id=pv.id, materia_codigo="M1",
                            carrera_codigo="K", anio_plan=1, cuatrimestre_plan="1C"))
        s.commit()  # sin crear los dictados: falta 1 respecto del plan
    return eng


def _todo_el_texto(at: AppTest) -> str:
    partes = [e.value for e in at.markdown] + [e.value for e in at.title]
    partes += [e.value for e in at.warning] + [e.value for e in at.caption]
    partes += [e.value for e in at.subheader] + [e.value for e in at.header]
    return "\n".join(partes)


def test_el_inicio_no_anuncia_navegacion_jerarquica(base_temporal):
    at = AppTest.from_file(INICIO, default_timeout=60)
    at.run()
    assert not at.exception, at.exception
    texto = _todo_el_texto(at)
    assert "Bienvenido" in texto
    assert "Navegación jerárquica" not in texto


def test_ciclos_dice_gestion_y_anio_con_tilde(base_temporal):
    at = AppTest.from_file(CICLOS, default_timeout=120)
    at.run()
    assert not at.exception, at.exception
    assert any("Gestión de Ciclos Lectivos" in t.value for t in at.title)
    assert any(n.label == "Año" for n in at.number_input)
    assert "Anio" not in [n.label for n in at.number_input]
    columnas = list(at.dataframe[0].value.columns)
    assert "Año" in columnas and "Anio" not in columnas
    assert "Descripción" in columnas and "Descripcion" not in columnas


def test_el_resumen_de_dictados_no_se_repite(base_temporal):
    at = AppTest.from_file(CICLOS, default_timeout=120)
    at.run()
    at.selectbox(key="sel_ciclo_dictados").select("2026-1C")
    at.run()
    assert not at.exception, at.exception
    texto = _todo_el_texto(at)
    assert texto.count("El ciclo no coincide con el plan") == 1
