"""Etiquetas e Inicio (R5-05 y R5-09 de la ronda 5 de revision-predemo)."""
from __future__ import annotations

import re
from pathlib import Path

from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

from src.database.models import (
    CicloDB, ComisionDB, MateriaDB, PlanificacionCursadaDB, ScheduleDB,
)
from src.services.comision_service import contar_comisiones_de_planes
from src.ui.historial_widget import ORIGIN_LABEL, _fmt_origin

RAIZ = Path(__file__).resolve().parent.parent


class TestEtiquetasDeOrigen:
    def test_lp_run_se_muestra_como_asignador_de_aulas(self):
        assert _fmt_origin("lp:run") == "Asignador de aulas"

    def test_todo_origen_que_el_codigo_emite_tiene_etiqueta(self):
        """Un origen nuevo sin etiqueta se vería crudo ('origen: lp:run')."""
        usados = set()
        for carpeta in ("src", "app"):
            for ruta in (RAIZ / carpeta).rglob("*.py"):
                usados |= set(re.findall(
                    r'origin\s*=\s*"([a-z]+(?::[a-z]+)?)"', ruta.read_text(),
                ))
        usados.discard("auto")  # el default ya tiene etiqueta
        faltan = sorted(o for o in usados if o not in ORIGIN_LABEL)
        assert faltan == []


class TestComisionesDeInicio:
    def _session(self):
        engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        SQLModel.metadata.create_all(engine)
        return Session(engine)

    def test_cuenta_solo_las_comisiones_de_planes(self):
        from datetime import date
        with self._session() as s:
            s.add_all([
                MateriaDB(codigo="M1", nombre="M1"),
                CicloDB(id="2026-1C", anio=2026, numero=1,
                        fecha_inicio=date(2026, 3, 9), fecha_fin=date(2026, 7, 3)),
            ])
            s.commit()
            s.add(PlanificacionCursadaDB(id="p", nombre="P", ciclo_id="2026-1C"))
            s.add(ScheduleDB(
                id="sch", nombre="Cron", ciclo_id="2026-1C",
                fecha_upload=date(2026, 3, 1),
            ))
            s.commit()
            for i in (1, 2):  # del plan
                s.add(ComisionDB(
                    id=f"p{i}", materia_codigo="M1", plan_cursada_id="p",
                    comision_key=f"M1-p{i}", nombre=f"C{i}", numero=i, cupo=30,
                ))
            for i in (1, 2, 3):  # plantillas del cronograma
                s.add(ComisionDB(
                    id=f"t{i}", materia_codigo="M1", schedule_id="sch",
                    comision_key=f"M1-t{i}", nombre=f"T{i}", numero=i, cupo=30,
                ))
            s.commit()
            assert contar_comisiones_de_planes(s) == 2
