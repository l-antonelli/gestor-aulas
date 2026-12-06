"""Hallazgos H3 y H4 (auditoría de comisiones, D-038/D-039).

H4: la "cantidad de comisiones" se derivaba del **mayor código** y no de cuántas
comisiones hay. Si la cátedra numera 101 y 102, el editor decía 102 comisiones
(con 102 opciones en el desplegable) y la vista previa del plan "102 exacta".
Con un hueco (1 y 3), un horario sin comisión caía en una "2" inventada.

H3: el campo "Comisiones" del editor tiene `key`: tras la primera vez Streamlit
ignora `value=` y el campo queda con el número viejo aunque las comisiones
cambien por otro camino (importar, otra pantalla). Se reinicia sólo cuando lo
derivado cambia; mientras no cambie, se respeta lo que el usuario puso.
"""
from datetime import date, time

import pytest
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from src.database.models import (
    CicloDB, ComisionDB, MateriaDB, ScheduleDB, ScheduleEntryDB,
)
from src.services.comision_service import (
    create_comision_for_schedule,
    numeros_para_n_comisiones,
)
from src.services.plan_generation_service import (
    _assign_entries_to_comisiones,
    _derive_comisiones,
    generate_plan_from_preview,
    preview_plan_from_schedule,
)

SCHED = "sched-1"
MAT = "MAT101"


# --------------------------------------------------------------------------
# numeros_para_n_comisiones
# --------------------------------------------------------------------------

class TestNumerosParaNComisiones:
    def test_sin_existentes_son_1_a_n(self):
        assert numeros_para_n_comisiones([], 3) == [1, 2, 3]

    def test_con_codigos_de_la_catedra_no_inventa_los_intermedios(self):
        assert numeros_para_n_comisiones([101, 102], 2) == [101, 102]

    def test_completa_con_los_libres_mas_chicos(self):
        assert numeros_para_n_comisiones([101], 2) == [1, 101]
        assert numeros_para_n_comisiones([1, 3], 3) == [1, 2, 3]

    def test_nunca_oculta_una_comision_que_existe(self):
        assert numeros_para_n_comisiones([1, 2, 3], 2) == [1, 2, 3]

    def test_n_cero_o_negativo_da_al_menos_uno(self):
        assert numeros_para_n_comisiones([], 0) == [1]


# --------------------------------------------------------------------------
# Plan: derivar y repartir
# --------------------------------------------------------------------------

def _entry(eid, dia="Lunes", hi=time(8, 0), hf=time(10, 0)):
    return ScheduleEntryDB(
        id=eid, schedule_id=SCHED, codigo_materia=MAT, dia=dia,
        hora_inicio=hi, hora_fin=hf,
    )


class TestDerivarComisionesDelPlan:
    def test_codigos_101_y_102_son_2_comisiones(self):
        es = [_entry("a"), _entry("b", "Martes")]
        n, _, flag, _ = _derive_comisiones(
            es, 4, False, 1, entry_numero_map={"a": 101, "b": 102},
        )
        assert n == 2 and flag == "exact"

    def test_hueco_1_y_3_son_2_comisiones(self):
        es = [_entry("a"), _entry("b", "Martes")]
        n, *_ = _derive_comisiones(
            es, 4, False, 1, entry_numero_map={"a": 1, "b": 3},
        )
        assert n == 2

    def test_numeracion_corrida_sigue_igual(self):
        es = [_entry("a"), _entry("b", "Martes"), _entry("c", "Jueves")]
        n, *_ = _derive_comisiones(
            es, 4, False, 1, entry_numero_map={"a": 1, "b": 2, "c": 3},
        )
        assert n == 3

    def test_parcialmente_asignada_usa_la_cantidad_de_numeros_distintos(self):
        es = [_entry("a"), _entry("b", "Martes"), _entry("c", "Jueves")]
        n, *_ = _derive_comisiones(
            es, 4, False, 1, entry_numero_map={"a": 101, "b": 102},
        )
        assert n == 2


class TestRepartoRespetaLosCodigos:
    def test_los_codigos_asignados_se_conservan(self):
        es = [_entry("a"), _entry("b", "Martes")]
        out = _assign_entries_to_comisiones(
            es, 2, entry_numero_map={"a": 101, "b": 102},
        )
        assert {p.entry_id: p.comision_asignada for p in out} == {"a": 101, "b": 102}

    def test_el_horario_sin_comision_cae_en_una_que_existe(self):
        es = [_entry("a"), _entry("b", "Martes"), _entry("c", "Jueves")]
        out = _assign_entries_to_comisiones(
            es, 2, entry_numero_map={"a": 1, "b": 3},
        )
        asignadas = {p.entry_id: p.comision_asignada for p in out}
        assert asignadas["a"] == 1 and asignadas["b"] == 3
        assert asignadas["c"] in (1, 3)       # no inventa la "2"

    def test_sin_asignar_con_n_2_usa_1_y_2(self):
        es = [_entry("a"), _entry("b", "Martes")]
        out = _assign_entries_to_comisiones(es, 2)
        assert sorted(p.comision_asignada for p in out) == [1, 2]


