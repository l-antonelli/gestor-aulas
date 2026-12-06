"""Hallazgo H5 (auditoría de comisiones, D-038/D-039): borrar un cronograma
dejaba sus comisiones (``ComisionDB.schedule_id``) en la base. En la base de
demo había 186 huérfanas y 2 planes apuntando a un cronograma que ya no existe.

Regla: ``delete_schedule`` borra también las comisiones del cronograma, sin
tocar las de otros cronogramas ni las de los planes (que son independientes).
"""
from datetime import date, time

import pytest
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from src.database.models import (
    CicloDB, ComisionDB, MateriaDB, PlanificacionCursadaDB, ScheduleDB,
    ScheduleEntryDB,
)
from src.services.comision_service import (
    create_comision_for_plan, create_comision_for_schedule,
)
from src.services.schedule_service import delete_schedule

MAT = "MAT101"


@pytest.fixture(name="session")
def session_fixture():
    eng = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(eng)
    with Session(eng) as s:
        s.add(CicloDB(
            id="2026-1C", anio=2026, numero=1,
            fecha_inicio=date(2026, 3, 1), fecha_fin=date(2026, 7, 1),
        ))
        s.add(MateriaDB(codigo=MAT, nombre="Cálculo I", horas_semanales=4, cupo=40))
        for sid in ("s1", "s2"):
            s.add(ScheduleDB(
                id=sid, ciclo_id="2026-1C", nombre=sid,
                fecha_upload=date(2026, 1, 1),
            ))
        s.commit()
        yield s


def _con_comisiones(session, sid: str, n: int):
    for i in range(1, n + 1):
        c = create_comision_for_schedule(session, sid, MAT, numero=i)
        session.add(ScheduleEntryDB(
            id=f"{sid}-e{i}", schedule_id=sid, codigo_materia=MAT, dia="Lunes",
            hora_inicio=time(8, 0), hora_fin=time(10, 0), comision_id=c.id,
        ))
    session.commit()


def _de(session, sid):
    return session.exec(
        select(ComisionDB).where(ComisionDB.schedule_id == sid)
    ).all()


def test_borrar_el_cronograma_borra_sus_comisiones(session):
    _con_comisiones(session, "s1", 3)
    delete_schedule(session, "s1")
    assert _de(session, "s1") == []
    assert session.get(ScheduleDB, "s1") is None
    assert session.exec(select(ScheduleEntryDB)).all() == []


def test_no_toca_las_comisiones_de_otro_cronograma(session):
    _con_comisiones(session, "s1", 2)
    _con_comisiones(session, "s2", 2)
    delete_schedule(session, "s1")
    assert len(_de(session, "s2")) == 2
    assert len(session.exec(select(ScheduleEntryDB)).all()) == 2


def test_no_toca_las_comisiones_de_un_plan_generado_desde_ese_cronograma(session):
    _con_comisiones(session, "s1", 2)
    session.add(PlanificacionCursadaDB(
        id="p1", nombre="Plan", ciclo_id="2026-1C", schedule_id="s1",
    ))
    session.commit()
    create_comision_for_plan(session, "p1", MAT, numero=1)
    delete_schedule(session, "s1")
    quedan = session.exec(
        select(ComisionDB).where(ComisionDB.plan_cursada_id == "p1")
    ).all()
    assert len(quedan) == 1


def test_borrar_un_cronograma_sin_comisiones_no_falla(session):
    delete_schedule(session, "s1")
    assert session.get(ScheduleDB, "s1") is None
