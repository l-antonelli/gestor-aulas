"""Mapa de saturación con los modos DURO/BLANDO reales (hallazgo 3, D-093).

Caso real (revisión del asignador, 2026-12-09): el mapa calculaba las vistas
suponiendo DURO para todos los grupos. En la base de la demo, la vista Dura
mostraba "infactibilidad segura" en Pellegrini por contar como duros los
horarios de TUIA, un grupo BLANDO, y la corrida resolvía igual. La vista
Preferida nunca usaba la primera sede de la lista blanda, y la vista Máxima
se quita (D-093).

Escenario: dos sedes con aulas, S1 (2 teóricas) y S2 (1 teórica).
- Grupo ``GD`` (DURO): sólo S1. Materia ``MD``.
- Grupo ``GB`` (parecido a TUIA): set duro {S1}, lista blanda [S2, S1].
  Materia ``MB``. En BLANDO prefiere S2 y puede ir a cualquiera.
Los dos dictan teórica el lunes 08:00-10:00.
"""

from __future__ import annotations

import pytest
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

from src.database.models import (
    AulaDB, MateriaDB, SedeDB,
)
from src.services.asignacion_aulas_helpers import (
    AulaSlot, HorarioSlot, compute_heatmap_por_sede,
)
from src.services.asignacion_aulas_service import LPConfig, run_lp
from src.services.grupo_materia_service import create_grupo, sedes_para_mapa
from src.ui.asignacion_resultado_ui import (
    VISTAS_MAPA_SATURACION,
    _recompute_heatmap_por_sede_live,
)
from tests.test_asignacion_aulas_service import (
    _add_comision_horario,
    _add_materia_con_serie,
    _seed_basic,
)


@pytest.fixture(name="session")
def session_fixture():
    eng = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(eng)
    with Session(eng) as s:
        yield s


@pytest.fixture(name="ctx")
def ctx_fixture(session):
    ctx = _seed_basic(session)  # crea la sede S1
    session.add(SedeDB(id="S2", nombre="Sede 2"))
    session.add_all([
        AulaDB(id="a1", sede_id="S1", codigo_aula="a1", nombre="A1", capacidad=30),
        AulaDB(id="a2", sede_id="S1", codigo_aula="a2", nombre="A2", capacidad=30),
        AulaDB(id="b1", sede_id="S2", codigo_aula="b1", nombre="B1", capacidad=30),
    ])
    session.commit()
    gd = create_grupo(
        session, "GD", sedes_duras=["S1"], modo_asignacion="DURO",
    )
    gb = create_grupo(
        session, "GB", sedes_duras=["S1"],
        sedes_blandas_ordenadas=["S2", "S1"], modo_asignacion="BLANDO",
    )
    for codigo, grupo in (("MD", gd), ("MB", gb)):
        _add_materia_con_serie(session, codigo, ctx["ciclo"], esperados=20)
        mat = session.get(MateriaDB, codigo)
        mat.grupo_id = grupo.id
        session.add(mat)
        session.commit()
        _add_comision_horario(session, "plan-1", codigo, "Lunes", 8, 10)
    ctx["gd"], ctx["gb"] = gd, gb
    return ctx


@pytest.fixture(name="ctx_vacio")
def ctx_vacio_fixture(session):
    """MD (grupo DURO, sólo S1) y ME (grupo BLANDO con lista blanda vacía)."""
    ctx = _seed_basic(session)
    session.add(SedeDB(id="S2", nombre="Sede 2"))
    session.add_all([
        AulaDB(id="a1", sede_id="S1", codigo_aula="a1", nombre="A1", capacidad=30),
        AulaDB(id="a2", sede_id="S1", codigo_aula="a2", nombre="A2", capacidad=30),
        AulaDB(id="b1", sede_id="S2", codigo_aula="b1", nombre="B1", capacidad=30),
    ])
    session.commit()
    gd = create_grupo(session, "GD", sedes_duras=["S1"], modo_asignacion="DURO")
    ge = create_grupo(session, "GE", sedes_duras=["S1"], modo_asignacion="BLANDO")
    for codigo, grupo in (("MD", gd), ("ME", ge)):
        _add_materia_con_serie(session, codigo, ctx["ciclo"], esperados=20)
        mat = session.get(MateriaDB, codigo)
        mat.grupo_id = grupo.id
        session.add(mat)
        session.commit()
        _add_comision_horario(session, "plan-1", codigo, "Lunes", 8, 10)
    ctx["gd"], ctx["ge"] = gd, ge
    return ctx


def _celda(heatmap: dict, sede: str, campo: str, cat: str = "teorica"):
    si = heatmap["slots"].index("08:00-08:15")
    di = heatmap["dias"].index("Lunes")
    return heatmap["data"][sede][cat][campo][si][di]


# ---------------------------------------------------------------- helper puro

