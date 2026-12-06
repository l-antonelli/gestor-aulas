"""Hallazgo H1 (auditoría de comisiones, D-038/D-039): abrir o cerrar una
comisión en un plan dejaba la suma de pesos (``coef_asignacion``) de la
materia en 2.0 o 0.5. El asignador calcula la demanda de cada horario como
pronóstico × peso, así que veía el doble o la mitad de alumnos.

Regla que se prueba: tras agregar o cerrar una comisión de un plan, los pesos
de la materia suman 1 y conservan las proporciones que el usuario ya había
puesto (con los pesos por defecto, uniforme 1/n).
"""
from datetime import date, time

import pytest
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from src.database.models import (
    CicloDB, ComisionDB, HorarioDB, MateriaDB, PlanificacionCursadaDB,
    ScheduleDB,
)
from tests.helpers_comision_plan import crear_comision_de_plan
from src.services.comision_service import (
    agregar_comision_a_plan,
    create_comision_for_schedule,
    delete_comision,
)

PLAN = "plan-1"
MAT = "MAT101"


@pytest.fixture(name="session")
def session_fixture():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        s.add(CicloDB(
            id="2026-1C", anio=2026, numero=1,
            fecha_inicio=date(2026, 3, 1), fecha_fin=date(2026, 7, 1),
        ))
        s.add(MateriaDB(codigo=MAT, nombre="Cálculo I", horas_semanales=4, cupo=40))
        s.add(PlanificacionCursadaDB(id=PLAN, nombre="Plan", ciclo_id="2026-1C"))
        s.commit()
        yield s


def _plan_con(session, coefs: list[float]) -> list[ComisionDB]:
    out = []
    for i, c in enumerate(coefs, start=1):
        out.append(crear_comision_de_plan(
            session, PLAN, MAT, numero=i, nombre=f"Comision {i}",
            coef_asignacion=c,
        ))
    return out


def _coefs(session) -> list[float]:
    rows = session.exec(
        select(ComisionDB).where(ComisionDB.plan_cursada_id == PLAN)
        .where(ComisionDB.materia_codigo == MAT)
        .order_by(ComisionDB.numero)  # type: ignore[arg-type]
    ).all()
    return [c.coef_asignacion for c in rows]


class TestAgregarComisionAPlan:
    def test_con_pesos_uniformes_quedan_uniformes(self, session):
        _plan_con(session, [0.5, 0.5])
        nueva = agregar_comision_a_plan(session, PLAN, MAT)
        coefs = _coefs(session)
        assert len(coefs) == 3
        assert sum(coefs) == pytest.approx(1.0)
        assert coefs == pytest.approx([1 / 3] * 3)
        assert nueva.coef_asignacion == pytest.approx(1 / 3)

    def test_conserva_las_proporciones_puestas_por_el_usuario(self, session):
        _plan_con(session, [0.7, 0.3])
        agregar_comision_a_plan(session, PLAN, MAT)
        c1, c2, c3 = _coefs(session)
        assert c3 == pytest.approx(1 / 3)
        assert c1 + c2 + c3 == pytest.approx(1.0)
        assert c1 / c2 == pytest.approx(0.7 / 0.3)

    def test_primera_comision_pesa_uno(self, session):
        nueva = agregar_comision_a_plan(session, PLAN, MAT)
        assert nueva.coef_asignacion == pytest.approx(1.0)
        assert _coefs(session) == pytest.approx([1.0])

    def test_materia_con_pesos_en_cero_reparte_parejo(self, session):
        _plan_con(session, [0.0, 0.0])
        agregar_comision_a_plan(session, PLAN, MAT)
        assert _coefs(session) == pytest.approx([1 / 3] * 3)

    def test_numero_es_el_mayor_mas_uno_aunque_haya_hueco(self, session):
        crear_comision_de_plan(session, PLAN, MAT, numero=1, coef_asignacion=0.5)
        crear_comision_de_plan(session, PLAN, MAT, numero=3, coef_asignacion=0.5)
        nueva = agregar_comision_a_plan(session, PLAN, MAT)
        assert nueva.numero == 4
        assert nueva.nombre == "Comision 4"
        assert nueva.comision_key == f"{MAT}-004"
        assert nueva.plan_cursada_id == PLAN
        assert nueva.schedule_id is None

    def test_cupo_por_defecto_es_el_de_la_materia(self, session):
        assert agregar_comision_a_plan(session, PLAN, MAT).cupo == 40

    def test_no_toca_pesos_de_otras_materias(self, session):
        session.add(MateriaDB(codigo="FIS101", nombre="Física I", horas_semanales=4, cupo=30))
        session.commit()
        otra = crear_comision_de_plan(
            session, PLAN, "FIS101", numero=1, coef_asignacion=1.0,
        )
        _plan_con(session, [0.5, 0.5])
        agregar_comision_a_plan(session, PLAN, MAT)
        session.refresh(otra)
        assert otra.coef_asignacion == pytest.approx(1.0)

    def test_sin_commit_deja_la_transaccion_al_llamador(self, session):
        _plan_con(session, [0.5, 0.5])
        agregar_comision_a_plan(session, PLAN, MAT, commit=False)
        session.rollback()
        assert _coefs(session) == pytest.approx([0.5, 0.5])


