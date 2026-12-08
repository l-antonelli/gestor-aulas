"""Borrar un plan de cursada (R5-01 y R5-08 de la ronda 5 de revision-predemo).

- R5-08: al borrar un plan no deben quedar huérfanos sus corridas del LP,
  conflictos ignorados, validaciones ni la config de forecast.
- R5-01: la confirmación dice qué se borra (cuenta de dependientes).
"""
from datetime import date, time

import pytest
from sqlalchemy import event, text
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from src.database.models import (
    CicloDB, ClaseDB, ComisionDB, HorarioDB, IgnoredConflictDB, LPRunDB,
    MateriaDB, MateriaForecastConfigDB, PlanValidationDB,
    PlanificacionCursadaDB,
)
from src.services.plan_generation_service import (
    contar_dependientes_plan,
    delete_plan_cascade,
    texto_que_se_borra_del_plan,
)


@pytest.fixture(name="session")
def session_fixture():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _fk_on(dbapi_conn, _):  # claves foráneas activas, como en producción
        dbapi_conn.execute("PRAGMA foreign_keys=ON")

    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


def _armar_plan(session, plan_id: str, *, n_corridas: int = 1):
    """Plan con 2 comisiones, 3 horarios, 1 clase y todos sus dependientes."""
    session.add(MateriaDB(codigo="MAT101", nombre="Cálculo I"))
    if session.get(CicloDB, "2026-1C") is None:
        session.add(CicloDB(
            id="2026-1C", anio=2026, numero=1,
            fecha_inicio=date(2026, 3, 2), fecha_fin=date(2026, 7, 3),
        ))
    session.flush()
    session.add(PlanificacionCursadaDB(
        id=plan_id, nombre=f"Plan {plan_id}", ciclo_id="2026-1C",
    ))
    session.flush()
    for i in (1, 2):
        session.add(ComisionDB(
            id=f"{plan_id}-c{i}", materia_codigo="MAT101",
            plan_cursada_id=plan_id, comision_key=f"MAT101-{plan_id}-{i}",
            nombre=f"C{i}", numero=i, cupo=30,
        ))
    session.flush()
    for n, com in enumerate((f"{plan_id}-c1", f"{plan_id}-c1", f"{plan_id}-c2")):
        session.add(HorarioDB(
            id=f"{plan_id}-h{n}", comision_id=com, codigo_materia="MAT101",
            dia="Lunes", hora_inicio=time(8 + n, 0), hora_fin=time(9 + n, 0),
        ))
    session.flush()
    session.add(ClaseDB(
        id=f"{plan_id}-cl", plan_cursada_id=plan_id,
        horario_id=f"{plan_id}-h0", comision_id=f"{plan_id}-c1",
        fecha=date(2026, 3, 2), hora_inicio=time(8, 0), hora_fin=time(9, 0),
    ))
    session.add(IgnoredConflictDB(
        plan_cursada_id=plan_id, materia_a="A12", materia_b="A13",
    ))
    session.add(MateriaForecastConfigDB(
        plan_cursada_id=plan_id, materia_codigo="MAT101", cuatrimestre="1C",
    ))
    session.add(PlanValidationDB(
        plan_cursada_id=plan_id,
        comision_count_at_validation=2, horario_count_at_validation=3,
        n_materias=1, n_clases=0, total_horas=0.0, n_esperadas=0,
        n_cubiertas=0, n_faltantes=0,
    ))
    for k in range(n_corridas):
        session.add(LPRunDB(
            id=f"{plan_id}-run{k}", plan_cursada_id=plan_id, status="optimal",
            fecha_desde=date(2026, 3, 2),
        ))
    session.commit()


def _filas_con_plan(session, plan_id: str) -> dict[str, int]:
    return {
        "planes": len(session.exec(select(PlanificacionCursadaDB).where(
            PlanificacionCursadaDB.id == plan_id)).all()),
        "comisiones": len(session.exec(select(ComisionDB).where(
            ComisionDB.plan_cursada_id == plan_id)).all()),
        "clases": len(session.exec(select(ClaseDB).where(
            ClaseDB.plan_cursada_id == plan_id)).all()),
        "corridas": len(session.exec(select(LPRunDB).where(
            LPRunDB.plan_cursada_id == plan_id)).all()),
        "ignorados": len(session.exec(select(IgnoredConflictDB).where(
            IgnoredConflictDB.plan_cursada_id == plan_id)).all()),
        "validaciones": len(session.exec(select(PlanValidationDB).where(
            PlanValidationDB.plan_cursada_id == plan_id)).all()),
        "forecast": len(session.exec(select(MateriaForecastConfigDB).where(
            MateriaForecastConfigDB.plan_cursada_id == plan_id)).all()),
    }


class TestBorradoSinHuerfanos:
    def test_borra_todo_lo_que_cuelga_del_plan(self, session):
        _armar_plan(session, "p1", n_corridas=2)
        assert delete_plan_cascade(session, "p1") is True
        assert all(v == 0 for v in _filas_con_plan(session, "p1").values())

    def test_foreign_key_check_queda_vacio(self, session):
        _armar_plan(session, "p1")
        delete_plan_cascade(session, "p1")
        assert session.exec(text("PRAGMA foreign_key_check")).all() == []

    def test_no_toca_otro_plan(self, session):
        _armar_plan(session, "p1")
        _armar_plan_2 = "p2"
        session.add(PlanificacionCursadaDB(
            id=_armar_plan_2, nombre="Plan p2", ciclo_id="2026-1C",
        ))
        session.flush()
        session.add(LPRunDB(
            id="p2-run", plan_cursada_id="p2", status="optimal",
            fecha_desde=date(2026, 3, 2),
        ))
        session.add(IgnoredConflictDB(
            plan_cursada_id="p2", materia_a="A12", materia_b="A13",
        ))
        session.commit()
        delete_plan_cascade(session, "p1")
        otro = _filas_con_plan(session, "p2")
        assert otro["planes"] == 1 and otro["corridas"] == 1
        assert otro["ignorados"] == 1

    def test_plan_inexistente_devuelve_false(self, session):
        assert delete_plan_cascade(session, "no-existe") is False

    def test_commit_false_deja_la_transaccion_abierta(self, session):
        _armar_plan(session, "p1")
        delete_plan_cascade(session, "p1", commit=False)
        session.rollback()
        assert _filas_con_plan(session, "p1")["planes"] == 1


class TestCuentaYTexto:
    def test_cuenta_dependientes(self, session):
        _armar_plan(session, "p1", n_corridas=2)
        assert contar_dependientes_plan(session, "p1") == {
            "comisiones": 2, "horarios": 3, "clases": 1, "corridas": 2,
        }

    def test_texto_dice_el_plan_y_las_cifras(self):
        t = texto_que_se_borra_del_plan(
            "Plan v0",
            {"comisiones": 352, "horarios": 634, "clases": 0, "corridas": 1},
        )
        assert "**Plan v0**" in t
        assert "352 comisiones" in t and "634 horarios" in t
        assert "1 corrida" in t and "1 corridas" not in t
        assert "clase" not in t  # sin clases no se nombran
        assert "No se puede deshacer" in t

    def test_texto_singular(self):
        t = texto_que_se_borra_del_plan(
            "P", {"comisiones": 1, "horarios": 1, "clases": 1, "corridas": 0},
        )
        assert "1 comisión" in t and "1 horario" in t and "1 clase" in t
