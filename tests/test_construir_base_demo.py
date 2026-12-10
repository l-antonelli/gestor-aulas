"""Tests de ``scripts/construir_base_demo.py``: arma la base limpia del release
a partir de una copia de la base de trabajo (D-062, D-063, D-064, D-069).

El origen de los tests es una base chica en un archivo temporal, armada con las
mismas "manchas" que tiene la base real: Civil con recursado, un override de
materia, un dictado con Virtual explícito, un clon de ciclo, un cronograma de
prueba, comisiones huérfanas, un horario virtual a mano, cupo 1, FB14 con
carrera asignada y un historial de corridas.
"""

from __future__ import annotations

import hashlib
import sqlite3
from datetime import date, datetime, time
from pathlib import Path

import pytest
from sqlmodel import Session, SQLModel, create_engine

from scripts import construir_base_demo as cbd
from src.database.models import (
    AulaDB,
    CarreraDB,
    CicloDB,
    ComisionDB,
    DictadoCicloDB,
    DictadoDB,
    GrupoMateriaCarreraDB,
    GrupoMateriaDB,
    HorarioDB,
    IgnoredConflictDB,
    InscripcionHistoricaDB,
    LPRunDB,
    MateriaDB,
    MateriaForecastConfigDB,
    PlanCarreraVersionDB,
    PlanEstudioDB,
    PlanificacionCursadaDB,
    ScheduleDB,
    ScheduleEntryDB,
    SedeDB,
)

REPO = Path(__file__).resolve().parent.parent
BORRADO = "cronograma-borrado"


def _md5(path: Path) -> str:
    return hashlib.md5(path.read_bytes()).hexdigest()


def _filas(path: Path, sql: str) -> list[tuple]:
    con = sqlite3.connect(path)
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


def _uno(path: Path, sql: str):
    return _filas(path, sql)[0][0]


