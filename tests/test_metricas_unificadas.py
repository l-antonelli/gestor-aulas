"""Una sola definición de sobre/sub-ocupados y de sede alternativa (R5-04, D-080).

Antes, la misma métrica salía distinta según la pantalla:

- sobre/sub-ocupados: la corrida guardaba lo que contaba el solver con sus
  tolerancias (30/89 en la base limpia) y Calidad del resultado contaba el
  estado actual del plan (102/242).
- sede alternativa: Calidad (28) y Gestión de asignaciones (36) resolvían la
  sede preferida con reglas distintas (Gestión ignoraba los laboratorios).

Decisión (D-080, alternativa A): vale la definición de Calidad, el estado
actual del plan. La corrida guarda el mismo cálculo.
"""
from __future__ import annotations

from datetime import date, time

import pytest
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

from src.database.models import (
    AulaDB, CicloDB, ComisionDB, DictadoCicloDB, DictadoDB, GrupoMateriaDB,
    GrupoMateriaSedeDB, HorarioDB, InscripcionHistoricaDB, MateriaDB,
    MateriaLaboratorioDB, PlanificacionCursadaDB, SedeDB,
)
from src.services.asignacion_aulas_helpers import clasificar_ocupacion
from src.services.asignacion_aulas_service import LPConfig, run_lp
from src.services.metricas_calidad_service import (
    compute_metricas_calidad,
    horarios_fuera_de_sede_preferida,
)


class TestClasificarOcupacion:
    def test_sobre_es_insc_mayor_que_capacidad(self):
        assert clasificar_ocupacion(101, 100, 0.35) == "sobre"

    def test_justo_en_la_capacidad_es_ok(self):
        assert clasificar_ocupacion(100, 100, 0.35) == "ok"

    def test_sub_es_debajo_de_cap_por_uno_menos_tolerancia(self):
        assert clasificar_ocupacion(64, 100, 0.35) == "sub"

    def test_justo_en_el_limite_de_sub_es_ok(self):
        assert clasificar_ocupacion(65, 100, 0.35) == "ok"

    def test_sin_capacidad_no_se_clasifica(self):
        assert clasificar_ocupacion(10, 0, 0.35) is None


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


def _base(session: Session) -> None:
    ciclo = CicloDB(
        id="2026-1C", anio=2026, numero=1,
        fecha_inicio=date(2026, 3, 9), fecha_fin=date(2026, 7, 3),
    )
    session.add_all([
        ciclo,
        PlanificacionCursadaDB(id="plan-1", nombre="Plan", ciclo_id=ciclo.id),
        SedeDB(id="S1", nombre="Sede 1"),
        SedeDB(id="S2", nombre="Sede 2"),
    ])
    session.commit()


def _materia(session, codigo, *, inscriptos=100, grupo_id=None):
    session.add_all([
        MateriaDB(
            codigo=codigo, nombre=codigo, horas_semanales=2,
            horas_teoria=2, horas_laboratorio=0, grupo_id=grupo_id,
        ),
        DictadoDB(
            id=f"dict-{codigo}", materia_codigo=codigo,
            dictado_codigo=f"{codigo}-2026-1C",
            inicio_dictado=date(2026, 3, 9), fin_dictado=date(2026, 7, 3),
        ),
        DictadoCicloDB(dictado_id=f"dict-{codigo}", ciclo_id="2026-1C"),
        InscripcionHistoricaDB(
            materia_codigo=codigo, anio=2025, cuatrimestre="1C",
            inscriptos=inscriptos,
        ),
    ])
    session.commit()


def _horario_fijo(session, codigo, aula_id, dia, hora=8):
    """Una comisión con un horario de 2 h teoría fijado (a mano) en un aula."""
    session.add(ComisionDB(
        id=f"com-{codigo}", materia_codigo=codigo, plan_cursada_id="plan-1",
        comision_key=f"{codigo}-001", nombre="C1", numero=1, cupo=30,
    ))
    session.commit()
    session.add(HorarioDB(
        id=f"h-{codigo}", comision_id=f"com-{codigo}", codigo_materia=codigo,
        dia=dia, hora_inicio=time(hora, 0), hora_fin=time(hora + 2, 0),
        tipo_clase="teorica", aula_id=aula_id, aula_asignada_manualmente=True,
    ))
    session.commit()


def _aula(session, aula_id, sede_id, capacidad, tipo="teorica"):
    session.add(AulaDB(
        id=aula_id, sede_id=sede_id, codigo_aula=aula_id, nombre=aula_id,
        capacidad=capacidad, tipo=tipo,
    ))
    session.commit()


def test_la_corrida_guarda_los_mismos_sobre_sub_que_calidad(session):
    """A: insc 100 en aula de 95 (sobre, aunque dentro de la tolerancia del
    solver); B: insc 100 en aula de 200 (sub); C: insc 100 en aula de 110."""
    _base(session)
    for cod, cap, dia in (("MA", 95, "Lunes"), ("MB", 200, "Martes"), ("MC", 110, "Jueves")):
        _materia(session, cod)
        _aula(session, f"aula-{cod}", "S1", cap)
        _horario_fijo(session, cod, f"aula-{cod}", dia)

    run = run_lp(session, "plan-1", LPConfig(timeout_seconds=30))
    assert run.status == "optimal"

    calidad = compute_metricas_calidad(session, "plan-1")
    assert (calidad.ocupacion.n_sobreocupados, calidad.ocupacion.n_subutilizados) == (1, 1)
    assert run.n_clases_sobreocupadas == calidad.ocupacion.n_sobreocupados
    assert run.n_clases_subutilizadas == calidad.ocupacion.n_subutilizados


