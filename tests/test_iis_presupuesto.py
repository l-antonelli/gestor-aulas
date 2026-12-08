"""Tope de tiempo del diagnóstico IIS (R5-02 de la ronda 5 de revision-predemo).

Con un grupo en DURO el caso infactible tardaba ~260 s: una sola prueba de
relajación (la de sede) consumía casi todo el tope de 300 s del solver. El
diagnóstico ahora tiene un tope por prueba (20 s) y un presupuesto total
(60 s); lo que no alcanza queda como "no probado por tiempo".
"""
from __future__ import annotations

import pytest
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

import src.services.asignacion_aulas_service as svc
from src.services.asignacion_aulas_service import (
    LPConfig,
    _PresupuestoIIS,
    _run_iis_relajacion,
    build_inputs,
)
from tests.test_iis_relajacion_r4 import _seed_materia_con_particion_imposible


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


class _ProbFalso:
    """Problema de mentira: `solve` devuelve el estado que se le pida."""

    def __init__(self, estado: int):
        self.estado = estado
        self.limite_usado: int | None = None

    def setObjective(self, _expr):  # noqa: N802 (API de PuLP)
        pass

    def solve(self, solver):
        self.limite_usado = solver.timeLimit
        return self.estado


class TestDefaults:
    def test_topes_por_defecto(self):
        cfg = LPConfig()
        assert cfg.iis_timeout_seconds == 20
        assert cfg.iis_presupuesto_seconds == 60
        assert cfg.timeout_seconds == 300  # el del solver principal no cambia


class TestSondeo:
    def test_estados_de_cbc(self):
        presupuesto = _PresupuestoIIS(LPConfig())
        assert presupuesto.sondear(_ProbFalso(1), "R3") is True
        assert presupuesto.sondear(_ProbFalso(-1), "R4") is False
        # Sin solución y sin certificado de infactible: no se pudo decidir.
        assert presupuesto.sondear(_ProbFalso(0), "R5") is None
        assert presupuesto.no_probados == ["R5"]

    def test_cada_sondeo_usa_el_tope_por_prueba(self):
        p = _ProbFalso(1)
        _PresupuestoIIS(LPConfig(timeout_seconds=300)).sondear(p, "R3")
        assert p.limite_usado == 20

    def test_el_tope_por_prueba_no_supera_el_del_solver(self):
        p = _ProbFalso(1)
        _PresupuestoIIS(LPConfig(timeout_seconds=5)).sondear(p, "R3")
        assert p.limite_usado == 5

    def test_el_limite_se_acorta_al_quedar_poco_presupuesto(self):
        presupuesto = _PresupuestoIIS(
            LPConfig(iis_timeout_seconds=20, iis_presupuesto_seconds=60),
        )
        presupuesto.restante = 7.4
        p = _ProbFalso(1)
        presupuesto.sondear(p, "R3")
        assert p.limite_usado == 7

    def test_sin_presupuesto_no_resuelve_y_lo_registra(self):
        presupuesto = _PresupuestoIIS(LPConfig(iis_presupuesto_seconds=0))
        p = _ProbFalso(1)
        assert presupuesto.sondear(p, "R8") is None
        assert p.limite_usado is None  # ni se llamó al solver
        assert presupuesto.no_probados == ["R8"]

    def test_el_tiempo_gastado_descuenta_del_presupuesto(self):
        reloj = iter([100.0, 130.0])  # la prueba tardó 30 s
        presupuesto = _PresupuestoIIS(
            LPConfig(iis_presupuesto_seconds=60), reloj=lambda: next(reloj),
        )
        presupuesto.sondear(_ProbFalso(-1), "R3")
        assert presupuesto.restante == pytest.approx(30.0)


class TestRunIisConPresupuesto:
    def test_sin_presupuesto_ninguna_regla_se_prueba(self, session, monkeypatch):
        _seed_materia_con_particion_imposible(session)
        cfg = LPConfig(timeout_seconds=30, iis_presupuesto_seconds=0)
        inputs = build_inputs(session, "plan-1", cfg)

        def no_debe_resolver(*_a, **_k):
            raise AssertionError("no tendría que llamar al solver")

        monkeypatch.setattr(svc, "es_factible", no_debe_resolver)
        monkeypatch.setattr(svc.pulp, "PULP_CBC_CMD", no_debe_resolver)

        iis = _run_iis_relajacion(inputs, cfg, session=session, plan_id="plan-1")

        assert iis["culpables"] == []
        assert iis["principal"] is None
        assert {"R3", "R4", "R5", "R11"} <= set(iis["no_probados"])
        assert iis["detalles"]["R4"]["no_probado_por_tiempo"] is True
        assert "no probado" in iis["detalles"]["R4"]["explicacion"].lower()

    def test_con_presupuesto_normal_sigue_encontrando_el_culpable(self, session):
        """La caída del tope no cambia el diagnóstico de los casos chicos."""
        _seed_materia_con_particion_imposible(session)
        cfg = LPConfig(timeout_seconds=30)
        inputs = build_inputs(session, "plan-1", cfg)

        iis = _run_iis_relajacion(inputs, cfg, session=session, plan_id="plan-1")

        assert "R4" in iis["culpables"]
        assert iis["no_probados"] == []