def _armar_origen(path: Path) -> None:
    eng = create_engine(f"sqlite:///{path}")
    SQLModel.metadata.create_all(eng)
    with Session(eng) as s:
        s.add(SedeDB(id="S1", nombre="Sede Test"))
        s.add_all([
            AulaDB(id="a1", sede_id="S1", codigo_aula="a1", nombre="Aula 1",
                   capacidad=60, tipo="teorica"),
            AulaDB(id="a2", sede_id="S1", codigo_aula="a2", nombre="Aula 2",
                   capacidad=40, tipo="teorica"),
        ])
        s.add_all([
            CarreraDB(codigo="C", nombre="Civil", dicta_recursado=True),
            CarreraDB(codigo="AG", nombre="Agrimensura", dicta_recursado=False),
        ])
        s.add(GrupoMateriaDB(id="g-civil", nombre="Ingenieria Civil",
                             modo_asignacion="DURO"))
        s.add(GrupoMateriaDB(id="g-agri", nombre="Agrimensura",
                             modo_asignacion="BLANDO"))
        s.add(GrupoMateriaCarreraDB(grupo_id="g-civil", carrera_codigo="C"))
        s.add(GrupoMateriaCarreraDB(grupo_id="g-agri", carrera_codigo="AG"))
        # M1 obligatoria marcada virtual (hay que volverla presencial); M2
        # optativa presencial (hay que volverla virtual); M3 con cupo 1 y
        # override de recursado.
        s.add_all([
            MateriaDB(codigo="M1", nombre="Obligatoria", horas_semanales=2,
                      horas_teoria=2, horas_laboratorio=0, virtual=True),
            MateriaDB(codigo="M2", nombre="Optativa", horas_semanales=2,
                      horas_teoria=2, horas_laboratorio=0, optativa=True,
                      virtual=False),
            MateriaDB(codigo="M3", nombre="Con cupo", horas_semanales=2,
                      horas_teoria=2, horas_laboratorio=0, cupo=1,
                      dicta_recursado=True),
            # Obligatoria que tiene que seguir virtual (como G30, Trabajo Final).
            MateriaDB(codigo="M4", nombre="Trabajo final", horas_semanales=2,
                      horas_teoria=2, horas_laboratorio=0, virtual=True),
        ])
        for cid, anio, num, desc in (
            ("2026-1C", 2026, 1, "Primer Cuatri Actual"),
            ("2026-2C", 2026, 2, "Segundo Cuatri Actual"),
            ("2027-1C", 2027, 1, "Primer Cuatri 2027"),
            ("2026-1C-demo-saturacion", 2026, 1, "Clon"),
        ):
            s.add(CicloDB(id=cid, anio=anio, numero=num, descripcion=desc,
                          fecha_inicio=date(2026, 3, 9),
                          fecha_fin=date(2026, 7, 3)))
        for mat in ("M1", "M2", "M3"):
            s.add(InscripcionHistoricaDB(materia_codigo=mat, anio=2025,
                                         cuatrimestre="1C", inscriptos=30))
        # Dictados: M1 con Virtual explícito en el ciclo real y en el clon.
        for did, mat, ciclo, virtual in (
            ("d-m1", "M1", "2026-1C", True),
            ("d-m2", "M2", "2026-1C", None),
            ("d-m3", "M3", "2026-1C", None),
            ("d-m1-clon", "M1", "2026-1C-demo-saturacion", True),
        ):
            s.add(DictadoDB(id=did, materia_codigo=mat,
                            dictado_codigo=f"{mat}-{did}", virtual=virtual,
                            inicio_dictado=date(2026, 3, 9),
                            fin_dictado=date(2026, 7, 3)))
            s.add(DictadoCicloDB(dictado_id=did, ciclo_id=ciclo))
        s.commit()

        # Cronogramas: el consolidado (con plantillas y entradas) y el de prueba.
        s.add(ScheduleDB(id="sch-cons", ciclo_id="2026-1C",
                         nombre="Horarios 1C 2026 Consolidados",
                         fecha_upload=date(2026, 9, 1)))
        s.add(ScheduleDB(id="sch-test", ciclo_id="2026-2C",
                         nombre="2026 2C Test", fecha_upload=date(2026, 9, 2)))
        s.commit()
        s.add(ComisionDB(id="tpl-m1", materia_codigo="M1",
                         schedule_id="sch-cons", comision_key="M1-001",
                         nombre="Comisión 1", numero=1, cupo=1,
                         carrera_asignada="C"))
        s.add(ComisionDB(id="tpl-test", materia_codigo="M2",
                         schedule_id="sch-test", comision_key="M2-001",
                         nombre="Comisión 1", numero=1, cupo=10))
        s.add(ComisionDB(id="huerfana", materia_codigo="M3",
                         schedule_id=BORRADO, comision_key="M3-001",
                         nombre="Comisión 1", numero=1, cupo=10))
        s.commit()
        s.add(ScheduleEntryDB(id="e1", schedule_id="sch-cons",
                              codigo_materia="M1", dia="Lunes",
                              hora_inicio=time(8), hora_fin=time(10),
                              comision_id="tpl-m1", virtual=True))
        s.add(ScheduleEntryDB(id="e2", schedule_id="sch-test",
                              codigo_materia="M2", dia="Martes",
                              hora_inicio=time(8), hora_fin=time(10),
                              comision_id="tpl-test"))
        s.commit()

        # Plan v0 y su clon. El plan apunta a un cronograma que ya no existe.
        s.add(PlanificacionCursadaDB(id="plan-v0", nombre="Plan v0",
                                     ciclo_id="2026-1C", schedule_id=BORRADO))
        s.add(PlanificacionCursadaDB(id="plan-clon", nombre="Plan v0 (demo)",
                                     ciclo_id="2026-1C-demo-saturacion",
                                     schedule_id=BORRADO))
        s.commit()
        for pid, sufijo in (("plan-v0", ""), ("plan-clon", "-clon")):
            s.add(ComisionDB(id=f"c1{sufijo}", materia_codigo="M1",
                             plan_cursada_id=pid, comision_key="M1-001",
                             nombre="FB14", numero=1, cupo=1,
                             carrera_asignada="C"))
            s.add(ComisionDB(id=f"c2{sufijo}", materia_codigo="M2",
                             plan_cursada_id=pid, comision_key="M2-001",
                             nombre="Comisión 1", numero=1, cupo=0))
            s.commit()
            s.add(HorarioDB(id=f"h1{sufijo}", comision_id=f"c1{sufijo}",
                            codigo_materia="M1", dia="Lunes",
                            hora_inicio=time(8), hora_fin=time(10),
                            tipo_clase="teorica", virtual=True,
                            aula_id="a1"))
            s.add(HorarioDB(id=f"h2{sufijo}", comision_id=f"c2{sufijo}",
                            codigo_materia="M2", dia="Martes",
                            hora_inicio=time(8), hora_fin=time(10),
                            tipo_clase="teorica", aula_id="a2"))
            s.commit()
        s.add(IgnoredConflictDB(plan_cursada_id="plan-v0", materia_a="M1",
                                materia_b="M2", razon="aceptado a mano"))
        s.add(MateriaForecastConfigDB(plan_cursada_id="plan-v0",
                                      materia_codigo="M1",
                                      cuatrimestre="1C",
                                      valor_override=100))
        s.add(LPRunDB(plan_cursada_id="plan-v0", fecha_desde=date(2026, 3, 9)))
        s.commit()
    eng.dispose()