def test_sede_alternativa_cuenta_igual_en_calidad_y_en_gestion(session):
    """Materia de un grupo BLANDO (preferida S1) con un laboratorio en S2,
    dictada en S2: la sede preferida es la del laboratorio (regla del LP), así
    que no está "fuera de sede". Gestión la contaba como alternativa."""
    _base(session)
    grupo = GrupoMateriaDB(id="g1", nombre="G", modo_asignacion="BLANDO")
    session.add(grupo)
    session.commit()
    session.add(GrupoMateriaSedeDB(grupo_id="g1", sede_id="S1", tipo="BLANDO", orden=0))
    session.commit()
    _materia(session, "ML", inscriptos=20, grupo_id="g1")
    _aula(session, "teo-s2", "S2", 40)
    _aula(session, "lab-s2", "S2", 40, tipo="laboratorio")
    session.add(MateriaLaboratorioDB(materia_codigo="ML", aula_id="lab-s2"))
    session.commit()
    _horario_fijo(session, "ML", "teo-s2", "Lunes")

    calidad = compute_metricas_calidad(session, "plan-1")
    fuera = horarios_fuera_de_sede_preferida(session, "plan-1")

    assert calidad.cobertura.n_horarios_en_sede_alternativa == 0
    assert len(fuera) == calidad.cobertura.n_horarios_en_sede_alternativa


def test_sede_alternativa_cuando_de_verdad_esta_fuera(session):
    """Sin laboratorio, el grupo BLANDO prefiere S1; un horario en S2 sí es
    alternativa, y las dos pantallas lo cuentan igual."""
    _base(session)
    session.add(GrupoMateriaDB(id="g1", nombre="G", modo_asignacion="BLANDO"))
    session.commit()
    session.add(GrupoMateriaSedeDB(grupo_id="g1", sede_id="S1", tipo="BLANDO", orden=0))
    session.commit()
    _materia(session, "MX", inscriptos=20, grupo_id="g1")
    _aula(session, "teo-s2", "S2", 40)
    _horario_fijo(session, "MX", "teo-s2", "Lunes")

    calidad = compute_metricas_calidad(session, "plan-1")
    fuera = horarios_fuera_de_sede_preferida(session, "plan-1")

    assert calidad.cobertura.n_horarios_en_sede_alternativa == 1
    assert [f["horario"].id for f in fuera] == ["h-MX"]
    assert fuera[0]["sede_preferida"] == "S1"
    assert fuera[0]["sede_asignada"] == "S2"


class TestOcupacionDeUnaCorridaVieja:
    """Las corridas guardadas antes de D-080 traen contadores con la regla
    vieja: la pantalla las vuelve a contar con la definición única a partir
    de los inscriptos y la capacidad que la corrida guardó por horario."""

    def _run(self, horarios, tol_under=0.35, sobre=0, sub=0):
        import json
        from src.database.models import LPRunDB
        return LPRunDB(
            plan_cursada_id="p", fecha_desde=date(2026, 3, 9), status="optimal",
            tol_under=tol_under, n_clases_sobreocupadas=sobre,
            n_clases_subutilizadas=sub,
            details_json=json.dumps({"horarios": horarios}),
        )

    def test_recuenta_con_la_definicion_unica(self):
        from src.services.asignacion_aulas_service import ocupacion_de_la_corrida
        run = self._run([
            {"aula_id": "a", "insc": 100, "cap": 95},   # sobre
            {"aula_id": "a", "insc": 100, "cap": 200},  # sub
            {"aula_id": "a", "insc": 100, "cap": 110},  # ok
            {"aula_id": None, "insc": 50, "cap": 0},    # sin aula: no cuenta
        ], sobre=0, sub=0)
        assert ocupacion_de_la_corrida(run) == (1, 1)

    def test_sin_detalle_usa_los_contadores_guardados(self):
        from src.services.asignacion_aulas_service import ocupacion_de_la_corrida
        run = self._run([], sobre=3, sub=4)
        run.details_json = "{}"
        assert ocupacion_de_la_corrida(run) == (3, 4)


def test_el_texto_de_fuera_de_sede_no_dice_que_la_preferida_es_solo_blanda():
    """La sede preferida sale del laboratorio o del grupo (DURO o BLANDO):
    el panel no puede decir que es "de su grupo (modo BLANDO)" (hallazgo 9)."""
    from pathlib import Path
    fuente = (
        Path(__file__).resolve().parents[1] / "src" / "ui" / "aula_cronograma_view.py"
    ).read_text(encoding="utf-8")
    assert "de la preferida de su grupo (modo BLANDO)" not in fuente
    assert "su laboratorio" in fuente
