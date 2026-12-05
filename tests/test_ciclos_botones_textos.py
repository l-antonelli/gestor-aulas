"""Textos y confirmación de los botones de la página de Ciclos (D-027).

- "Crear Dictados" sólo agrega; "Aplicar todo" agrega y borra huérfanos.
- El botón del panel muestra cuántos se crean y cuántos se borran, y pide
  confirmación en dos pasos sólo cuando hay huérfanos para borrar.
- Los atributos que son de la MATERIA (global) se distinguen de los del
  ciclo.
"""

from __future__ import annotations

import contextlib
import uuid
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlmodel import Session, SQLModel, create_engine, select
from sqlalchemy.pool import StaticPool
from streamlit.testing.v1 import AppTest

from src.database.models import (
    CarreraDB, CicloDB, CicloPlanVersionDB, MateriaDB,
    PlanCarreraVersionDB, PlanEstudioDB,
)
from src.services.dictado_service import (
    create_dictados_for_ciclo,
    get_dictados_for_ciclo,
    sync_dictados_para_ciclo,
)
from src.ui import divergencias_panel

PAGINA = Path(__file__).resolve().parents[1] / "app" / "pages" / "4_📆_Ciclos.py"


# ---------------------------------------------------------------------------
# Panel: render real con AppTest, sin base (los botones se parchean)
# ---------------------------------------------------------------------------

def _panel_script(n_create: int, n_delete: int) -> None:
    from src.services.dictado_service import DriftSummary
    from src.ui.divergencias_panel import render_panel_divergencias

    drift = DriftSummary(
        to_create=[
            {
                "materia_codigo": f"C{i}", "materia_nombre": f"Crear {i}",
                "carrera_nombre": "Carrera", "razon": "falta",
                "anio_plan": 1, "cuatrimestre_plan": "1C",
            }
            for i in range(n_create)
        ],
        to_delete=[
            {
                "materia_codigo": f"D{i}", "materia_nombre": f"Huerfana {i}",
                "dictado_id": f"id{i}", "dictado_codigo": f"D{i}-2026-1C",
            }
            for i in range(n_delete)
        ],
    )
    render_panel_divergencias("2026-1C", drift)


@pytest.fixture
def llamadas(monkeypatch):
    """Parchea la base y el servicio del panel; registra las llamadas."""
    reg = SimpleNamespace(sync=[], promover=[])

    def fake_sync(_s, ciclo_id, apply=False):
        reg.sync.append((ciclo_id, apply))
        return SimpleNamespace(n_changes=0, to_create=[], to_delete=[])

    def fake_promover(_s, materia, ciclo_id, accion):
        reg.promover.append((materia, accion))
        return True

    monkeypatch.setattr(divergencias_panel, "get_session",
                        lambda: iter([contextlib.nullcontext()]))
    monkeypatch.setattr(divergencias_panel, "change_context",
                        lambda **kw: contextlib.nullcontext())
    monkeypatch.setattr(divergencias_panel, "sync_dictados_para_ciclo", fake_sync)
    monkeypatch.setattr(divergencias_panel, "promover_a_regla", fake_promover)
    return reg


def _panel(n_create: int, n_delete: int) -> AppTest:
    at = AppTest.from_function(_panel_script, args=(n_create, n_delete))
    at.run()
    assert not at.exception, at.exception
    return at


def _boton_aplicar(at: AppTest):
    return at.button(key="btn_apply_all_divergencias_2026-1C")


def _textos(at: AppTest) -> str:
    partes = [m.value for m in at.markdown] + [c.value for c in at.caption]
    partes += [w.value for w in at.warning]
    return "\n".join(partes)


def test_boton_con_ambas_cosas_dice_cuantos_crea_y_cuantos_borra(llamadas):
    at = _panel(3, 23)
    label = _boton_aplicar(at).label
    assert "Aplicar todo" in label
    assert "3 a crear" in label
    assert "23 a borrar" in label


def test_boton_sin_huerfanos_se_llama_crear_los_faltantes(llamadas):
    at = _panel(3, 0)
    assert _boton_aplicar(at).label == "⚡ Crear los 3 faltantes"