@pytest.fixture(name="origen")
def origen_fixture(tmp_path) -> Path:
    path = tmp_path / "origen.db"
    _armar_origen(path)
    return path


@pytest.fixture(name="nombres")
def nombres_fixture() -> cbd.Nombres:
    return cbd.Nombres(
        ciclo_clon="2026-1C-demo-saturacion",
        plan="Plan v0",
        cronograma="Horarios 1C 2026 Consolidados",
        cronograma_prueba="2026 2C Test",
        obligatorias_virtuales=("M4",),
    )


@pytest.fixture(name="sin_corrida")
def sin_corrida_fixture(origen, nombres, tmp_path) -> Path:
    destino = tmp_path / "salida" / "sin_corrida.db"
    cbd.construir_base(origen, destino, nombres=nombres)
    return destino


# --------------------------------------------------------------------------
# Guardas: nunca escribe donde no debe
# --------------------------------------------------------------------------

class TestGuardas:

    def test_se_niega_a_escribir_en_data_database_db(self, origen, nombres):
        with pytest.raises(ValueError, match="data/database.db"):
            cbd.construir_base(origen, REPO / "data" / "database.db",
                               nombres=nombres)

    def test_se_niega_si_el_destino_existe(self, origen, nombres, tmp_path):
        destino = tmp_path / "ya_existe.db"
        destino.write_bytes(b"x")
        with pytest.raises(FileExistsError):
            cbd.construir_base(origen, destino, nombres=nombres)
        assert destino.read_bytes() == b"x"

    def test_se_niega_si_destino_es_el_origen(self, origen, nombres):
        with pytest.raises(ValueError):
            cbd.construir_base(origen, origen, nombres=nombres)

    def test_no_modifica_el_origen(self, origen, nombres, tmp_path):
        antes = _md5(origen)
        cbd.construir_base(origen, tmp_path / "out.db", nombres=nombres)
        assert _md5(origen) == antes


# --------------------------------------------------------------------------
# Reglas a default y virtualidad
# --------------------------------------------------------------------------

