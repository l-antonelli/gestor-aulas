"""Lectura del estado del solver con corte por tiempo (H2 de la auditoría).

CBC con ``timeLimit`` devuelve:

- ``status=1`` (``Optimal``) y ``sol_status=2`` (``IntegerFeasible``) si
  encontró una solución entera pero no llegó a probar que es óptima;
- ``status=0`` (``Not Solved``) si cortó sin ninguna solución.

El corte por tiempo no es determinista, así que los tests envuelven
``pulp.LpProblem.solve`` para fijar esos dos códigos sobre un modelo real
y chico.
"""

from __future__ import annotations

import json
from datetime import date, time

import pulp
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
    LPRunDB,
    MateriaDB,
    PlanificacionCursadaDB,
    SedeDB,
)
from src.services.asignacion_aulas_service import (
    LPConfig,
    build_inputs,
    build_model,
    run_lp,
    solve,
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


def _seed_plan_factible(session: Session) -> None:
    """Una materia teórica de 2 h, una comisión y un aula: óptimo trivial."""
    ciclo = CicloDB(
        id="2026-1C", anio=2026, numero=1,
        fecha_inicio=date(2026, 3, 9), fecha_fin=date(2026, 7, 3),
    )
    session.add_all([
        ciclo,
        PlanificacionCursadaDB(id="plan-1", nombre="Plan", ciclo_id=ciclo.id),
        SedeDB(id="S1", nombre="Sede Test"),
        MateriaDB(
            codigo="M1", nombre="Materia 1",
            horas_semanales=2, horas_teoria=2, horas_laboratorio=0,
        ),
        DictadoDB(
            id="dict-M1", materia_codigo="M1", dictado_codigo="M1-2026-1C",
            inicio_dictado=ciclo.fecha_inicio, fin_dictado=ciclo.fecha_fin,
        ),
        DictadoCicloDB(dictado_id="dict-M1", ciclo_id=ciclo.id),
        InscripcionHistoricaDB(
            materia_codigo="M1", anio=2025, cuatrimestre="1C", inscriptos=20,
        ),
    ])
    session.commit()
    session.add_all([
        ComisionDB(
            id="com-1", materia_codigo="M1", plan_cursada_id="plan-1",
            comision_key="M1-001", nombre="Com 1", numero=1, cupo=30,
        ),
        AulaDB(
            id="t1", sede_id="S1", codigo_aula="t1", nombre="Teo 1",
            capacidad=30, tipo="teorica",
        ),
    ])
    session.commit()
    session.add(HorarioDB(
        id="h-1", comision_id="com-1", codigo_materia="M1",
        dia="Lunes", hora_inicio=time(8, 0), hora_fin=time(10, 0),
        tipo_clase="teorica",
    ))
    session.commit()


@pytest.fixture
def corte_con_solucion(monkeypatch):
    """CBC corta por tiempo con una solución entera sin probar óptima."""
    real = pulp.LpProblem.solve

    def solve_cortado(self, solver=None, **kw):
        codigo = real(self, solver, **kw)
        self.sol_status = pulp.LpSolutionIntegerFeasible
        return codigo

    monkeypatch.setattr(pulp.LpProblem, "solve", solve_cortado)


@pytest.fixture
def corte_sin_solucion(monkeypatch):
    """CBC corta por tiempo sin haber encontrado ninguna solución."""

    def solve_sin_nada(self, solver=None, **kw):
        self.status = pulp.LpStatusNotSolved
        self.sol_status = pulp.LpSolutionNoSolutionFound
        return pulp.LpStatusNotSolved

    monkeypatch.setattr(pulp.LpProblem, "solve", solve_sin_nada)


def _resolver(session: Session):
    cfg = LPConfig(timeout_seconds=30)
    inputs = build_inputs(session, "plan-1", cfg)
    prob, vars_dict = build_model(inputs, cfg)
    return solve(prob, vars_dict, cfg)


def _veredicto(run: LPRunDB) -> dict:
    return json.loads(run.details_json)["veredicto"]


class TestSolve:

    def test_optimo_probado(self, session):
        _seed_plan_factible(session)
        sol = _resolver(session)
        assert sol.status == "optimal"
        assert sol.proved_optimal is True

    def test_corte_con_solucion_se_aplica_pero_no_esta_probada(
        self, session, corte_con_solucion,
    ):
        _seed_plan_factible(session)
        sol = _resolver(session)
        assert sol.status == "optimal"
        assert sol.x_assignments == {"h-1": "t1"}
        assert sol.proved_optimal is False

    def test_corte_sin_solucion_es_timeout(self, session, corte_sin_solucion):
        _seed_plan_factible(session)
        sol = _resolver(session)
        assert sol.status == "timeout"
        assert sol.x_assignments == {}
        assert sol.proved_optimal is False


class TestVeredicto:

    def test_optimo_probado_no_avisa(self, session):
        _seed_plan_factible(session)
        run = run_lp(session, "plan-1", config=LPConfig(timeout_seconds=30))
        v = _veredicto(run)
        assert run.status == "optimal"
        assert v["proved_optimal"] is True
        assert "sin prueba de optimalidad" not in v["resumen"]

    def test_corte_con_solucion_avisa_que_no_esta_probada(
        self, session, corte_con_solucion,
    ):
        _seed_plan_factible(session)
        run = run_lp(session, "plan-1", config=LPConfig(timeout_seconds=30))
        v = _veredicto(run)
        assert run.status == "optimal"
        assert v["status"] == "optimal"
        assert v["proved_optimal"] is False
        assert "sin prueba de optimalidad" in v["resumen"]

    def test_corte_sin_solucion_usa_el_texto_de_timeout(
        self, session, corte_sin_solucion,
    ):
        _seed_plan_factible(session)
        run = run_lp(session, "plan-1", config=LPConfig(timeout_seconds=30))
        v = _veredicto(run)
        assert run.status == "timeout"
        assert v["status"] == "timeout"
        assert "Estado inesperado" not in v["resumen"]
        assert "tiempo" in v["resumen"].lower()


class TestAvisoDelPanel:

    def test_texto_de_aviso_solo_cuando_no_esta_probada(self):
        from src.ui.asignacion_panel import _aviso_sin_prueba_de_optimalidad

        def run_con(proved):
            return LPRunDB(
                plan_cursada_id="plan-1", status="optimal",
                details_json=json.dumps(
                    {"veredicto": {"status": "optimal", "proved_optimal": proved}}
                ),
            )

        assert _aviso_sin_prueba_de_optimalidad(run_con(True)) is None
        aviso = _aviso_sin_prueba_de_optimalidad(run_con(False))
        assert aviso is not None and "optimalidad" in aviso

    def test_corridas_viejas_sin_el_campo_no_avisan(self):
        from src.ui.asignacion_panel import _aviso_sin_prueba_de_optimalidad

        run = LPRunDB(
            plan_cursada_id="plan-1", status="optimal",
            details_json=json.dumps({"veredicto": {"status": "optimal"}}),
        )
        assert _aviso_sin_prueba_de_optimalidad(run) is None
        assert _aviso_sin_prueba_de_optimalidad(
            LPRunDB(plan_cursada_id="plan-1", status="optimal", details_json=None)
        ) is None


@pytest.fixture
def corte_infactible(monkeypatch):
    """CBC declara el modelo infactible."""

    def solve_infactible(self, solver=None, **kw):
        self.status = pulp.LpStatusInfeasible
        self.sol_status = pulp.LpSolutionInfeasible
        return pulp.LpStatusInfeasible

    monkeypatch.setattr(pulp.LpProblem, "solve", solve_infactible)


def _con_aula_previa(session: Session) -> None:
    """El plan ya tenía aula antes de la corrida."""
    h = session.get(HorarioDB, "h-1")
    h.aula_id = "t1"
    session.add(h)
    session.commit()


class TestCorridaSinSolucionNoTocaElPlan:
    """C4 de la revisión final: sin solución el plan conserva sus aulas, así
    que el veredicto no puede listar los horarios como «sin aula»."""

    @pytest.mark.parametrize("fixture", ["corte_sin_solucion", "corte_infactible"])
    def test_el_veredicto_no_lista_horarios_sin_aula(
        self, session, request, fixture,
    ):
        request.getfixturevalue(fixture)
        _seed_plan_factible(session)
        _con_aula_previa(session)
        run = run_lp(session, "plan-1", config=LPConfig(timeout_seconds=30))
        v = _veredicto(run)
        assert run.status != "optimal"
        assert v["horarios_sin_asignar"] == []
        assert "no cambió las aulas del plan" in v["resumen"]
        # y es verdad: el horario conserva su aula
        session.expire_all()
        assert session.get(HorarioDB, "h-1").aula_id == "t1"

    def test_corrida_optima_no_dice_que_dejo_el_plan_igual(self, session):
        _seed_plan_factible(session)
        run = run_lp(session, "plan-1", config=LPConfig(timeout_seconds=30))
        v = _veredicto(run)
        assert v["status"] == "optimal"
        assert v["horarios_sin_asignar"] == []
        assert "no cambió las aulas del plan" not in v["resumen"]

    def test_el_panel_no_muestra_la_lista_de_corridas_viejas_sin_solucion(self):
        from src.ui.asignacion_panel import _horarios_sin_aula_a_mostrar

        lista = ["h-1", "h-2"]
        assert _horarios_sin_aula_a_mostrar(
            {"status": "timeout", "horarios_sin_asignar": lista}
        ) == []
        assert _horarios_sin_aula_a_mostrar(
            {"status": "infeasible", "horarios_sin_asignar": lista}
        ) == []
        assert _horarios_sin_aula_a_mostrar(
            {"status": "optimal", "horarios_sin_asignar": lista}
        ) == lista