class TestCerrarComisionDePlan:
    def test_cerrar_una_de_tres_uniformes_deja_mitad_y_mitad(self, session):
        cs = _plan_con(session, [1 / 3, 1 / 3, 1 / 3])
        res = delete_comision(session, cs[2].id)
        assert res.ok
        assert _coefs(session) == pytest.approx([0.5, 0.5])

    def test_cerrar_conserva_proporciones(self, session):
        cs = _plan_con(session, [0.5, 0.3, 0.2])
        delete_comision(session, cs[2].id)
        assert _coefs(session) == pytest.approx([0.5 / 0.8, 0.3 / 0.8])

    def test_cerrar_la_unica_no_falla(self, session):
        (c,) = _plan_con(session, [1.0])
        assert delete_comision(session, c.id).ok
        assert _coefs(session) == []

    def test_cerrar_con_los_restantes_en_cero_reparte_parejo(self, session):
        cs = _plan_con(session, [1.0, 0.0, 0.0])
        delete_comision(session, cs[0].id)
        assert _coefs(session) == pytest.approx([0.5, 0.5])

    def test_borrado_bloqueado_no_cambia_los_pesos(self, session):
        cs = _plan_con(session, [0.5, 0.5])
        session.add(HorarioDB(
            id="h1", comision_id=cs[1].id, codigo_materia=MAT, dia="Lunes",
            hora_inicio=time(8, 0), hora_fin=time(10, 0),
        ))
        session.commit()
        res = delete_comision(session, cs[1].id)
        assert not res.ok
        assert _coefs(session) == pytest.approx([0.5, 0.5])

    def test_comision_de_cronograma_no_renormaliza_nada(self, session):
        session.add(ScheduleDB(
            id="s1", ciclo_id="2026-1C", nombre="Cron", fecha_upload=date(2026, 1, 1),
        ))
        session.commit()
        a = create_comision_for_schedule(session, "s1", MAT, numero=1)
        b = create_comision_for_schedule(session, "s1", MAT, numero=2)
        a.coef_asignacion, b.coef_asignacion = 0.9, 0.9
        session.add_all([a, b])
        session.commit()
        delete_comision(session, b.id)
        session.refresh(a)
        assert a.coef_asignacion == pytest.approx(0.9)


# --------------------------------------------------------------------------
# Corrección R2 de la revisión independiente (ronda 1)
# --------------------------------------------------------------------------

class TestNingunEditorArmaComisionesDePlanAMano:
    """El diálogo "agregar clase → nueva comisión" de la grilla armaba la
    ``ComisionDB`` a mano con peso 1.0 y seguía duplicando la demanda. Toda
    comisión nueva de un plan pasa por ``agregar_comision_a_plan``."""

    def test_la_ui_no_construye_comisiondb_directamente(self):
        from pathlib import Path
        raiz = Path(__file__).resolve().parent.parent
        culpables = [
            str(p.relative_to(raiz))
            for p in (raiz / "src" / "ui").rglob("*.py")
            if "ComisionDB(" in p.read_text(encoding="utf-8")
        ]
        assert culpables == []


class TestCampoPesoSeSincronizaConLaBase:
    """Tras agregar o cerrar una comisión los pesos se renormalizan en la base;
    el campo "Peso" tiene ``key`` y el navegador conservaba el valor viejo (y lo
    reescribía en el siguiente clic). Se asigna ``session_state`` antes de crear
    el widget cuando el valor de la base cambió."""

    def test_primera_vez_muestra_el_valor_de_la_base(self):
        from src.ui.plan_materia_editor import _valor_sincronizado
        st: dict = {}
        assert _valor_sincronizado(st, "k", 0.5) == 0.5
        assert st["k"] == 0.5

    def test_si_la_base_cambia_el_campo_la_sigue(self):
        from src.ui.plan_materia_editor import _valor_sincronizado
        st: dict = {}
        _valor_sincronizado(st, "k", 0.5)
        assert _valor_sincronizado(st, "k", 1 / 3) == pytest.approx(1 / 3)
        assert st["k"] == pytest.approx(1 / 3)

    def test_si_la_base_no_cambia_se_respeta_lo_que_tipeo_el_usuario(self):
        from src.ui.plan_materia_editor import _valor_sincronizado
        st: dict = {}
        _valor_sincronizado(st, "k", 0.5)
        st["k"] = 0.8                       # el usuario escribió, todavía sin guardar
        assert _valor_sincronizado(st, "k", 0.5) == 0.8

    def test_tras_guardar_lo_tipeado_coincide_con_la_base(self):
        from src.ui.plan_materia_editor import _valor_sincronizado
        st: dict = {}
        _valor_sincronizado(st, "k", 0.5)
        st["k"] = 0.8
        assert _valor_sincronizado(st, "k", 0.8) == 0.8


# --------------------------------------------------------------------------
# C7 (revisión final de #10): código muerto
# --------------------------------------------------------------------------

class TestSinCodigoMuerto:
    def test_create_comision_for_plan_ya_no_existe(self):
        from src.services import comision_service
        assert not hasattr(comision_service, "create_comision_for_plan")

    def test_get_or_create_ya_no_tiene_rama_de_plan(self):
        import inspect
        from src.services.comision_service import get_or_create_comision_by_numero
        assert "plan_cursada_id" not in inspect.signature(
            get_or_create_comision_by_numero).parameters

    def test_asignacion_resultado_ui_no_importa_comisiondb_sin_usarlo(self):
        from pathlib import Path
        import ast
        src = Path("src/ui/asignacion_resultado_ui.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        top = [n for n in tree.body if isinstance(n, ast.ImportFrom)
               and any(a.name == "ComisionDB" for a in n.names)]
        assert top == []