class TestReglas:

    def test_ninguna_carrera_dicta_recursado(self, sin_corrida):
        assert _filas(sin_corrida,
                      "select count(*) from carreras where dicta_recursado=1"
                      )[0][0] == 0

    def test_las_materias_heredan_el_recursado(self, sin_corrida):
        assert _uno(sin_corrida,
                    "select count(*) from materias "
                    "where dicta_recursado is not null") == 0

    def test_borra_el_cupo_1_de_las_materias(self, sin_corrida):
        assert _uno(sin_corrida,
                    "select cupo from materias where codigo='M3'") is None

    def test_obligatorias_presenciales_y_optativas_virtuales(self, sin_corrida):
        assert _uno(sin_corrida,
                    "select virtual from materias where codigo='M1'") == 0
        assert _uno(sin_corrida,
                    "select virtual from materias where codigo='M2'") == 1

    def test_la_excepcion_declarada_sigue_virtual_aunque_sea_obligatoria(
        self, sin_corrida,
    ):
        # D-077: Trabajo Final (G30) es la excepción a "obligatorias presenciales".
        assert _uno(sin_corrida,
                    "select virtual from materias where codigo='M4'") == 1
        assert _uno(sin_corrida,
                    "select virtual from materias where codigo='M1'") == 0

    def test_por_defecto_la_excepcion_es_g30(self):
        assert cbd.Nombres().obligatorias_virtuales == ("G30",)

    def test_falla_si_la_materia_excepcion_no_existe(self, origen, tmp_path):
        nombres = cbd.Nombres(obligatorias_virtuales=("NOEXISTE",))
        with pytest.raises(ValueError, match="NOEXISTE"):
            cbd.construir_base(origen, tmp_path / "out.db", nombres=nombres)
        assert not (tmp_path / "out.db").exists()

    def test_optativa_del_plan_de_estudio_tambien_es_virtual(
        self, origen, nombres, tmp_path,
    ):
        eng = create_engine(f"sqlite:///{origen}")
        with Session(eng) as s:
            s.add(PlanCarreraVersionDB(id="pv1", carrera_codigo="AG",
                                       nombre="v1", fecha_creacion=datetime(2026, 1, 1)))
            s.commit()
            s.add(PlanEstudioDB(plan_version_id="pv1", materia_codigo="M3",
                                carrera_codigo="AG", optativa=True))
            s.commit()
        eng.dispose()
        destino = tmp_path / "out.db"
        cbd.construir_base(origen, destino, nombres=nombres)
        assert _uno(destino,
                    "select virtual from materias where codigo='M3'") == 1

    def test_los_ciclos_2026_tienen_descripcion_de_demo(self, sin_corrida):
        # D-093: ya no dicen "Cuatri Actual" (se desactualiza solo).
        desc = dict(_filas(sin_corrida, "select id, descripcion from ciclos"))
        assert desc["2026-1C"] == "Primer cuatrimestre 2026"
        assert desc["2026-2C"] == "Segundo cuatrimestre 2026"

    def test_no_toca_la_descripcion_de_los_otros_ciclos(self, sin_corrida):
        desc = dict(_filas(sin_corrida, "select id, descripcion from ciclos"))
        assert desc["2027-1C"] == "Primer Cuatri 2027"

    def test_los_dictados_heredan_la_virtualidad(self, sin_corrida):
        assert _uno(sin_corrida,
                    "select count(*) from dictados "
                    "where virtual is not null") == 0


# --------------------------------------------------------------------------
# Qué se borra y qué se conserva
# --------------------------------------------------------------------------

class TestLimpieza:

    def test_borra_el_clon_de_saturacion_con_su_plan(self, sin_corrida):
        assert _uno(sin_corrida,
                    "select count(*) from ciclos "
                    "where id='2026-1C-demo-saturacion'") == 0
        assert _uno(sin_corrida,
                    "select count(*) from planificaciones_cursada") == 1
        assert _uno(sin_corrida,
                    "select count(*) from dictados where id='d-m1-clon'") == 0

    def test_borra_el_cronograma_de_prueba_y_las_comisiones_huerfanas(
        self, sin_corrida,
    ):
        assert _filas(sin_corrida, "select nombre from schedules") == [
            ("Horarios 1C 2026 Consolidados",)]
        ids = {r[0] for r in _filas(sin_corrida, "select id from comisiones")}
        assert "huerfana" not in ids and "tpl-test" not in ids
        assert "tpl-m1" in ids  # la plantilla del consolidado se conserva

    def test_conserva_comisiones_y_horarios_del_plan(self, sin_corrida):
        assert _uno(sin_corrida,
                    "select count(*) from comisiones "
                    "where plan_cursada_id='plan-v0'") == 2
        assert _uno(sin_corrida,
                    "select count(*) from horarios h join comisiones c "
                    "on c.id=h.comision_id "
                    "where c.plan_cursada_id='plan-v0'") == 2

    def test_conserva_los_conflictos_aceptados_del_plan(self, sin_corrida):
        # Sin ellos el chequeo de factibilidad bloquea el plan real.
        assert _uno(sin_corrida,
                    "select count(*) from ignored_conflicts") == 1

    def test_reapunta_el_plan_al_cronograma_consolidado(self, sin_corrida):
        assert _uno(sin_corrida,
                    "select schedule_id from planificaciones_cursada") == "sch-cons"

    def test_sin_corrida_no_deja_historial_ni_aulas(self, sin_corrida):
        assert _uno(sin_corrida, "select count(*) from lp_runs") == 0
        assert _uno(sin_corrida, "select count(*) from clases") == 0
        assert _uno(sin_corrida, "select count(*) from change_log") == 0
        assert _uno(sin_corrida,
                    "select count(*) from materia_forecast_config") == 0
        assert _uno(sin_corrida,
                    "select count(*) from horarios where aula_id is not null") == 0
        assert _uno(sin_corrida,
                    "select count(*) from horarios "
                    "where aula_asignada_manualmente=1") == 0

    def test_deja_una_validacion_fresca_de_plan_y_de_cronograma(
        self, sin_corrida,
    ):
        assert _uno(sin_corrida, "select count(*) from plan_validations") == 1
        assert _uno(sin_corrida,
                    "select count(*) from schedule_validations") == 1


