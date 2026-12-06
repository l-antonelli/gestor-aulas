"""El selector de Recursado de Materias usa los mismos nombres que Ciclos (D-050, C9c)."""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from sqlalchemy.pool import NullPool
from sqlmodel import Session, SQLModel, create_engine
from streamlit.testing.v1 import AppTest

from src.database import connection
from src.database.models import CarreraDB, MateriaDB, SedeDB
from src.ui.dictado_etiquetas import REC_OPCIONES

PAGINA = str(Path(__file__).resolve().parent.parent / "app" / "pages" / "1_📚_Materias.py")


@pytest.fixture
def base_con_materia(tmp_path, monkeypatch):
    eng = create_engine(
        f"sqlite:///{tmp_path / 'materias.db'}",
        poolclass=NullPool, connect_args={"check_same_thread": False},
    )
    SQLModel.metadata.create_all(eng)
    monkeypatch.setattr(connection, "engine", eng)
    with Session(eng) as s:
        s.add(SedeDB(id=str(uuid.uuid4()), nombre="Sede de prueba"))
        s.add(CarreraDB(codigo="K", nombre="Carrera K"))
        s.add(MateriaDB(codigo="M1", nombre="Materia 1", periodo="cuatrimestral", active=True))
        s.commit()
    return eng


def _editar() -> AppTest:
    at = AppTest.from_file(PAGINA, default_timeout=120)
    at.session_state["edit_materia"] = "M1"
    at.run()
    assert not at.exception, at.exception
    return at


def test_el_selector_de_recursado_usa_los_nombres_de_ciclos(base_con_materia):
    at = _editar()
    sel = next(s for s in at.selectbox if s.label.startswith("Recursado"))
    assert list(sel.options) == REC_OPCIONES == ["Como la carrera", "Sí", "No"]
    assert sel.value == "Como la carrera"