def test_preferida_usa_la_sede_blanda_que_se_le_pasa():
    h = HorarioSlot(
        id="h1", dia="Lunes",
        hora_inicio=__import__("datetime").time(8, 0),
        hora_fin=__import__("datetime").time(10, 0),
        materia_codigo="M", tipo_clase="teorica",
    )
    aulas = [AulaSlot(id="a1", tipo="teorica", capacidad=30),
             AulaSlot(id="b1", tipo="teorica", capacidad=30)]
    out = compute_heatmap_por_sede(
        [h], aulas, {}, {"M": None}, {"a1": "S1", "b1": "S2"},
        {"S1": "Sede 1", "S2": "Sede 2"},
        sede_blanda_preferida_por_materia={"M": "S2"},
    )
    assert _celda(out, "S2", "demanda_preferida") == 1
    assert _celda(out, "S1", "demanda_preferida") == 0
    assert _celda(out, "S1", "demanda_dura") == 0


# --------------------------------------------------------- sedes para el mapa

def test_sedes_para_mapa_blando_prefiere_la_primera_blanda(session, ctx):
    admis, pref = sedes_para_mapa(
        session, ["MD", "MB"], {ctx["gd"].id: "DURO", ctx["gb"].id: "BLANDO"},
    )
    assert admis == {"MD": {"S1"}, "MB": None}
    assert pref == {"MB": "S2"}


def test_sedes_para_mapa_duro_no_trae_preferencia_blanda(session, ctx):
    admis, pref = sedes_para_mapa(
        session, ["MD", "MB"], {ctx["gd"].id: "DURO", ctx["gb"].id: "DURO"},
    )
    assert admis == {"MD": {"S1"}, "MB": {"S1"}}
    assert pref == {}


# ------------------------------------------------------ mapa en vivo (la UI)

def test_dura_no_cuenta_el_grupo_blando(session, ctx):
    modos = {ctx["gd"].id: "DURO", ctx["gb"].id: "BLANDO"}
    mapa = _recompute_heatmap_por_sede_live(
        session, "plan-1", modos_por_grupo=modos,
    )
    # Sólo MD sólo cabe en S1; MB (BLANDO) puede ir a cualquiera.
    assert _celda(mapa, "S1", "demanda_dura") == 1
    assert _celda(mapa, "S2", "demanda_dura") == 0


def test_dura_con_todos_los_grupos_duros_cuenta_los_dos(session, ctx):
    modos = {ctx["gd"].id: "DURO", ctx["gb"].id: "DURO"}
    mapa = _recompute_heatmap_por_sede_live(
        session, "plan-1", modos_por_grupo=modos,
    )
    assert _celda(mapa, "S1", "demanda_dura") == 2


def test_preferida_del_grupo_blando_es_su_primera_sede_blanda(session, ctx):
    modos = {ctx["gd"].id: "DURO", ctx["gb"].id: "BLANDO"}
    mapa = _recompute_heatmap_por_sede_live(
        session, "plan-1", modos_por_grupo=modos,
    )
    assert _celda(mapa, "S1", "demanda_preferida") == 1  # MD
    assert _celda(mapa, "S2", "demanda_preferida") == 1  # MB, 1ª blanda


def test_sin_modos_el_mapa_usa_los_guardados_en_cada_grupo(session, ctx):
    mapa = _recompute_heatmap_por_sede_live(session, "plan-1")
    assert _celda(mapa, "S2", "demanda_preferida") == 1


# ------------------------------------------------- mapa que guarda la corrida

def test_el_mapa_guardado_en_la_corrida_usa_los_modos_de_la_corrida(session, ctx):
    import json

    modos = {ctx["gd"].id: "DURO", ctx["gb"].id: "BLANDO"}
    run = run_lp(session, "plan-1", LPConfig(
        modos_por_grupo=modos, timeout_seconds=30,
    ))
    guardado = json.loads(run.details_json)["heatmap_por_sede"]
    en_vivo = _recompute_heatmap_por_sede_live(
        session, "plan-1", modos_por_grupo=modos,
    )
    for sede in ("S1", "S2"):
        for campo in ("demanda_dura", "demanda_preferida"):
            assert _celda(guardado, sede, campo) == _celda(en_vivo, sede, campo)
    assert _celda(guardado, "S1", "demanda_dura") == 1


# ------------------- BLANDO con lista blanda vacía (hallazgo 4, D-099)

def test_blando_con_lista_vacia_no_tiene_sede_preferida(session, ctx_vacio):
    modos = {ctx_vacio["gd"].id: "DURO", ctx_vacio["ge"].id: "BLANDO"}
    admis, pref = sedes_para_mapa(session, ["MD", "ME"], modos)
    assert admis["ME"] is None
    assert pref == {"ME": None}


def test_preferida_no_suma_las_clases_del_grupo_blando_sin_lista(session, ctx_vacio):
    modos = {ctx_vacio["gd"].id: "DURO", ctx_vacio["ge"].id: "BLANDO"}
    mapa = _recompute_heatmap_por_sede_live(
        session, "plan-1", modos_por_grupo=modos,
    )
    # Sólo MD cuenta (S1); ME no suma en ninguna sede.
    assert _celda(mapa, "S1", "demanda_preferida") == 1
    assert _celda(mapa, "S2", "demanda_preferida") == 0
    assert _celda(mapa, "S1", "demanda", "peor") == 1
    assert _celda(mapa, "S2", "demanda", "peor") == 0
    # Dura tampoco las cuenta; Total sin sede sí.
    assert _celda(mapa, "S1", "demanda_dura") == 1
    si = mapa["slots"].index("08:00-08:15")
    di = mapa["dias"].index("Lunes")
    assert mapa["total"]["data"]["teorica"]["demanda"][si][di] == 2