class TestNormalizacion:
    """D-064 D-M: los 5 horarios con Virtual explícito heredan, el cupo 1 de
    las comisiones pasa a 0 y se borra la carrera asignada."""

    def test_horarios_con_virtual_explicito_pasan_a_heredar(self, sin_corrida):
        assert _uno(sin_corrida,
                    "select count(*) from horarios where virtual=1") == 0
        assert _uno(sin_corrida,
                    "select count(*) from schedule_entries "
                    "where virtual=1") == 0

    def test_cupo_1_de_las_comisiones_pasa_a_0(self, sin_corrida):
        assert _uno(sin_corrida,
                    "select count(*) from comisiones where cupo=1") == 0

    def test_borra_la_carrera_asignada(self, sin_corrida):
        assert _uno(sin_corrida,
                    "select count(*) from comisiones "
                    "where carrera_asignada is not null") == 0

    def test_no_toca_el_virtual_false_de_laboratorios(
        self, origen, nombres, tmp_path,
    ):
        con = sqlite3.connect(origen)
        con.execute("update horarios set virtual=0, tipo_clase='laboratorio' "
                    "where id='h2'")
        con.commit()
        con.close()
        destino = tmp_path / "out.db"
        cbd.construir_base(origen, destino, nombres=nombres)
        assert _uno(destino, "select virtual from horarios where id='h2'") == 0


# --------------------------------------------------------------------------
# Modos de fábrica e integridad
# --------------------------------------------------------------------------

class TestModosEIntegridad:

    def test_los_grupos_quedan_con_el_modo_de_fabrica(self, sin_corrida):
        modos = dict(_filas(
            sin_corrida, "select nombre, modo_asignacion from grupo_materia"))
        # Civil de fábrica es BLANDO y Agrimensura DURO, aunque el origen los
        # tuviera al revés (los valores de fábrica los pone la migración).
        assert modos["Ingenieria Civil"] == "BLANDO"
        assert modos["Agrimensura"] == "DURO"

    def test_foreign_key_check_e_integridad(self, sin_corrida):
        assert _filas(sin_corrida, "pragma foreign_key_check") == []
        assert _uno(sin_corrida, "pragma integrity_check") == "ok"

    def test_queda_en_la_version_de_esquema_de_la_app(self, sin_corrida):
        from src.database import respaldo
        con = sqlite3.connect(sin_corrida)
        try:
            version = con.execute("pragma user_version").fetchone()[0]
        finally:
            con.close()
        assert version > 0
        assert version == respaldo.codigo_de_version(respaldo.version_de_la_app())

    def test_verificar_devuelve_un_resumen_y_falla_si_hay_algo_roto(
        self, sin_corrida, nombres, tmp_path,
    ):
        resumen = cbd.verificar(sin_corrida, con_corrida=False, nombres=nombres)
        assert resumen["planes"] == 1 and resumen["lp_runs"] == 0
        roto = tmp_path / "roto.db"
        roto.write_bytes(sin_corrida.read_bytes())
        con = sqlite3.connect(roto)
        con.execute("update dictados set virtual=1")
        con.commit()
        con.close()
        with pytest.raises(AssertionError, match="dictados"):
            cbd.verificar(roto, con_corrida=False, nombres=nombres)


