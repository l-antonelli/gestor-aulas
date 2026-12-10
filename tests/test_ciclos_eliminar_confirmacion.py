"""Eliminar un ciclo pide confirmación y no arranca con uno elegido (R1-03).

Antes, en Ciclos → Ciclos, "Eliminar" borraba el ciclo y todo su plan (planes,
comisiones, horarios) con un solo clic, con 2026-1C preseleccionado: un clic de
más en plena demo se llevaba el caso. Ahora hay que elegir el ciclo, apretar
"Eliminar", leer qué se borra y confirmar en un segundo paso.
"""

from __future__ import annotations

import uuid
from datetime import date, time
from pathlib import Path

import pytest
from sqlalchemy.pool import NullPool
from sqlalchemy import text
from sqlmodel import Session, SQLModel, create_engine, select
from streamlit.testing.v1 import AppTest

from src.database import connection
from src.database.models import (
    CicloDB, ComisionDB, HorarioDB, MateriaDB, PlanificacionCursadaDB, SedeDB,
    ScheduleDB, ScheduleEntryDB, ScheduleValidationDB,
)

PAGINA = str(Path(__file__).resolve().parents[1] / "app" / "pages" / "4_📆_Ciclos.py")


@pytest.fixture
def base_temporal(tmp_path, monkeypatch):
    eng = create_engine(
        f"sqlite:///{tmp_path / 'ciclos.db'}",
        poolclass=NullPool, connect_args={"check_same_thread": False},
    )
    SQLModel.metadata.create_all(eng)
    monkeypatch.setattr(connection, "engine", eng)
    with Session(eng) as s:
        s.add(SedeDB(id=str(uuid.uuid4()), nombre="Sede de prueba"))
        s.add(MateriaDB(codigo="M1", nombre="Materia 1", periodo="cuatrimestral", active=True))
        s.add(CicloDB(id="2026-1C", anio=2026, numero=1,
                      fecha_inicio=date(2026, 3, 10), fecha_fin=date(2026, 7, 5)))
        s.add(CicloDB(id="2026-2C", anio=2026, numero=2,
                      fecha_inicio=date(2026, 8, 10), fecha_fin=date(2026, 12, 5)))
        s.flush()
        s.add(PlanificacionCursadaDB(id="p1", nombre="Plan v0", ciclo_id="2026-1C"))
        s.flush()
        for n in (1, 2):
            com = ComisionDB(
                id=f"c{n}", materia_codigo="M1", plan_cursada_id="p1",
                comision_key=f"M1-00{n}", nombre=f"Com {n}", numero=n, cupo=30,
                coef_asignacion=1.0,
            )
            s.add(com)
            s.flush()
            s.add(HorarioDB(
                id=f"h{n}a", comision_id=f"c{n}", codigo_materia="M1", dia="Lunes",
                hora_inicio=time(8, 0), hora_fin=time(10, 0), tipo_clase="teorica",
            ))
        s.add(HorarioDB(
            id="h2b", comision_id="c2", codigo_materia="M1", dia="Martes",
            hora_inicio=time(8, 0), hora_fin=time(10, 0), tipo_clase="teorica",
        ))
        s.commit()
    return eng


def _abrir() -> AppTest:
    at = AppTest.from_file(PAGINA, default_timeout=120)
    at.run()
    assert not at.exception, at.exception
    return at


def _textos(at: AppTest) -> str:
    partes = [m.value for m in at.markdown] + [c.value for c in at.caption]
    partes += [w.value for w in at.warning] + [e.value for e in at.error]
    return "\n".join(partes)


def _hay(at: AppTest, key: str) -> bool:
    return any(b.key == key for b in at.button)


def _cuenta(eng, modelo) -> int:
    with Session(eng) as s:
        return len(s.exec(select(modelo)).all())


def test_no_hay_ciclo_preseleccionado_y_eliminar_no_se_puede_apretar(base_temporal):
    at = _abrir()
    assert at.selectbox(key="delete_ciclo").value is None
    assert at.button(key="btn_delete_ciclo").disabled