def test_boton_solo_huerfanos_dice_borrar(llamadas):
    at = _panel(0, 23)
    assert _boton_aplicar(at).label == "⚡ Borrar los 23 huérfanos"


def test_sin_huerfanos_aplica_directo_sin_confirmar(llamadas):
    at = _panel(3, 0)
    _boton_aplicar(at).click()
    at.run()
    assert llamadas.sync == [("2026-1C", True)]


def test_con_huerfanos_el_primer_clic_pide_confirmacion_y_no_borra(llamadas):
    at = _panel(3, 23)
    _boton_aplicar(at).click()
    at.run()
    assert llamadas.sync == []
    texto = _textos(at)
    assert "23" in texto and "huérfano" in texto
    assert "3" in texto
    claves = {b.key for b in at.button}
    assert "btn_apply_all_confirm_2026-1C" in claves
    assert "btn_apply_all_cancel_2026-1C" in claves


def test_confirmar_aplica_una_sola_vez(llamadas):
    at = _panel(3, 23)
    _boton_aplicar(at).click()
    at.run()
    at.button(key="btn_apply_all_confirm_2026-1C").click()
    at.run()
    assert llamadas.sync == [("2026-1C", True)]


def test_cancelar_no_aplica_y_vuelve_al_boton(llamadas):
    at = _panel(3, 23)
    _boton_aplicar(at).click()
    at.run()
    at.button(key="btn_apply_all_cancel_2026-1C").click()
    at.run()
    assert llamadas.sync == []
    assert "btn_apply_all_divergencias_2026-1C" in {b.key for b in at.button}


def test_el_panel_explica_la_diferencia_con_crear_dictados(llamadas):
    texto = _textos(_panel(3, 23))
    assert "Crear Dictados" in texto
    assert "nunca borra" in texto


def test_omitir_en_regla_aclara_que_es_de_la_materia_y_no_cambia_el_ciclo(llamadas):
    at = _panel(3, 0)
    boton = at.button(key="btn_skip_rule_2026-1C_C0")
    ayuda = boton.proto.help
    assert "materia" in ayuda
    assert "todos los ciclos" in ayuda
    boton.click()
    at.run()
    assert llamadas.promover == [("C0", "omitir-en-regla")]
    aviso = " ".join(t.value for t in at.toast)
    assert "materia" in aviso
    assert "este ciclo no cambia" in aviso.lower()


# ---------------------------------------------------------------------------
# Página: los atributos de la materia se distinguen de los del ciclo
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def pagina() -> str:
    return PAGINA.read_text(encoding="utf-8")


@pytest.mark.parametrize("frase", [
    "📚 Recursado (materia)",
    "📆 Virtual (este ciclo)",
    "Recursado (materia, todos los ciclos)",
    "Virtual (sólo este ciclo)",
    "sólo agrega los que faltan",
    "nunca borra",
])
def test_la_pagina_rotula_el_alcance_de_cada_atributo(pagina, frase):
    assert frase in pagina


def test_la_pagina_ya_no_nombra_botones_que_no_existen(pagina):
    assert "🔄 Recalcular" not in pagina  # el botón se llama "Sincronizar según reglas"
    assert "[⚡ Aplicar todo]" not in pagina  # el botón cambió de nombre


# ---------------------------------------------------------------------------
# Servicio: lo que los textos prometen (no cambia qué hace cada botón)
# ---------------------------------------------------------------------------

@pytest.fixture
def session():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


