"""Regresión: el diagnóstico IIS no puede caerse al relajar R4.

``_run_iis_relajacion`` relaja cada regla por separado. Cuando relajar R4
vuelve factible el modelo, inspecciona las variables de la solución
relajada para listar las materias cuya partición teoría/lab no cuadra.
Esa rama leía ``vars_r``, un nombre que ya no existía (``NameError``), y
la pantalla del asignador mostraba una excepción en vez del diagnóstico.

Archivo aparte (y autocontenido) a propósito: no depende de los helpers de
``test_asignacion_aulas_service.py``.
"""

from __future__ import annotations

from datetime import date, time

import pytest
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

from src.database.models import (
    AulaDB,
    CicloDB,
    ComisionDB,
    DictadoCicloDB,
    DictadoDB,
    HorarioDB,
    InscripcionHistoricaDB,
    MateriaDB,
    MateriaLaboratorioDB,
    PlanificacionCursadaDB,
    SedeDB,
)
from src.services.asignacion_aulas_service import (
    LPConfig,
    _run_iis_relajacion,
    build_inputs,
    build_model,
    es_factible,
)


@pytest.fixture(name="session")
def session_fixture():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        yield session


def _seed_materia_con_particion_imposible(session: Session) -> None:
    """Materia ``MIX`` con hteo=2 y hlab=2 (4 h) y un único horario de 4 h
    fijado como teoría: no hay forma de dar 2 h de laboratorio, así que el
    modelo completo es infactible por R4 y relajar R4 lo vuelve factible."""
    ciclo = CicloDB(
        id="2026-1C", anio=2026, numero=1,
        fecha_inicio=date(2026, 3, 9), fecha_fin=date(2026, 7, 3),
    )
    session.add_all([
        ciclo,
        PlanificacionCursadaDB(id="plan-1", nombre="Plan", ciclo_id=ciclo.id),
        SedeDB(id="S1", nombre="Sede Test"),
        MateriaDB(
            codigo="MIX", nombre="Mix",
            horas_semanales=4, horas_teoria=2, horas_laboratorio=2,
        ),
        DictadoDB(
            id="dict-MIX", materia_codigo="MIX",
            dictado_codigo="MIX-2026-1C",
            inicio_dictado=ciclo.fecha_inicio, fin_dictado=ciclo.fecha_fin,
        ),
        DictadoCicloDB(dictado_id="dict-MIX", ciclo_id=ciclo.id),
        InscripcionHistoricaDB(
            materia_codigo="MIX", anio=2025, cuatrimestre="1C", inscriptos=20,
        ),
    ])
    session.commit()
    session.add_all([
        ComisionDB(
            id="com-mix", materia_codigo="MIX", plan_cursada_id="plan-1",
            comision_key="MIX-001", nombre="Com 1", numero=1, cupo=30,
        ),
        AulaDB(
            id="t1", sede_id="S1", codigo_aula="t1", nombre="Teo 1",
            capacidad=30, tipo="teorica",
        ),
        AulaDB(
            id="L1", sede_id="S1", codigo_aula="L1", nombre="Lab 1",
            capacidad=30, tipo="laboratorio",
        ),
        MateriaLaboratorioDB(materia_codigo="MIX", aula_id="L1"),
    ])
    session.commit()
    session.add(HorarioDB(
        id="h-mix", comision_id="com-mix", codigo_materia="MIX",
        dia="Lunes", hora_inicio=time(8, 0), hora_fin=time(12, 0),
        tipo_clase="teorica",
    ))
    session.commit()


def test_el_escenario_es_infactible_y_relajar_r4_lo_vuelve_factible(session):
    """Precondición del test de abajo: si esto cambia, el caso ya no
    ejercita la rama de R4."""
    _seed_materia_con_particion_imposible(session)
    cfg = LPConfig(timeout_seconds=30)
    inputs = build_inputs(session, "plan-1", cfg)

    prob_completo, _ = build_model(inputs, cfg)
    assert es_factible(prob_completo, cfg) is False

    prob_relajado, _ = build_model(inputs, cfg, relax={"R4"})
    assert es_factible(prob_relajado, cfg) is True


def test_iis_con_r4_relajable_no_lanza_y_reporta_la_materia(session):
    _seed_materia_con_particion_imposible(session)
    cfg = LPConfig(timeout_seconds=30)
    inputs = build_inputs(session, "plan-1", cfg)

    iis = _run_iis_relajacion(inputs, cfg, session=session, plan_id="plan-1")

    assert iis["ran"] is True
    assert "R4" in iis["culpables"]
    problemas = iis["detalles"]["R4"]["materias_problema"]
    assert [p["materia_codigo"] for p in problemas] == ["MIX"]
    assert problemas[0]["hlab_declarado"] == 2.0
