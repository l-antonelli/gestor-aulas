"""El modo DURO/BLANDO es un campo de cada grupo de materias (D-061, D-065).

Antes vivía sólo en la última corrida del asignador (`lp_runs`): una base sin
corridas arrancaba con todo en DURO y el asignador daba infactible. Ahora cada
grupo guarda su modo y trae de fábrica los valores del informe (Tabla 9):

- BLANDO: F, Ingeniería Civil, Eléctrica, Electrónica, Mecánica, Lic. en
  Física, Sin clasificar, TUIA.
- DURO: el resto (Agrimensura, CE, FB, FI, Industrial, LCC, Lic. en
  Matemática, Prof. en Física, Prof. en Matemática y todo grupo nuevo).

Las bases existentes se migran una sola vez (D-036: lo que el usuario cambie
después no se pisa).
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy.pool import NullPool
from sqlmodel import Session, create_engine, select

import src.database.connection as conexion
from src.database.models import GrupoMateriaDB, modo_de_fabrica
from src.services import grupo_materia_service as svc

MIGRACION = "modos_grupo_valores_informe"

BLANDOS = [
    "F", "Ingeniería Civil", "Ingeniería Eléctrica", "Ingeniería Electrónica",
    "Ingeniería Mecánica", "Lic. en Física", "TUIA",
]
DUROS = [
    "Agrimensura", "CE", "FB", "FI", "Ingeniería Industrial", "LCC",
    "Lic. en Matemática", "Prof. en Física", "Prof. en Matemática",
]


def _sin_tildes(texto: str) -> str:
    return (
        texto.replace("í", "i").replace("é", "e").replace("á", "a")
        .replace("ó", "o").replace("ú", "u")
    )


@pytest.fixture(name="motor")
def motor_fixture(tmp_path, monkeypatch):
    eng = create_engine(
        f"sqlite:///{tmp_path / 'grupos.db'}",
        poolclass=NullPool,
        connect_args={"check_same_thread": False},
    )
    monkeypatch.setattr(conexion, "engine", eng)
    conexion.reset_init_state()
    yield eng
    conexion.reset_init_state()


def _modos(eng) -> dict[str, str]:
    with Session(eng) as s:
        return {g.nombre: g.modo_asignacion for g in s.exec(select(GrupoMateriaDB)).all()}


def _reiniciar() -> None:
    conexion.reset_init_state()
    conexion.init_db()


class TestModoDeFabrica:
    @pytest.mark.parametrize("nombre", BLANDOS)
    def test_grupos_blandos_del_informe(self, nombre):
        assert modo_de_fabrica(nombre) == "BLANDO"

    @pytest.mark.parametrize("nombre", DUROS)
    def test_grupos_duros_del_informe(self, nombre):
        assert modo_de_fabrica(nombre) == "DURO"

    @pytest.mark.parametrize("nombre", BLANDOS)
    def test_los_nombres_sin_tilde_de_la_base_coinciden(self, nombre):
        assert modo_de_fabrica(_sin_tildes(nombre)) == "BLANDO"
        assert modo_de_fabrica(_sin_tildes(nombre).upper()) == "BLANDO"

    def test_sin_clasificar_es_blando_aunque_se_llame_distinto(self):
        assert modo_de_fabrica("Otro nombre", es_sin_clasificar=True) == "BLANDO"

    def test_un_grupo_nuevo_es_duro(self):
        assert modo_de_fabrica("Grupo inventado") == "DURO"


class TestBaseNueva:
    def test_la_carga_inicial_deja_el_modo_de_fabrica(self, motor):
        conexion.init_db()
        modos = _modos(motor)
        assert modos["Sin clasificar"] == "BLANDO"
        for nombre in ("FB", "FI", "CE"):
            assert modos[nombre] == "DURO"
        # F sólo existe si la base tiene la sede Siberia; si existe, es BLANDO.
        if "F" in modos:
            assert modos["F"] == "BLANDO"

    def test_la_migracion_queda_registrada(self, motor):
        conexion.init_db()
        with motor.connect() as conn:
            fila = conn.exec_driver_sql(
                "SELECT 1 FROM migraciones_de_datos WHERE nombre = ?", (MIGRACION,)
            ).fetchone()
        assert fila is not None


class TestBaseExistente:
    def _base_vieja(self, motor) -> None:
        """Una base de antes de este cambio: sin la columna y sin la migración,
        con grupos creados por el usuario (con y sin tilde)."""
        conexion.init_db()
        with Session(motor) as s:
            for nombre in BLANDOS + DUROS:
                if s.exec(select(GrupoMateriaDB).where(GrupoMateriaDB.nombre == nombre)).first() is None:
                    s.add(GrupoMateriaDB(id=str(uuid.uuid4()), nombre=_sin_tildes(nombre)))
            s.commit()
        with motor.begin() as conn:
            conn.exec_driver_sql("ALTER TABLE grupo_materia DROP COLUMN modo_asignacion")
            conn.exec_driver_sql(
                "DELETE FROM migraciones_de_datos WHERE nombre = ?", (MIGRACION,)
            )

    def test_agrega_la_columna_y_aplica_los_valores_de_fabrica(self, motor):
        self._base_vieja(motor)
        _reiniciar()
        modos = _modos(motor)
        blandos = {n for n, m in modos.items() if m == "BLANDO"}
        esperados = {_sin_tildes(n) for n in BLANDOS} | {"Sin clasificar"}
        # F sólo cuenta si la base tiene el grupo.
        assert blandos == esperados, (blandos ^ esperados)
        duros = {n for n, m in modos.items() if m == "DURO"}
        assert {_sin_tildes(n) for n in DUROS} <= duros

    def test_es_de_una_sola_vez_y_no_pisa_lo_que_el_usuario_cambia(self, motor):
        self._base_vieja(motor)
        _reiniciar()
        with Session(motor) as s:
            ce = s.exec(select(GrupoMateriaDB).where(GrupoMateriaDB.nombre == "CE")).one()
            civil = s.exec(
                select(GrupoMateriaDB).where(GrupoMateriaDB.nombre == "Ingenieria Civil")
            ).one()
            ce.modo_asignacion = "BLANDO"
            civil.modo_asignacion = "DURO"
            s.add(ce)
            s.add(civil)
            s.commit()

        _reiniciar()
        _reiniciar()

        modos = _modos(motor)
        assert modos["CE"] == "BLANDO"
        assert modos["Ingenieria Civil"] == "DURO"


class TestServicio:
    def test_create_grupo_usa_el_modo_de_fabrica_segun_el_nombre(self, motor):
        conexion.init_db()
        with Session(motor) as s:
            tuia = svc.create_grupo(s, "TUIA")
            nuevo = svc.create_grupo(s, "Grupo nuevo")
            assert tuia.modo_asignacion == "BLANDO"
            assert nuevo.modo_asignacion == "DURO"

    def test_create_grupo_acepta_un_modo_explicito(self, motor):
        conexion.init_db()
        with Session(motor) as s:
            g = svc.create_grupo(s, "Otro", modo_asignacion="BLANDO")
            assert g.modo_asignacion == "BLANDO"

    def test_modo_invalido_se_rechaza(self, motor):
        conexion.init_db()
        with Session(motor) as s:
            with pytest.raises(ValueError):
                svc.create_grupo(s, "Malo", modo_asignacion="MEDIO")

    def test_update_grupo_cambia_el_modo(self, motor):
        conexion.init_db()
        with Session(motor) as s:
            g = svc.create_grupo(s, "Editable")
            svc.update_grupo(s, g.id, modo_asignacion="BLANDO")
            assert svc.get_grupo(s, g.id).modo_asignacion == "BLANDO"
            with pytest.raises(ValueError):
                svc.update_grupo(s, g.id, modo_asignacion="X")

    def test_modos_de_los_grupos_devuelve_el_dict_para_el_lp(self, motor):
        conexion.init_db()
        with Session(motor) as s:
            a = svc.create_grupo(s, "A", modo_asignacion="BLANDO")
            b = svc.create_grupo(s, "B", modo_asignacion="DURO")
            modos = svc.modos_de_los_grupos(s)
            assert modos[a.id] == "BLANDO"
            assert modos[b.id] == "DURO"
            assert set(modos.values()) <= {"DURO", "BLANDO"}


class TestReconocimientoPorCarreraAsociada:
    """H3 (D-067): en bases con los nombres de la carga inicial ("Específicas de
    Ingenieria Civil"), el modo de fábrica se reconoce también por la carrera
    asociada al grupo (`grupo_materia_carrera`)."""

    @pytest.mark.parametrize("codigo", ["A", "C", "E", "M", "LF", "IA"])
    def test_un_grupo_de_una_carrera_blanda_es_blando(self, codigo):
        assert modo_de_fabrica("Específicas de lo que sea", carreras_asociadas=[codigo]) == "BLANDO"

    @pytest.mark.parametrize("codigo", ["G", "I", "LM", "PF", "PM", "R"])
    def test_un_grupo_de_una_carrera_dura_es_duro(self, codigo):
        assert modo_de_fabrica("Específicas de lo que sea", carreras_asociadas=[codigo]) == "DURO"

    def test_un_grupo_transversal_con_varias_carreras_no_se_decide_por_carrera(self):
        # FB lo comparten carreras blandas y duras: queda como dice su nombre.
        assert modo_de_fabrica("FB", carreras_asociadas=["C", "E", "G"]) == "DURO"
        assert modo_de_fabrica("F", carreras_asociadas=["A", "E", "M"]) == "BLANDO"

    def test_el_nombre_sigue_mandando_sin_carreras(self):
        assert modo_de_fabrica("TUIA") == "BLANDO"
        assert modo_de_fabrica("Específicas de Ingenieria Civil") == "DURO"

    def test_migracion_de_una_base_con_los_nombres_de_la_carga_inicial(self, motor):
        from src.database.models import CarreraDB, GrupoMateriaCarreraDB

        conexion.init_db()
        with Session(motor) as s:
            for codigo, nombre in (("C", "Ingenieria Civil"), ("G", "Agrimensura"), ("IA", "TUIA")):
                s.add(CarreraDB(codigo=codigo, nombre=nombre))
            s.flush()
            for gid, nombre, carrera in (
                ("g-civil", "Específicas de Ingenieria Civil", "C"),
                ("g-agri", "Específicas de Agrimensura", "G"),
                ("g-tuia", "Específicas de Tecnicatura Universitaria en Inteligencia Artificial", "IA"),
            ):
                s.add(GrupoMateriaDB(id=gid, nombre=nombre))
                s.flush()
                s.add(GrupoMateriaCarreraDB(grupo_id=gid, carrera_codigo=carrera))
            s.commit()
        with motor.begin() as conn:
            conn.exec_driver_sql("DELETE FROM migraciones_de_datos WHERE nombre = ?", (MIGRACION,))

        _reiniciar()

        modos = _modos(motor)
        assert modos["Específicas de Ingenieria Civil"] == "BLANDO"
        assert modos["Específicas de Tecnicatura Universitaria en Inteligencia Artificial"] == "BLANDO"
        assert modos["Específicas de Agrimensura"] == "DURO"

    def test_create_grupo_con_su_carrera_asociada_toma_el_modo_de_fabrica(self, motor):
        from src.database.models import CarreraDB

        conexion.init_db()
        with Session(motor) as s:
            s.add(CarreraDB(codigo="C", nombre="Ingenieria Civil"))
            s.commit()
            g = svc.create_grupo(s, "Específicas de Ingenieria Civil", carreras_asociadas=["C"])
            assert g.modo_asignacion == "BLANDO"