@pytest.fixture
def ciclo_con_un_faltante_y_un_huerfano(session):
    session.add(CarreraDB(codigo="K", nombre="K"))
    pv = PlanCarreraVersionDB(
        id=str(uuid.uuid4()), carrera_codigo="K", nombre="Plan K",
        fecha_creacion=date(2025, 1, 1),
    )
    session.add(pv)
    for cod in ("VIEJA", "NUEVA"):
        session.add(MateriaDB(
            codigo=cod, nombre=cod, periodo="cuatrimestral", active=True,
        ))
    session.flush()
    ciclo = CicloDB(
        id="2025-1C", anio=2025, numero=1,
        fecha_inicio=date(2025, 3, 10), fecha_fin=date(2025, 7, 5),
    )
    session.add(ciclo)
    session.flush()
    session.add(CicloPlanVersionDB(ciclo_id=ciclo.id, plan_version_id=pv.id))
    session.add(PlanEstudioDB(
        plan_version_id=pv.id, materia_codigo="VIEJA", carrera_codigo="K",
        anio_plan=1, cuatrimestre_plan="1C",
    ))
    session.commit()
    create_dictados_for_ciclo(session, ciclo.id)  # VIEJA queda con dictado
    # Cambia el plan: VIEJA sale (huérfana) y NUEVA entra (sin dictado).
    pe = session.exec(select(PlanEstudioDB)).first()
    session.delete(pe)
    session.add(PlanEstudioDB(
        plan_version_id=pv.id, materia_codigo="NUEVA", carrera_codigo="K",
        anio_plan=1, cuatrimestre_plan="1C",
    ))
    session.commit()
    return ciclo


def _materias_con_dictado(session, ciclo_id):
    return sorted(d.materia_codigo for d in get_dictados_for_ciclo(session, ciclo_id))


def test_crear_dictados_agrega_y_nunca_borra(session, ciclo_con_un_faltante_y_un_huerfano):
    ciclo = ciclo_con_un_faltante_y_un_huerfano
    create_dictados_for_ciclo(session, ciclo.id)
    assert _materias_con_dictado(session, ciclo.id) == ["NUEVA", "VIEJA"]


def test_aplicar_todo_agrega_y_borra_huerfanos(session, ciclo_con_un_faltante_y_un_huerfano):
    ciclo = ciclo_con_un_faltante_y_un_huerfano
    sync_dictados_para_ciclo(session, ciclo.id, apply=True)
    assert _materias_con_dictado(session, ciclo.id) == ["NUEVA"]


# ---------------------------------------------------------------------------
# "Omitir en regla" deshabilitado cuando no tiene efecto (D-029, B3)
# ---------------------------------------------------------------------------

@pytest.fixture
def ciclo_para_omitir(session):
    """Ciclo 1C con 4 materias sin dictado: exclusiva del 2C, exclusiva del
    1C, compartida entre dos carreras y anual."""
    pvs = {}
    for car in ("K", "L"):
        session.add(CarreraDB(codigo=car, nombre=car))
        pvs[car] = PlanCarreraVersionDB(
            id=str(uuid.uuid4()), carrera_codigo=car, nombre=f"Plan {car}",
            fecha_creacion=date(2025, 1, 1),
        )
        session.add(pvs[car])
    materias = {
        "EXC2C": "cuatrimestral", "MISMO": "cuatrimestral",
        "COMUN": "cuatrimestral", "ANUAL": "anual",
    }
    for cod, periodo in materias.items():
        session.add(MateriaDB(codigo=cod, nombre=cod, periodo=periodo, active=True))
    session.flush()
    ciclo = CicloDB(
        id="2025-1C", anio=2025, numero=1,
        fecha_inicio=date(2025, 3, 10), fecha_fin=date(2025, 7, 5),
    )
    session.add(ciclo)
    session.flush()
    for car in ("K", "L"):
        session.add(CicloPlanVersionDB(ciclo_id=ciclo.id, plan_version_id=pvs[car].id))

    def pe(car, cod, cuatri):
        session.add(PlanEstudioDB(
            plan_version_id=pvs[car].id, materia_codigo=cod, carrera_codigo=car,
            anio_plan=1, cuatrimestre_plan=cuatri,
        ))
    pe("K", "EXC2C", "2C")
    pe("K", "MISMO", "1C")
    pe("K", "COMUN", "2C")
    pe("L", "COMUN", "2C")
    pe("K", "ANUAL", "anual")
    session.commit()
    return ciclo


def _items_to_create(session, ciclo_id):
    from src.services.dictado_service import get_drift_summary
    return {it["materia_codigo"]: it for it in get_drift_summary(session, ciclo_id).to_create}


