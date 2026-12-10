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


class _Reloj:
    """Reloj de mentira: sólo avanza cuando se le dice."""

    def __init__(self):
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t

    def avanzar(self, segundos: float) -> None:
        self.t += segundos


class _ProbFalso:
    """Problema de mentira: `solve` devuelve el estado que se le pida."""

    def __init__(self, estado: int, *, reloj: _Reloj | None = None,
                 tarda: float = 0.0, falla: bool = False):
        self.estado = estado
        self.limite_usado: int | None = None
        self._reloj, self._tarda, self._falla = reloj, tarda, falla

    def setObjective(self, _expr):  # noqa: N802 (API de PuLP)
        pass

    def solve(self, solver):
        self.limite_usado = solver.timeLimit
        if self._reloj is not None:
            self._reloj.avanzar(self._tarda)
        if self._falla:
            raise RuntimeError("el solver se cayó")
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
        reloj = _Reloj()
        presupuesto = _PresupuestoIIS(
            LPConfig(iis_timeout_seconds=20, iis_presupuesto_seconds=60),
            reloj=reloj,
        )
        reloj.avanzar(52.6)  # quedan 7,4 s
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
        reloj = _Reloj()
        presupuesto = _PresupuestoIIS(
            LPConfig(iis_presupuesto_seconds=60), reloj=reloj,
        )
        presupuesto.sondear(_ProbFalso(-1, reloj=reloj, tarda=30), "R3")
        assert presupuesto.restante == pytest.approx(30.0)

    def test_el_tiempo_fuera_del_solver_tambien_descuenta(self):
        """Armar los datos y el modelo de cada prueba (0,5-1 s cada una)
        cuenta: el tope es un plazo absoluto, no la suma de los solve."""
        reloj = _Reloj()
        presupuesto = _PresupuestoIIS(
            LPConfig(iis_presupuesto_seconds=60), reloj=reloj,
        )
        reloj.avanzar(45)  # build_inputs + build_model de varias pruebas
        assert presupuesto.restante == pytest.approx(15.0)
        reloj.avanzar(100)
        assert presupuesto.restante == 0
        assert presupuesto.agotado

    def test_una_excepcion_del_solver_no_es_no_probado_por_tiempo(self):
        reloj = _Reloj()
        presupuesto = _PresupuestoIIS(LPConfig(), reloj=reloj)
        assert presupuesto.sondear(_ProbFalso(1, falla=True), "R3") is None
        assert presupuesto.no_probados == []
        assert presupuesto.con_error == ["R3"]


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


# --- R8 con grupos (hallazgo 1 de la revisión Opus, D-095) -------------------------
#
# La relajación total del filtro de sede es difícil para CBC: con la base real
# no se decide ni en 100 s. Pasar un solo grupo DURO a BLANDO sí se decide en
# segundos, y si rescata el modelo prueba que R8 es la causa (relajar todo el
# filtro es aún más permisivo).

from tests.test_diagnostico_sedes import ctx_fixture  # noqa: E402,F401  (fixture `ctx`)


def _sondear_que_no_decide_la_relajacion_total(monkeypatch, vistas):
    original = _PresupuestoIIS.sondear

    def sondear(self, prob, etiqueta):
        vistas.append(etiqueta)
        if etiqueta == "R8":  # la relajación total no termina en el tiempo
            self.marcar_no_probado(etiqueta)
            return None
        return original(self, prob, etiqueta)

    monkeypatch.setattr(_PresupuestoIIS, "sondear", sondear)


def test_r8_se_decide_por_los_grupos_aunque_la_relajacion_total_no_termine(
    session, ctx, monkeypatch,
):
    vistas: list[str] = []
    _sondear_que_no_decide_la_relajacion_total(monkeypatch, vistas)
    cfg = LPConfig(modos_por_grupo={"G1": "DURO"}, timeout_seconds=30)
    inputs = build_inputs(session, "plan-1", cfg)

    iis = _run_iis_relajacion(inputs, cfg, session=session, plan_id="plan-1")

    r8 = iis["detalles"]["R8"]
    assert r8["feasible_relajado"] is True
    assert [g["grupo_id"] for g in r8["grupos_rescate"]] == ["G1"]
    assert not r8.get("no_probado_por_tiempo")
    assert iis["principal"] == "R8"
    assert "R8" not in iis["no_probados"]