# --------------------------------------------------------------------------
# Variante con corrida
# --------------------------------------------------------------------------

class TestConCorrida:

    def test_deriva_una_base_con_una_corrida_y_aulas_asignadas(
        self, sin_corrida, nombres, tmp_path,
    ):
        con_corrida = tmp_path / "salida" / "con_corrida.db"
        cbd.derivar_con_corrida(sin_corrida, con_corrida, nombres=nombres)
        assert _uno(con_corrida, "select count(*) from lp_runs") == 1
        # M1 es presencial (heredó) y tiene aula; M2 es optativa: virtual, sin aula.
        assert _uno(con_corrida,
                    "select count(*) from horarios "
                    "where aula_id is not null") == 1
        assert _uno(con_corrida,
                    "select count(*) from plan_validations") == 1
        assert _filas(con_corrida, "pragma foreign_key_check") == []

    def test_no_modifica_la_base_sin_corrida(
        self, sin_corrida, nombres, tmp_path,
    ):
        antes = _md5(sin_corrida)
        cbd.derivar_con_corrida(sin_corrida, tmp_path / "otra.db",
                                nombres=nombres)
        assert _md5(sin_corrida) == antes

    def test_se_niega_a_escribir_en_data_database_db(self, sin_corrida):
        with pytest.raises(ValueError, match="data/database.db"):
            cbd.derivar_con_corrida(sin_corrida, REPO / "data" / "database.db")


class TestBasesVersionadas:
    """Las dos bases que viajan en el repo (D-070) cumplen las invariantes.

    No exigen estar en la versión actual de la app: al subir de versión la app
    las migra al abrirlas (con respaldo previo); lo que importa es que sigan
    limpias y que nunca estén en una versión más nueva que la app."""

    def test_los_ciclos_2026_de_las_bases_versionadas(self):
        for ruta in (REPO / "data" / "database.db",
                     REPO / "data" / "ejemplos" / "database_con_corrida.db"):
            desc = dict(_filas(ruta, "select id, descripcion from ciclos"))
            assert desc["2026-1C"] == "Primer cuatrimestre 2026", ruta.name
            assert desc["2026-2C"] == "Segundo cuatrimestre 2026", ruta.name

    def test_trabajo_final_g30_es_virtual_y_las_demas_obligatorias_no(self):
        for ruta in (REPO / "data" / "database.db",
                     REPO / "data" / "ejemplos" / "database_con_corrida.db"):
            assert _uno(ruta, "select virtual from materias "
                              "where codigo='G30'") == 1, ruta.name
            assert _uno(
                ruta,
                "select count(*) from materias where virtual=1 and codigo<>'G30' "
                "and codigo not in (select codigo from materias where optativa=1 "
                "union select materia_codigo from plan_estudio where optativa=1)",
            ) == 0, ruta.name

    def test_la_base_principal_es_la_sin_corrida(self):
        resumen = cbd.verificar(
            REPO / "data" / "database.db", con_corrida=False,
            exigir_version_actual=False,
        )
        assert resumen["lp_runs"] == 0
        assert resumen["horarios_con_aula"] == 0
        assert resumen["horarios_presenciales"] == 627

    def test_la_base_de_ejemplo_trae_una_corrida(self):
        resumen = cbd.verificar(
            REPO / "data" / "ejemplos" / "database_con_corrida.db",
            con_corrida=True, exigir_version_actual=False,
        )
        assert resumen["lp_runs"] == 1
        assert resumen["horarios_con_aula"] == resumen["horarios_presenciales"] == 627

    def test_ninguna_esta_en_una_version_mas_nueva_que_la_app(self):
        from src.database import respaldo
        actual = respaldo.codigo_de_version(respaldo.version_de_la_app())
        for ruta in (REPO / "data" / "database.db",
                     REPO / "data" / "ejemplos" / "database_con_corrida.db"):
            assert _uno(ruta, "pragma user_version") <= actual, ruta.name