@pytest.fixture(name="session")
def session_fixture():
    eng = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(eng)
    with Session(eng) as s:
        s.add(CicloDB(
            id="2026-1C", anio=2026, numero=1,
            fecha_inicio=date(2026, 3, 1), fecha_fin=date(2026, 7, 1),
        ))
        s.add(MateriaDB(codigo=MAT, nombre="Cálculo I", horas_semanales=4, cupo=40))
        s.add(ScheduleDB(
            id=SCHED, ciclo_id="2026-1C", nombre="Cron",
            fecha_upload=date(2026, 1, 1),
        ))
        s.commit()
        yield s


def _cronograma(session, numeros: list[int], extra_sin_comision: int = 0):
    dias = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes"]
    for i, num in enumerate(numeros):
        c = create_comision_for_schedule(
            session, SCHED, MAT, numero=num, nombre=f"C{num}",
        )
        session.add(ScheduleEntryDB(
            id=f"e{num}", schedule_id=SCHED, codigo_materia=MAT, dia=dias[i],
            hora_inicio=time(8, 0), hora_fin=time(10, 0), comision_id=c.id,
        ))
    for j in range(extra_sin_comision):
        session.add(ScheduleEntryDB(
            id=f"huerfano{j}", schedule_id=SCHED, codigo_materia=MAT,
            dia="Viernes", hora_inicio=time(14, 0), hora_fin=time(16, 0),
        ))
    session.commit()


class TestPlanDepunta_a_punta:
    def test_codigos_101_y_102_el_plan_los_conserva_y_la_vista_previa_dice_2(self, session):
        _cronograma(session, [101, 102])
        prev = preview_plan_from_schedule(session, SCHED)
        (m,) = [m for m in prev.materias if m.materia_codigo == MAT]
        assert m.n_comisiones == 2
        res = generate_plan_from_preview(
            session, SCHED, "plan", "2026-1C", prev.materias,
        )
        nums = sorted(c.numero for c in session.exec(
            select(ComisionDB).where(ComisionDB.plan_cursada_id == res.plan.id)
        ).all())
        assert nums == [101, 102]

    def test_hueco_con_horario_huerfano_no_inventa_la_2(self, session):
        _cronograma(session, [1, 3], extra_sin_comision=1)
        prev = preview_plan_from_schedule(session, SCHED)
        res = generate_plan_from_preview(
            session, SCHED, "plan", "2026-1C", prev.materias,
        )
        nums = sorted(c.numero for c in session.exec(
            select(ComisionDB).where(ComisionDB.plan_cursada_id == res.plan.id)
        ).all())
        assert nums == [1, 3]


# --------------------------------------------------------------------------
# Editor del cronograma: derivar la cantidad y el desplegable (H4) y el campo (H3)
# --------------------------------------------------------------------------

class TestEditorDelCronograma:
    def test_derive_n_comisiones_cuenta_las_comisiones_no_el_mayor_codigo(self, session, monkeypatch):
        from src.ui import schedule_materia_editor as sme
        _cronograma(session, [101, 102])
        monkeypatch.setattr(sme, "get_session", lambda: iter([session]))
        entries = list(session.exec(select(ScheduleEntryDB)).all())
        assert sme._derive_n_comisiones(
            entries, schedule_id=SCHED, materia_codigo=MAT,
        ) == 2

    def test_derive_n_comisiones_con_hueco(self, session, monkeypatch):
        from src.ui import schedule_materia_editor as sme
        _cronograma(session, [1, 3])
        monkeypatch.setattr(sme, "get_session", lambda: iter([session]))
        entries = list(session.exec(select(ScheduleEntryDB)).all())
        assert sme._derive_n_comisiones(
            entries, schedule_id=SCHED, materia_codigo=MAT,
        ) == 2


class TestCampoComisionesSeReinicia:
    def test_primera_vez_muestra_lo_derivado(self):
        from src.ui.schedule_materia_editor import _ncom_a_mostrar
        st: dict = {}
        assert _ncom_a_mostrar(st, "k_ncom", 2) == 2
        assert st["k_ncom"] == 2

    def test_si_lo_derivado_cambia_el_campo_lo_sigue(self):
        from src.ui.schedule_materia_editor import _ncom_a_mostrar
        st: dict = {}
        _ncom_a_mostrar(st, "k_ncom", 2)
        assert _ncom_a_mostrar(st, "k_ncom", 3) == 3     # apareció una comisión por otro camino
        assert st["k_ncom"] == 3

    def test_si_lo_derivado_no_cambia_se_respeta_lo_que_puso_el_usuario(self):
        from src.ui.schedule_materia_editor import _ncom_a_mostrar
        st: dict = {}
        _ncom_a_mostrar(st, "k_ncom", 2)
        st["k_ncom"] = 5                                  # el usuario lo subió a mano
        assert _ncom_a_mostrar(st, "k_ncom", 2) == 5

    def test_el_estado_de_otro_campo_no_se_toca(self):
        from src.ui.schedule_materia_editor import _ncom_a_mostrar
        st: dict = {"otro": 9}
        _ncom_a_mostrar(st, "k_ncom", 2)
        assert st["otro"] == 9