def test_r8_se_prueba_antes_que_las_otras_reglas(session, ctx, monkeypatch):
    vistas: list[str] = []
    _sondear_que_no_decide_la_relajacion_total(monkeypatch, vistas)
    cfg = LPConfig(modos_por_grupo={"G1": "DURO"}, timeout_seconds=30)
    inputs = build_inputs(session, "plan-1", cfg)

    _run_iis_relajacion(inputs, cfg, session=session, plan_id="plan-1")

    assert vistas[0].startswith("R8")
    assert vistas.index("R3") > vistas.index("R8 · Grupo de prueba")


# --- Lo que no se pudo probar no se esconde (hallazgo 4) ---------------------------

def test_si_se_acaba_el_presupuesto_buscando_grupos_queda_registrado(session, ctx):
    from src.services.asignacion_aulas_service import _iss_r10_grupos_rescate
    cfg = LPConfig(modos_por_grupo={"G1": "DURO"}, iis_presupuesto_seconds=0)
    presupuesto = _PresupuestoIIS(cfg)
    _iss_r10_grupos_rescate(
        session=session, plan_id="plan-1", base_config=cfg, presupuesto=presupuesto,
    )
    assert presupuesto.no_probados == ["R8 · resto de grupos"]


def test_si_se_acaba_el_presupuesto_en_las_combinaciones_queda_registrado(session, ctx):
    from src.services.asignacion_aulas_service import _iss_combinaciones_rescate
    cfg = LPConfig(
        modos_por_grupo={"G1": "DURO"}, iis_presupuesto_seconds=0,
        forzar_misma_sede_por_comision=True, margen_min_intersede_minutos=30,
    )
    presupuesto = _PresupuestoIIS(cfg)
    _iss_combinaciones_rescate(
        session=session, plan_id="plan-1", base_config=cfg, presupuesto=presupuesto,
    )
    assert presupuesto.no_probados == ["combinaciones · resto de grupos"]


def test_tras_el_primer_rescate_se_reserva_tiempo_para_las_otras_reglas(session, ctx, monkeypatch):
    """Una vez que un grupo rescata el modelo (R8 ya es culpable), seguir
    probando grupos no puede dejar sin tiempo a R3, R4, R5, R11 y R12."""
    from src.database.models import GrupoMateriaDB, GrupoMateriaSedeDB, MateriaDB
    from src.services.asignacion_aulas_service import _iss_r10_grupos_rescate
    from tests.test_asignacion_aulas_service import (
        _add_comision_horario, _add_materia_con_serie,
    )
    session.add(GrupoMateriaDB(id="G2", nombre="Grupo B"))
    session.add_all([
        GrupoMateriaSedeDB(grupo_id="G2", sede_id="S2", tipo="DURO", orden=0),
        GrupoMateriaSedeDB(grupo_id="G2", sede_id="S1", tipo="BLANDO", orden=0),
    ])
    session.commit()
    _add_materia_con_serie(session, "MAT2", ctx["ciclo"], esperados=20)
    mat = session.get(MateriaDB, "MAT2")
    mat.grupo_id = "G2"
    session.add(mat)
    session.commit()
    _add_comision_horario(session, "plan-1", "MAT2", "Martes", 8, 10)
    modos = {"G1": "DURO", "G2": "DURO"}
    # Cada prueba "rescata" (lo que se mira es cuándo se corta, no el LP).
    monkeypatch.setattr(_PresupuestoIIS, "sondear", lambda self, prob, etiqueta: True)

    # Con tiempo de sobra rescatan los dos.
    cfg = LPConfig(modos_por_grupo=modos, timeout_seconds=30)
    todos = _iss_r10_grupos_rescate(
        session=session, plan_id="plan-1", base_config=cfg,
        presupuesto=_PresupuestoIIS(cfg), reservar=24,
    )
    assert {r["grupo_id"] for r in todos} == {"G1", "G2"}

    # Con poco tiempo, después del primer rescate se corta y lo dice.
    reloj = _Reloj()
    presupuesto = _PresupuestoIIS(cfg, reloj=reloj)
    reloj.avanzar(45)  # quedan 15 s: menos que lo reservado
    primero = _iss_r10_grupos_rescate(
        session=session, plan_id="plan-1", base_config=cfg,
        presupuesto=presupuesto, reservar=24,
    )
    assert len(primero) == 1
    assert presupuesto.no_probados == ["R8 · resto de grupos"]
