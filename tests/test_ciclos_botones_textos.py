"""Textos y confirmación de los botones de la página de Ciclos (D-027).

- "Crear dictados" sólo agrega; el panel tiene un botón masivo que sólo borra
  los huérfanos (D-029/D-037: ya no existe "Aplicar todo").
- El botón del panel muestra cuántos se borran y pide confirmación en dos
  pasos.
- Una excepción 🔶 deliberada no cuenta como discrepancia (D-050, C9).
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

def _panel_script(n_create: int, n_delete: int, n_exc: int = 0) -> None:
    from src.services.dictado_service import DriftSummary
    from src.ui.divergencias_panel import render_panel_divergencias

    def item(prefijo, i, **extra):
        return {
            "materia_codigo": f"{prefijo}{i}", "materia_nombre": f"{prefijo} {i}",
            "carrera_nombre": "Carrera", "razon": "falta",
            "anio_plan": 1, "cuatrimestre_plan": "1C",
            "dictado_id": f"id{prefijo}{i}", "dictado_codigo": f"{prefijo}{i}-2026-1C",
            "omitir_sin_efecto": None, **extra,
        }
    drift = DriftSummary(
        to_create=[item("C", i) for i in range(n_create)],
        to_delete=[item("D", i) for i in range(n_delete)],
        rule_says_skip_but_exists=[item("E", i) for i in range(n_exc)],
    )
    render_panel_divergencias("2026-1C", drift)


@pytest.fixture
def llamadas(monkeypatch):
    """Parchea la base y los servicios del panel; registra las llamadas."""
    reg = SimpleNamespace(borrar=[], promover=[], crear=[])

    def fake_borrar(_s, ciclo_id, dictado_id):
        reg.borrar.append((ciclo_id, dictado_id))
        return True

    def fake_promover(_s, materia, ciclo_id, accion):
        reg.promover.append((materia, accion))
        return True

    def fake_crear(_s, ciclo_id, materia):
        reg.crear.append((ciclo_id, materia))

    monkeypatch.setattr(divergencias_panel, "get_session",
                        lambda: iter([contextlib.nullcontext()]))
    monkeypatch.setattr(divergencias_panel, "change_context",
                        lambda **kw: contextlib.nullcontext())
    monkeypatch.setattr(divergencias_panel, "borrar_dictado_de_ciclo", fake_borrar)
    monkeypatch.setattr(divergencias_panel, "promover_a_regla", fake_promover)
    monkeypatch.setattr(divergencias_panel, "create_dictado_for_materia", fake_crear)
    return reg


def _panel(n_create: int, n_delete: int, n_exc: int = 0) -> AppTest:
    at = AppTest.from_function(_panel_script, args=(n_create, n_delete, n_exc))
    at.run()
    assert not at.exception, at.exception
    return at


def _textos(at: AppTest) -> str:
    partes = [m.value for m in at.markdown] + [c.value for c in at.caption]
    partes += [w.value for w in at.warning] + [t.value for t in at.toast]
    partes += [e.label for e in at.expander]
    return "\n".join(partes)


def _claves(at: AppTest) -> set:
    return {b.key for b in at.button}


# --- etiquetas puras ------------------------------------------------------

@pytest.mark.parametrize("n,esperado", [
    (0, "➕ Crear dictados (ya están todos)"),
    (1, "➕ Crear el dictado que falta"),
    (3, "➕ Crear los 3 dictados que faltan"),
])
def test_etiqueta_crear_faltantes(n, esperado):
    assert divergencias_panel.etiqueta_crear_faltantes(n) == esperado


@pytest.mark.parametrize("n,esperado", [
    (1, "🗑️ Borrar el dictado cuya materia ya no está en el plan"),
    (23, "🗑️ Borrar los 23 dictados cuya materia ya no está en el plan"),
])
def test_etiqueta_borrar_huerfanos(n, esperado):
    assert divergencias_panel.etiqueta_borrar_huerfanos(n) == esperado


# --- título y secciones ---------------------------------------------------

def test_el_titulo_dice_que_falta_que_sobra_y_cuantas_excepciones(llamadas):
    texto = _textos(_panel(3, 23, 5))
    assert "El ciclo no coincide con el plan" in texto
    assert "faltan 3" in texto and "sobran 23" in texto
    assert "🔶 5 excepciones" in texto
    for viejo in ("Divergencias", "la regla dice que no", "huérfanos", "Aplicar todo"):
        assert viejo not in texto, viejo


@pytest.mark.parametrize("n,esperado", [(0, "🔶 0 excepciones"), (1, "🔶 1 excepción"), (2, "🔶 2 excepciones")])
def test_el_titulo_concuerda_en_singular_y_plural(llamadas, n, esperado):
    texto = _textos(_panel(1, 0, n))
    assert esperado in texto
    if n == 1:
        assert "1 excepciones" not in texto


def test_una_excepcion_sola_no_es_una_discrepancia(llamadas):
    at = _panel(0, 0, 1)
    texto = _textos(at)
    assert "no coincide con el plan" not in texto
    assert "El ciclo coincide con el plan" in texto
    assert "🔶 1 excepción" in texto
    assert not at.warning


def test_la_leyenda_deliberada_concuerda_con_la_cantidad(llamadas):
    assert "🔶 1 excepción (deliberada)" in _textos(_panel(0, 0, 1))
    assert "🔶 2 excepciones (deliberadas)" in _textos(_panel(0, 0, 2))


def test_con_faltantes_o_sobrantes_sigue_avisando_que_no_coincide(llamadas):
    assert "no coincide con el plan" in _textos(_panel(1, 0, 2))
    assert "no coincide con el plan" in _textos(_panel(0, 2, 1))


def test_las_secciones_hablan_de_faltan_sobran_y_excepciones(llamadas):
    at = _panel(3, 23, 5)
    etiquetas = [e.label for e in at.expander]
    assert any(e.startswith("➕ Faltan estos dictados (3)") for e in etiquetas)
    assert any(e.startswith("🗑️ Sobran") and "(23)" in e for e in etiquetas)
    assert any(e.startswith("🔶 Excepciones") and "(5)" in e for e in etiquetas)


# --- borrado masivo (sólo borra) -------------------------------------------

def test_no_hay_boton_masivo_que_mezcle_crear_y_borrar(llamadas):
    at = _panel(3, 23)
    assert "btn_apply_all_divergencias_2026-1C" not in _claves(at)
    assert "Aplicar todo" not in " ".join(b.label for b in at.button)


def test_el_boton_masivo_solo_borra_y_dice_cuantos(llamadas):
    at = _panel(3, 23)
    assert at.button(key="btn_borrar_huerfanos_2026-1C").label == (
        "🗑️ Borrar los 23 dictados cuya materia ya no está en el plan"
    )


def test_sin_huerfanos_no_hay_boton_de_borrar(llamadas):
    assert "btn_borrar_huerfanos_2026-1C" not in _claves(_panel(3, 0))


def test_el_primer_clic_pide_confirmacion_y_no_borra(llamadas):
    at = _panel(3, 23)
    at.button(key="btn_borrar_huerfanos_2026-1C").click()
    at.run()
    assert llamadas.borrar == []
    texto = _textos(at)
    assert "23" in texto and "sin dictado" in texto  # las clases quedan sin dictado
    assert "btn_borrar_huerfanos_confirm_2026-1C" in _claves(at)
    assert "btn_borrar_huerfanos_cancel_2026-1C" in _claves(at)


def test_confirmar_borra_todos_los_huerfanos_y_nada_mas(llamadas):
    at = _panel(3, 4)
    at.button(key="btn_borrar_huerfanos_2026-1C").click()
    at.run()
    at.button(key="btn_borrar_huerfanos_confirm_2026-1C").click()
    at.run()
    assert [d for _, d in llamadas.borrar] == [f"idD{i}" for i in range(4)]
    assert llamadas.crear == []  # ya no crea nada


def test_cancelar_no_borra_y_vuelve_al_boton(llamadas):
    at = _panel(3, 23)
    at.button(key="btn_borrar_huerfanos_2026-1C").click()
    at.run()
    at.button(key="btn_borrar_huerfanos_cancel_2026-1C").click()
    at.run()
    assert llamadas.borrar == []
    assert "btn_borrar_huerfanos_2026-1C" in _claves(at)


# --- botones por fila: dicen el efecto neto --------------------------------

def test_los_botones_de_fila_dicen_el_efecto_neto(llamadas):
    at = _panel(2, 1, 1)
    assert at.button(key="btn_create_2026-1C_C0").label == "✅ Crear dictado"
    assert at.button(key="btn_skip_rule_2026-1C_C0").label == "🚫 Recursado de la materia: No"
    assert at.button(key="btn_promote_2026-1C_E0").label == "✔️ Recursado de la materia: Sí"
    assert at.button(key="btn_delete_orphan_2026-1C_idD0").label == "🗑️ Borrar dictado"
    assert at.button(key="btn_delete_keep_2026-1C_idE0").label == "🗑️ Borrar dictado"


def test_los_masivos_de_recursado_dicen_el_valor_y_cuantas_materias(llamadas):
    at = _panel(3, 0, 5)
    assert at.button(key="btn_bulk_omitir_2026-1C").label == "🚫 Recursado: No en las 3 materias"
    assert at.button(key="btn_bulk_promover_2026-1C").label == "✔️ Recursado: Sí en las 5 materias"
    assert _panel(1, 0, 1).button(key="btn_bulk_omitir_2026-1C").label == "🚫 Recursado: No en 1 materia"


def test_confirmacion_del_masivo_dice_el_valor_y_el_alcance(llamadas):
    at = _panel(3, 0)
    at.button(key="btn_bulk_omitir_2026-1C").click()
    at.run()
    texto = _textos(at)
    assert "Recursado = No" in texto and "3 materias" in texto
    assert "todos los ciclos" in texto and "no crea ni borra dictados de este ciclo" in texto


def test_omitir_en_regla_dice_el_valor_guardado_y_que_el_ciclo_no_cambia(llamadas):
    at = _panel(3, 0)
    boton = at.button(key="btn_skip_rule_2026-1C_C0")
    ayuda = boton.proto.help
    assert "Recursado = No" in ayuda and "todos los ciclos" in ayuda
    boton.click()
    at.run()
    assert llamadas.promover == [("C0", "omitir-en-regla")]
    aviso = " ".join(t.value for t in at.toast)
    assert "Recursado de la materia = No" in aviso
    assert "este ciclo no cambia" in aviso.lower()


def test_promover_dice_el_valor_guardado_y_que_el_ciclo_no_cambia(llamadas):
    at = _panel(0, 0, 2)
    at.button(key="btn_promote_2026-1C_E0").click()
    at.run()
    assert llamadas.promover == [("E0", "crear-en-regla")]
    aviso = " ".join(t.value for t in at.toast)
    assert "Recursado de la materia = Sí" in aviso
    assert "este ciclo no cambia" in aviso.lower()


def test_el_panel_no_explica_con_parrafos_lo_que_el_boton_ya_dice(llamadas):
    texto = _textos(_panel(3, 23, 5))
    assert "Crear Dictados" not in texto
    assert "nunca borra" not in texto


# ---------------------------------------------------------------------------
# Página: textos del código fuente que no pasan por AppTest
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def pagina() -> str:
    return PAGINA.read_text(encoding="utf-8")


@pytest.mark.parametrize("viejo", [
    "Sincronizar", "🔄", "[⚡ Aplicar todo]", "Recalcular",
    "Aplicar cambios", "Cambios pendientes",
])
def test_la_pagina_ya_no_nombra_botones_ni_textos_que_cambiaron(pagina, viejo):
    assert viejo not in pagina


@pytest.mark.parametrize("nuevo", [
    "Cambios sin guardar",
    "Recursado de la materia (todos los ciclos)",
    "Modalidad en este ciclo",
    "🎓 La carrera dicta recursado",
    "Recursado propio (Sí/No)",
])
def test_la_pagina_usa_los_textos_nuevos(pagina, nuevo):
    assert nuevo in pagina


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


def test_el_diagnostico_solo_mira_no_cambia_nada(session, ciclo_con_un_faltante_y_un_huerfano):
    """`sync_dictados_para_ciclo` ya no aplica nada: la UI crea y borra con
    `create_dictados_for_ciclo` y `borrar_dictado_de_ciclo`."""
    import inspect
    ciclo = ciclo_con_un_faltante_y_un_huerfano
    assert "apply" not in inspect.signature(sync_dictados_para_ciclo).parameters
    sync = sync_dictados_para_ciclo(session, ciclo.id)
    assert [i["materia_codigo"] for i in sync.to_create] == ["NUEVA"]
    assert [i["materia_codigo"] for i in sync.to_delete] == ["VIEJA"]
    assert _materias_con_dictado(session, ciclo.id) == ["VIEJA"]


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
    assert "1 materia" in bulk.label  # sólo EFECTIVA
    bulk.click()
    at.run()
    at.button(key="btn_bulk_confirm_omitir_2026-1C").click()
    at.run()
    assert llamadas.promover == [("EFECTIVA", "omitir-en-regla")]