def test_el_diagnostico_marca_cuando_omitir_no_tiene_efecto(session, ciclo_para_omitir):
    items = _items_to_create(session, ciclo_para_omitir.id)
    assert set(items) == {"EXC2C", "MISMO", "COMUN", "ANUAL"}
    assert items["EXC2C"]["omitir_sin_efecto"] is None
    assert items["MISMO"]["omitir_sin_efecto"] is None  # sirve en ciclos del otro cuatrimestre
    assert "compartida" in items["COMUN"]["omitir_sin_efecto"]
    assert "anual" in items["ANUAL"]["omitir_sin_efecto"]


@pytest.mark.parametrize("materia,efectivo", [
    ("EXC2C", True), ("COMUN", False), ("ANUAL", False),
])
def test_la_marca_coincide_con_lo_que_pasa_de_verdad(session, ciclo_para_omitir, materia, efectivo):
    """Omitir en regla saca la fila del diagnóstico sólo si tenía efecto."""
    from src.services.dictado_service import promover_a_regla
    promover_a_regla(session, materia, ciclo_para_omitir.id, accion="omitir-en-regla")
    sigue = materia in _items_to_create(session, ciclo_para_omitir.id)
    assert sigue is (not efectivo)


def test_omitir_en_materia_del_mismo_cuatrimestre_aplica_al_otro_cuatrimestre(session, ciclo_para_omitir):
    """Por eso 'mismo cuatrimestre' no se deshabilita: no cambia este ciclo
    pero sí los del cuatrimestre opuesto."""
    from src.services.dictado_service import get_drift_summary, promover_a_regla
    promover_a_regla(session, "MISMO", ciclo_para_omitir.id, accion="omitir-en-regla")
    assert "MISMO" in _items_to_create(session, ciclo_para_omitir.id)  # este ciclo: igual
    session.add(CicloDB(
        id="2025-2C", anio=2025, numero=2,
        fecha_inicio=date(2025, 8, 11), fecha_fin=date(2025, 12, 5),
    ))
    session.flush()
    for l in session.exec(select(CicloPlanVersionDB).where(
            CicloPlanVersionDB.ciclo_id == "2025-1C")).all():
        session.add(CicloPlanVersionDB(ciclo_id="2025-2C", plan_version_id=l.plan_version_id))
    session.commit()
    assert "MISMO" not in {it["materia_codigo"] for it in get_drift_summary(session, "2025-2C").to_create}


def _panel_omitir_script(razon_comun: str | None) -> None:
    from src.services.dictado_service import DriftSummary
    from src.ui.divergencias_panel import render_panel_divergencias

    def it(cod, razon):
        return {
            "materia_codigo": cod, "materia_nombre": cod,
            "carrera_nombre": "K", "razon": "falta", "anio_plan": 1,
            "cuatrimestre_plan": "1C", "omitir_sin_efecto": razon,
        }
    render_panel_divergencias("2026-1C", DriftSummary(to_create=[
        it("EFECTIVA", None), it("COMUN", razon_comun), it("ANUAL", "Es anual."),
    ]))


def test_el_boton_se_deshabilita_con_la_razon_en_el_tooltip(llamadas):
    razon = "Es compartida por varias carreras: la regla nunca la omite."
    at = AppTest.from_function(_panel_omitir_script, args=(razon,))
    at.run()
    assert not at.exception, at.exception
    comun = at.button(key="btn_skip_rule_2026-1C_COMUN")
    assert comun.disabled is True
    assert razon in comun.proto.help
    assert at.button(key="btn_skip_rule_2026-1C_ANUAL").disabled is True
    assert at.button(key="btn_skip_rule_2026-1C_EFECTIVA").disabled is False


def test_omitir_todas_cuenta_y_aplica_solo_las_que_tienen_efecto(llamadas):
    at = AppTest.from_function(_panel_omitir_script, args=("Compartida.",))
    at.run()
    bulk = at.button(key="btn_bulk_omitir_2026-1C")
    assert "(1)" in bulk.label  # sólo EFECTIVA
    bulk.click()
    at.run()
    at.button(key="btn_bulk_confirm_omitir_2026-1C").click()
    at.run()
    assert llamadas.promover == [("EFECTIVA", "omitir-en-regla")]
