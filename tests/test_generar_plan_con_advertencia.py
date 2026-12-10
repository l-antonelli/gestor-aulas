"""Generar plan desde un cronograma con problemas de contenido (R5-03, D-076).

Decisión de Luciano: "Permitir con advertencia". Un cronograma validado y al
día, pero con faltantes, conflictos o caminos imposibles, se puede usar para
generar un plan si el usuario confirma explícitamente una lista de esos
problemas. Uno sin validar o con cambios posteriores sigue sin poder usarse
(sus números no son confiables).
"""
from __future__ import annotations

from src.services.cronograma_validation_service import (
    ValidationStatus,
    texto_advertencia_generar_plan,
)


def _estado(*, validado=True, stale=False, problemas=()) -> ValidationStatus:
    return ValidationStatus(
        validation=object() if validado else None,  # type: ignore[arg-type]
        stale=stale,
        problemas=list(problemas),
        listo_para_plan=validado and not stale and not problemas,
        badge="",
    )


class TestGenerableConAdvertencia:
    def test_validado_al_dia_con_problemas_se_puede_con_advertencia(self):
        e = _estado(problemas=["29 materias faltantes"])
        assert e.listo_para_plan is False
        assert e.generable_con_advertencia is True

    def test_listo_no_necesita_advertencia(self):
        assert _estado().generable_con_advertencia is False

    def test_sin_validar_no_se_puede(self):
        assert _estado(validado=False).generable_con_advertencia is False

    def test_con_cambios_posteriores_no_se_puede(self):
        e = _estado(stale=True, problemas=["2 conflictos de horario"])
        assert e.generable_con_advertencia is False


class TestTextoAdvertencia:
    def test_lista_cada_problema_y_pide_confirmar(self):
        t = texto_advertencia_generar_plan(
            "Horarios 1C 2026 Consolidados",
            [
                "29 materias faltantes",
                "2 conflictos de horario intra-grupo",
                "2 bloqueos de camino de cursada",
            ],
        )
        assert "**Horarios 1C 2026 Consolidados**" in t
        for p in (
            "29 materias faltantes",
            "2 conflictos de horario intra-grupo",
            "2 bloqueos de camino de cursada",
        ):
            assert f"- {p}" in t
        assert "confirmá" in t.lower()


# --- En la página (AppTest sobre una copia de la base de ejemplo) -------------

import shutil
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.pool import NullPool
from sqlmodel import Session, create_engine, select
from streamlit.testing.v1 import AppTest

from src.database import connection
from src.database.models import PlanificacionCursadaDB
from src.services.cronograma_validation_service import clave_aceptacion_problemas

RAIZ = Path(__file__).resolve().parents[1]
PAGINA = str(RAIZ / "app" / "pages" / "5_📊_Cursada.py")
EJEMPLO = RAIZ / "data" / "ejemplos" / "database_con_corrida.db"
PLAN_DEL_EJEMPLO = "39be3a9a-9b30-482e-bfe1-6f8f08ef48c1"


class TestClaveAceptacion:
    def test_cambia_si_cambian_los_problemas(self):
        a = clave_aceptacion_problemas("s1", ["29 materias faltantes"])
        b = clave_aceptacion_problemas("s1", ["30 materias faltantes"])
        assert a != b

    def test_es_estable_para_los_mismos_problemas(self):
        assert clave_aceptacion_problemas("s1", ["x", "y"]) == clave_aceptacion_problemas("s1", ["x", "y"])

    def test_cambia_con_el_cronograma(self):
        assert clave_aceptacion_problemas("s1", ["x"]) != clave_aceptacion_problemas("s2", ["x"])


@pytest.fixture
def base_ejemplo(tmp_path, monkeypatch):
    copia = tmp_path / "ejemplo.db"
    shutil.copy(EJEMPLO, copia)
    eng = create_engine(
        f"sqlite:///{copia}", poolclass=NullPool,
        connect_args={"check_same_thread": False},
    )
    monkeypatch.setattr(connection, "engine", eng)
    return eng


def _abrir_cursada(**estado) -> AppTest:
    """Cursada con el ciclo 2026-1C elegido en el panel lateral."""
    at = AppTest.from_file(PAGINA, default_timeout=180)
    for k, v in estado.items():
        at.session_state[k] = v
    at.run()
    at.selectbox(key="planes_ciclo_activo").set_value("2026-1C")
    at.run()
    assert not at.exception, at.exception
    return at


def _boton(at, key):
    return next((b for b in at.button if b.key == key), None)


def _casilla(at):
    return next(c for c in at.checkbox if c.key and c.key.startswith("wizard_acepta_problemas_"))


def test_el_boton_de_crear_borrador_esta_deshabilitado_hasta_aceptar(base_ejemplo):
    at = _abrir_cursada()
    assert _boton(at, "wizard_create_draft").disabled is True
    _casilla(at).check()
    at.run()
    assert _boton(at, "wizard_create_draft").disabled is False


def test_si_la_validacion_cambia_los_problemas_hay_que_aceptar_de_nuevo(base_ejemplo):
    at = _abrir_cursada()
    _casilla(at).check()
    at.run()
    assert _boton(at, "wizard_create_draft").disabled is False
    with Session(base_ejemplo) as s:  # revalidado: ahora faltan 30, no 29
        s.exec(text("update schedule_validations set n_faltantes = 30"))
        s.commit()
    at.run()
    assert not at.exception, at.exception
    assert _casilla(at).value is False
    assert _boton(at, "wizard_create_draft").disabled is True


# --- Cancelar el paso 2 del asistente pide confirmación (hallazgo 6) --------------

def _en_paso_2() -> AppTest:
    return _abrir_cursada(wizard_plan_id=PLAN_DEL_EJEMPLO)


def _hay_plan(eng) -> bool:
    with Session(eng) as s:
        return s.get(PlanificacionCursadaDB, PLAN_DEL_EJEMPLO) is not None


def test_cancelar_el_paso_2_no_borra_en_un_clic_y_dice_que_se_borra(base_ejemplo):
    at = _en_paso_2()
    _boton(at, "wizard_cancel").click()
    at.run()
    assert not at.exception, at.exception
    assert _hay_plan(base_ejemplo)
    assert any("No se puede deshacer" in w.value for w in at.warning)
    assert _boton(at, "wizard_cancel_confirm") is not None


def test_confirmar_la_cancelacion_borra_el_plan(base_ejemplo):
    at = _en_paso_2()
    _boton(at, "wizard_cancel").click()
    at.run()
    _boton(at, "wizard_cancel_confirm").click()
    at.run()
    assert not at.exception, at.exception
    assert not _hay_plan(base_ejemplo)


def test_no_cancelar_vuelve_a_editar_sin_borrar(base_ejemplo):
    at = _en_paso_2()
    _boton(at, "wizard_cancel").click()
    at.run()
    _boton(at, "wizard_cancel_keep").click()
    at.run()
    assert not at.exception, at.exception
    assert _hay_plan(base_ejemplo)
    assert _boton(at, "wizard_cancel_confirm") is None