class TestReasignarRepartePorLosNumerosQueExisten:
    def test_reparte_entre_101_y_102_sin_inventar_otras(self):
        from src.ui.schedule_materia_editor import _reassign_round_robin
        es = [_entry("a"), _entry("b", "Martes"), _entry("c", "Jueves")]
        out = _reassign_round_robin(es, 2, numeros=[101, 102])
        assert set(out.values()) == {101, 102}

    def test_sin_numeros_sigue_repartiendo_en_1_a_n(self):
        from src.ui.schedule_materia_editor import _reassign_round_robin
        es = [_entry("a"), _entry("b", "Martes")]
        out = _reassign_round_robin(es, 2)
        assert set(out.values()) == {1, 2}


# --------------------------------------------------------------------------
# C5 (revisión final de #10): el campo "Comisiones" no promete lo que no hace
# --------------------------------------------------------------------------

class TestCampoComisionesNoBajaDeLasExistentes:
    def test_el_minimo_es_la_cantidad_que_existe(self, session, monkeypatch):
        from src.ui import schedule_materia_editor as sme
        _cronograma(session, [1, 2, 3])
        monkeypatch.setattr(sme, "get_session", lambda: iter([session]))
        assert sme._minimo_comisiones(SCHED, MAT) == 3

    def test_sin_comisiones_el_minimo_es_uno(self, session, monkeypatch):
        from src.ui import schedule_materia_editor as sme
        monkeypatch.setattr(sme, "get_session", lambda: iter([session]))
        assert sme._minimo_comisiones(SCHED, MAT) == 1

    def test_lo_que_muestra_el_campo_nunca_es_menor_al_minimo(self):
        from src.ui.schedule_materia_editor import _ncom_a_mostrar
        st: dict = {}
        assert _ncom_a_mostrar(st, "k", 2, minimo=3) == 3
        assert st["k"] == 3

    def test_si_el_usuario_habia_puesto_menos_se_sube_al_minimo(self):
        from src.ui.schedule_materia_editor import _ncom_a_mostrar
        st: dict = {}
        _ncom_a_mostrar(st, "k", 3, minimo=3)
        st["k"] = 2                               # estado viejo, por debajo del mínimo
        assert _ncom_a_mostrar(st, "k", 3, minimo=3) == 3

    def test_por_encima_del_minimo_se_respeta_lo_que_puso_el_usuario(self):
        from src.ui.schedule_materia_editor import _ncom_a_mostrar
        st: dict = {}
        _ncom_a_mostrar(st, "k", 2, minimo=2)
        st["k"] = 5
        assert _ncom_a_mostrar(st, "k", 2, minimo=2) == 5

    def test_la_ayuda_explica_como_cerrar_una_comision_del_cronograma(self):
        """N1 (D-052): cerrar una comisión del cronograma es pasar sus clases a
        otras en la tabla y NO usar Reasignar (volvería a llenar la vacía); el
        "Eliminar comisión" del plan borra la del plan, no la del cronograma."""
        from src.ui.schedule_materia_editor import AYUDA_CANTIDAD_COMISIONES as t
        assert "pasá todas sus clases" in t
        assert "columna Comisión" in t
        assert "no uses 'Reasignar comisiones'" in t
        assert "el plan sólo crea" in t and "con clases" in t

    def test_la_ayuda_no_manda_a_eliminar_la_comision_del_plan(self):
        from src.ui.schedule_materia_editor import AYUDA_CANTIDAD_COMISIONES as t
        # puede nombrarlo para aclarar que NO es lo que cierra la del cronograma
        assert "borra la del plan" in t
        assert "usá 'Eliminar comisión'" not in t


# --------------------------------------------------------------------------
# P1: un campo con key no recibe value= (avisa "default value but also set
# via the Session State API")
# --------------------------------------------------------------------------

class TestCamposConKeyNoLlevanValue:
    @staticmethod
    def _number_inputs_con_key_y_value(ruta, etiqueta):
        import ast
        from pathlib import Path
        tree = ast.parse(Path(ruta).read_text(encoding="utf-8"))
        malos = []
        for n in ast.walk(tree):
            if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                    and n.func.attr == "number_input"):
                kws = {k.arg for k in n.keywords}
                primero = n.args[0].value if n.args and isinstance(
                    n.args[0], ast.Constant) else None
                if primero == etiqueta and "key" in kws and "value" in kws:
                    malos.append(n.lineno)
        return malos

    def test_campo_comisiones_del_editor_de_cronograma(self):
        assert self._number_inputs_con_key_y_value("src/ui/schedule_materia_editor.py", "n_com") == []

    def test_campo_peso_del_editor_de_plan(self):
        assert self._number_inputs_con_key_y_value("src/ui/plan_materia_editor.py", "Peso") == []