def test_el_inspector_no_cuenta_al_grupo_blando_sin_lista():
    import datetime as dt

    from src.services.asignacion_aulas_helpers import (
        HorarioSlot, horarios_que_intersectan_rango,
    )

    h = HorarioSlot(
        id="h1", dia="Lunes", hora_inicio=dt.time(8, 0),
        hora_fin=dt.time(10, 0), materia_codigo="ME", tipo_clase="teorica",
    )
    for sede in ("S1", "S2"):
        res = horarios_que_intersectan_rango(
            horarios=[h], dias_seleccionados=["Lunes"],
            slots_seleccionados=["08:00-08:15"],
            sedes_admisibles_por_materia={"ME": None},
            sede_id_inspeccionada=sede, materia_lab_map={}, aula_sede_id={},
            sede_blanda_preferida_por_materia={"ME": None},
        )
        assert res["n_demandantes"] == 0


# ------------------------------------------------ el inspector de franja

def test_el_inspector_usa_las_mismas_sedes_que_el_mapa(session, ctx):
    from src.ui.asignacion_resultado_ui import sedes_del_inspector

    blando = {ctx["gd"].id: "DURO", ctx["gb"].id: "BLANDO"}
    admis, pref = sedes_del_inspector(session, ["MD", "MB"], blando)
    assert admis == {"MD": {"S1"}, "MB": None}
    assert pref == {"MB": "S2"}
    duro = {ctx["gd"].id: "DURO", ctx["gb"].id: "DURO"}
    admis, pref = sedes_del_inspector(session, ["MD", "MB"], duro)
    assert admis == {"MD": {"S1"}, "MB": {"S1"}}
    assert pref == {}


def test_el_inspector_cuenta_el_grupo_blando_en_su_sede_preferida():
    """Con TUIA (BLANDO, prefiere Pellegrini) el inspector de Siberia no lo
    cuenta: coincide con la vista Preferida del mapa (si no, decía "faltan
    18 aulas" donde el mapa dice 29/25)."""
    import datetime as dt

    from src.services.asignacion_aulas_helpers import (
        HorarioSlot, horarios_que_intersectan_rango,
    )

    h = HorarioSlot(
        id="h1", dia="Lunes", hora_inicio=dt.time(8, 0),
        hora_fin=dt.time(10, 0), materia_codigo="MB", tipo_clase="teorica",
    )

    def _n(sede):
        return horarios_que_intersectan_rango(
            horarios=[h], dias_seleccionados=["Lunes"],
            slots_seleccionados=["08:00-08:15"],
            sedes_admisibles_por_materia={"MB": None},
            sede_id_inspeccionada=sede, materia_lab_map={}, aula_sede_id={},
            sede_blanda_preferida_por_materia={"MB": "S2"},
        )["n_demandantes"]

    assert _n("S2") == 1
    assert _n("S1") == 0


# ---------------------------------------- categoría "Peor caso" (la de fábrica)

def test_peor_caso_tambien_tiene_la_vista_dura(session, ctx):
    """Sin esto, Dura en "Peor caso" (la categoría que se ve primero) mostraba
    los números de Preferida: Pellegrini 29/25 en rojo con el texto
    "infactibilidad segura" aunque la corrida resolvía."""
    modos = {ctx["gd"].id: "DURO", ctx["gb"].id: "BLANDO"}
    mapa = _recompute_heatmap_por_sede_live(
        session, "plan-1", modos_por_grupo=modos,
    )
    assert _celda(mapa, "S1", "demanda_dura", "peor") == 1  # sólo MD
    assert _celda(mapa, "S2", "demanda_dura", "peor") == 0
    # La preferida de "peor" no cambia: MB prefiere S2.
    assert _celda(mapa, "S1", "demanda", "peor") == 1
    assert _celda(mapa, "S2", "demanda", "peor") == 1


def test_peor_caso_dura_trae_su_oferta_y_su_categoria(session, ctx):
    modos = {ctx["gd"].id: "DURO", ctx["gb"].id: "BLANDO"}
    mapa = _recompute_heatmap_por_sede_live(
        session, "plan-1", modos_por_grupo=modos,
    )
    assert _celda(mapa, "S1", "oferta_dura", "peor") == 2  # 2 aulas teóricas
    assert _celda(mapa, "S1", "cat_ganadora_dura", "peor") == "teorica"
    assert _celda(mapa, "S1", "ratio_dura", "peor") == 0.5


# ------------------------------------------------------------ vista Máxima

def test_la_vista_maxima_se_quita_del_selector():
    assert "maxima" not in VISTAS_MAPA_SATURACION
    assert VISTAS_MAPA_SATURACION == ("dura", "preferida", "total")
