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
    ScheduleEntryDB, ScheduleValidationDB,
)
from tests.helpers_comision_plan import crear_comision_de_plan
from src.services.comision_service import (
    create_comision_for_schedule,
)
from src.services.schedule_service import (
    contar_planes_de_cronograma,
    delete_schedule,
    etiqueta_cronograma_origen,
)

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
    crear_comision_de_plan(session, "p1", MAT, numero=1)
    delete_schedule(session, "s1")
    quedan = session.exec(
        select(ComisionDB).where(ComisionDB.plan_cursada_id == "p1")
    ).all()
    assert len(quedan) == 1


def test_borrar_un_cronograma_sin_comisiones_no_falla(session):
    delete_schedule(session, "s1")
    assert session.get(ScheduleDB, "s1") is None


# --------------------------------------------------------------------------
# Corrección de la revisión independiente (D-041): validaciones, planes y
# etiqueta "cronograma borrado"
# --------------------------------------------------------------------------

def _validacion(sid: str, vid: str) -> ScheduleValidationDB:
    return ScheduleValidationDB(
        id=vid, schedule_id=sid, ciclo_id="2026-1C",
        entry_count_at_validation=0, n_materias=0, n_clases=0, total_horas=0,
        n_esperadas=0, n_cubiertas=0, n_faltantes=0,
    )


def test_borrar_el_cronograma_borra_sus_validaciones(session):
    _con_comisiones(session, "s1", 1)
    _con_comisiones(session, "s2", 1)
    session.add_all([_validacion("s1", "v1"), _validacion("s1", "v2"),
                     _validacion("s2", "v3")])
    session.commit()
    delete_schedule(session, "s1")
    quedan = [v.id for v in session.exec(select(ScheduleValidationDB)).all()]
    assert quedan == ["v3"]


def test_cuenta_los_planes_generados_desde_un_cronograma(session):
    assert contar_planes_de_cronograma(session, "s1") == 0
    for i in range(2):
        session.add(PlanificacionCursadaDB(
            id=f"p{i}", nombre=f"Plan {i}", ciclo_id="2026-1C", schedule_id="s1",
        ))
    session.add(PlanificacionCursadaDB(
        id="p9", nombre="Otro", ciclo_id="2026-1C", schedule_id="s2",
    ))
    session.commit()
    assert contar_planes_de_cronograma(session, "s1") == 2
    assert contar_planes_de_cronograma(session, "s2") == 1


def test_los_planes_no_se_tocan_al_borrar_el_cronograma(session):
    session.add(PlanificacionCursadaDB(
        id="p1", nombre="Plan", ciclo_id="2026-1C", schedule_id="s1",
    ))
    session.commit()
    delete_schedule(session, "s1")
    plan = session.get(PlanificacionCursadaDB, "p1")
    assert plan is not None and plan.schedule_id == "s1"


class TestEtiquetaCronogramaOrigen:
    def test_sin_cronograma_vinculado(self):
        assert etiqueta_cronograma_origen(None, {}) == "sin cronograma vinculado"

    def test_con_el_cronograma_existente_muestra_el_nombre(self):
        assert etiqueta_cronograma_origen("s1", {"s1": "Horarios 1C"}) == "Horarios 1C"

    def test_si_el_cronograma_fue_borrado_lo_dice(self):
        assert etiqueta_cronograma_origen("s9", {"s1": "x"}) == "cronograma borrado"