def test_el_primer_clic_no_borra_y_dice_que_se_va_a_borrar(base_temporal):
    eng = base_temporal
    at = _abrir()
    at.selectbox(key="delete_ciclo").select("2026-1C")
    at.run()
    at.button(key="btn_delete_ciclo").click()
    at.run()
    assert not at.exception, at.exception

    assert _cuenta(eng, CicloDB) == 2
    assert _cuenta(eng, PlanificacionCursadaDB) == 1
    texto = _textos(at)
    assert "2026-1C" in texto
    assert "1 plan" in texto
    assert "2 comisiones" in texto
    assert "3 horarios" in texto
    assert _hay(at, "btn_confirm_delete_ciclo")


def test_confirmar_borra_el_ciclo_y_su_plan(base_temporal):
    eng = base_temporal
    at = _abrir()
    at.selectbox(key="delete_ciclo").select("2026-1C")
    at.run()
    at.button(key="btn_delete_ciclo").click()
    at.run()
    at.button(key="btn_confirm_delete_ciclo").click()
    at.run()
    assert not at.exception, at.exception

    with Session(eng) as s:
        assert [c.id for c in s.exec(select(CicloDB)).all()] == ["2026-2C"]
    assert _cuenta(eng, PlanificacionCursadaDB) == 0
    assert _cuenta(eng, ComisionDB) == 0
    assert _cuenta(eng, HorarioDB) == 0


def test_cancelar_no_borra_nada_y_vuelve_al_primer_paso(base_temporal):
    eng = base_temporal
    at = _abrir()
    at.selectbox(key="delete_ciclo").select("2026-1C")
    at.run()
    at.button(key="btn_delete_ciclo").click()
    at.run()
    at.button(key="btn_cancel_delete_ciclo").click()
    at.run()

    assert _cuenta(eng, CicloDB) == 2
    assert _cuenta(eng, HorarioDB) == 3
    assert not _hay(at, "btn_confirm_delete_ciclo")


def test_cambiar_de_ciclo_despues_del_primer_clic_pide_empezar_de_nuevo(base_temporal):
    eng = base_temporal
    at = _abrir()
    at.selectbox(key="delete_ciclo").select("2026-1C")
    at.run()
    at.button(key="btn_delete_ciclo").click()
    at.run()
    assert _hay(at, "btn_confirm_delete_ciclo")

    at.selectbox(key="delete_ciclo").select("2026-2C")
    at.run()

    assert not _hay(at, "btn_confirm_delete_ciclo")
    assert _cuenta(eng, CicloDB) == 2


def test_borrar_el_ciclo_no_deja_comisiones_plantilla_ni_validaciones_huerfanas(base_temporal):
    """Un cronograma real tiene comisiones "plantilla" (ComisionDB con
    schedule_id) y validaciones: si quedan, la base queda con filas que
    apuntan a un ciclo y a un cronograma que ya no existen (hallazgo 7)."""
    eng = base_temporal
    with Session(eng) as s:
        s.add(ScheduleDB(
            id="sch1", ciclo_id="2026-1C", nombre="Cronograma",
            fecha_upload=date(2026, 3, 1),
        ))
        s.flush()
        for n in (1, 2):
            s.add(ComisionDB(
                id=f"pl{n}", materia_codigo="M1", schedule_id="sch1",
                comision_key=f"M1-S{n}", nombre=f"Plantilla {n}", numero=n,
                cupo=30, coef_asignacion=1.0,
            ))
        s.flush()
        s.add(ScheduleEntryDB(
            id="e1", schedule_id="sch1", codigo_materia="M1", dia="Lunes",
            hora_inicio=time(8, 0), hora_fin=time(10, 0), comision_id="pl1",
        ))
        s.add(ScheduleValidationDB(
            schedule_id="sch1", ciclo_id="2026-1C", entry_count_at_validation=1,
            n_materias=1, n_clases=1, total_horas=2.0, n_esperadas=1,
            n_cubiertas=1, n_faltantes=0,
        ))
        s.commit()

    at = _abrir()
    at.selectbox(key="delete_ciclo").select("2026-1C")
    at.run()
    at.button(key="btn_delete_ciclo").click()
    at.run()
    at.button(key="btn_confirm_delete_ciclo").click()
    at.run()
    assert not at.exception, at.exception

    assert _cuenta(eng, ScheduleDB) == 0
    assert _cuenta(eng, ScheduleEntryDB) == 0
    assert _cuenta(eng, ScheduleValidationDB) == 0
    assert _cuenta(eng, ComisionDB) == 0
    with Session(eng) as s:
        assert s.exec(text("PRAGMA foreign_key_check")).all() == []
