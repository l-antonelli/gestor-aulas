"""Las migraciones no pisan lo que el usuario carga (D-033 b, D-034, D-036).

`init_db()` corre cada vez que se abre la app. Cuatro migraciones de datos
se ejecutaban además en CADA arranque y deshacían cambios del usuario:

- F1 `horas_teoria`: si el usuario dejaba la teoría vacía con horas
  semanales cargadas, volvía a llenarse y borraba las horas de laboratorio.
- F2 asociación de un grupo "Específicas de X" a su carrera: si el usuario
  la quitaba, reaparecía.
- F3 sede por defecto: si el usuario borraba todas las sedes, se recreaba.
- F6 `dictados.virtual`: un Presencial/Virtual elegido que coincidía con el
  de la materia volvía a "Heredar" (D-033 b: se conserva).

Ahora F1, F2 y F3 son migraciones de una vez (registradas en
`migraciones_de_datos`) y F6 sólo normaliza al convertir el esquema viejo.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from sqlalchemy.pool import NullPool, StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

import src.database.connection as conexion
from src.database.models import (
    CarreraDB,
    DictadoDB,
    GrupoMateriaCarreraDB,
    GrupoMateriaDB,
    MateriaDB,
    SedeDB,
)

RAIZ = Path(__file__).resolve().parent.parent


def _motor_archivo(ruta):
    return create_engine(
        f"sqlite:///{ruta}",
        poolclass=NullPool,
        connect_args={"check_same_thread": False},
    )


def _motor_memoria():
    eng = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(eng)
    return eng


def _foto(eng) -> dict[str, list[str]]:
    """Contenido de todas las tablas, para comparar antes y después."""
    out: dict[str, list[str]] = {}
    with eng.connect() as conn:
        tablas = conn.exec_driver_sql(
            "SELECT name FROM sqlite_master "
            "WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
        for (t,) in tablas:
            filas = conn.exec_driver_sql(f'SELECT * FROM "{t}"').fetchall()
            out[t] = sorted(repr(f) for f in filas)
    return out


def _reiniciar_la_app(veces: int = 2) -> None:
    """Simula cerrar la app y abrirla de nuevo (proceso nuevo)."""
    for _ in range(veces):
        conexion.reset_init_state()
        conexion.init_db()


@pytest.fixture(name="motor")
def motor_fixture(tmp_path, monkeypatch):
    eng = _motor_archivo(tmp_path / "usuario.db")
    monkeypatch.setattr(conexion, "engine", eng)
    conexion.reset_init_state()
    yield eng
    conexion.reset_init_state()


def _cargar_datos_del_usuario(eng) -> None:
    """Carga lo que haría el usuario desde la interfaz, en una base ya
    arrancada. Cada pieza es la que una migración de datos pisaba."""
    with Session(eng) as s:
        sin_clasificar = s.exec(
            select(GrupoMateriaDB).where(GrupoMateriaDB.es_sin_clasificar == True)  # noqa: E712
        ).one()
        # F1: teoría vacía, horas semanales y laboratorio cargados.
        s.add(MateriaDB(
            codigo="U1", nombre="Teoría vacía", horas_semanales=9,
            horas_teoria=None, horas_laboratorio=6, grupo_id=sin_clasificar.id,
        ))
        # F6: Presencial/Virtual elegidos, iguales al de la materia.
        s.add(MateriaDB(codigo="U2", nombre="Virtual", virtual=True, grupo_id=sin_clasificar.id))
        s.add(MateriaDB(codigo="U3", nombre="Presencial", virtual=False, grupo_id=sin_clasificar.id))
        s.commit()
        s.add(DictadoDB(id="d-u2", materia_codigo="U2", dictado_codigo="U2-2027-1C", virtual=True))
        s.add(DictadoDB(id="d-u3", materia_codigo="U3", dictado_codigo="U3-2027-1C", virtual=False))
        # F2: grupo "Específicas de X" al que el usuario no le asocia carrera.
        s.add(CarreraDB(codigo="CX", nombre="Carrera X"))
        s.add(GrupoMateriaDB(id="g-cx", nombre="Específicas de Carrera X"))
        # F3: sede renombrada y una sede más.
        sede = s.exec(select(SedeDB)).first()
        sede.nombre = "Sede Central"
        s.add(sede)
        s.add(SedeDB(nombre="Anexo"))
        s.commit()


class TestReinicioNoPisaDatos:
    def test_abrir_la_app_de_nuevo_no_cambia_nada(self, motor):
        conexion.init_db()
        _cargar_datos_del_usuario(motor)
        antes = _foto(motor)

        _reiniciar_la_app(veces=2)

        despues = _foto(motor)
        cambiaron = [t for t in antes if antes[t] != despues.get(t)]
        assert cambiaron == [], f"un arranque modificó datos en: {cambiaron}"

    def test_borrar_todas_las_sedes_no_las_recrea_al_reiniciar(self, motor):
        conexion.init_db()
        with Session(motor) as s:
            for sede in s.exec(select(SedeDB)).all():
                s.delete(sede)
            s.commit()

        _reiniciar_la_app()

        with Session(motor) as s:
            assert s.exec(select(SedeDB)).all() == []

    def test_el_valor_cargado_sigue_ahi(self, motor):
        """Chequeo directo de lo que importa, además de la foto completa."""
        conexion.init_db()
        _cargar_datos_del_usuario(motor)

        _reiniciar_la_app()

        with Session(motor) as s:
            u1 = s.get(MateriaDB, "U1")
            assert (u1.horas_teoria, u1.horas_laboratorio) == (None, 6)
            assert s.get(DictadoDB, "d-u2").virtual is True
            assert s.get(DictadoDB, "d-u3").virtual is False
            assert s.exec(
                select(GrupoMateriaCarreraDB).where(GrupoMateriaCarreraDB.grupo_id == "g-cx")
            ).all() == []
            assert {x.nombre for x in s.exec(select(SedeDB)).all()} == {"Sede Central", "Anexo"}


class TestMigracionesDeUnaVez:
    def test_horas_teoria_se_completa_una_vez_y_despues_se_respeta(self):
        eng = _motor_memoria()
        with Session(eng) as s:
            s.add(MateriaDB(codigo="L1", nombre="Legado", horas_semanales=8, horas_laboratorio=None))
            s.commit()
        conexion._migrate_horas_teoria_desde_semanales(eng)
        with Session(eng) as s:
            m = s.get(MateriaDB, "L1")
            assert (m.horas_teoria, m.horas_laboratorio) == (8, 0)
            m.horas_teoria, m.horas_laboratorio = None, 5
            s.add(m)
            s.commit()
        conexion._migrate_horas_teoria_desde_semanales(eng)
        with Session(eng) as s:
            m = s.get(MateriaDB, "L1")
            assert (m.horas_teoria, m.horas_laboratorio) == (None, 5)

    def test_asociacion_grupo_carrera_se_hace_una_vez(self):
        eng = _motor_memoria()
        with Session(eng) as s:
            s.add(CarreraDB(codigo="CX", nombre="Carrera X"))
            s.add(GrupoMateriaDB(id="g-cx", nombre="Específicas de Carrera X"))
            s.commit()
        conexion._migrate_grupo_materia_schema_v2(eng)
        with Session(eng) as s:
            asociadas = s.exec(select(GrupoMateriaCarreraDB)).all()
            assert [(a.grupo_id, a.carrera_codigo) for a in asociadas] == [("g-cx", "CX")]
            for a in asociadas:
                s.delete(a)  # el usuario la quita
            s.commit()
        conexion._migrate_grupo_materia_schema_v2(eng)
        with Session(eng) as s:
            assert s.exec(select(GrupoMateriaCarreraDB)).all() == []

    def test_sede_por_defecto_se_siembra_una_vez(self):
        eng = _motor_memoria()
        with eng.connect() as conn:
            conexion._seed_default_sede_if_empty(conn)
        with Session(eng) as s:
            assert [x.nombre for x in s.exec(select(SedeDB)).all()] == ["Pellegrini"]
            for x in s.exec(select(SedeDB)).all():
                s.delete(x)
            s.commit()
        with eng.connect() as conn:
            conexion._seed_default_sede_if_empty(conn)
        with Session(eng) as s:
            assert s.exec(select(SedeDB)).all() == []

    def test_con_sedes_ya_cargadas_igual_queda_registrada(self):
        """Una base que ya tenía sedes cuando llegó la versión nueva no
        tiene que recrear "Pellegrini" si el usuario las borra después."""
        eng = _motor_memoria()
        with Session(eng) as s:
            s.add(SedeDB(nombre="Propia"))
            s.commit()
        with eng.connect() as conn:
            conexion._seed_default_sede_if_empty(conn)
        with Session(eng) as s:
            for x in s.exec(select(SedeDB)).all():
                s.delete(x)
            s.commit()
        with eng.connect() as conn:
            conexion._seed_default_sede_if_empty(conn)
        with Session(eng) as s:
            assert s.exec(select(SedeDB)).all() == []


class TestCargaInicialDeMaterias:
    """`init_db()` sobre una base nueva y vacía deja registrada la migración de
    `horas_teoria` (no hay materias que migrar). Las materias que se cargan
    después con `scripts/load_initial_data.py --reset` tienen que nacer con la
    teoría completa: ya no hay una migración que lo haga en cada arranque."""

    @staticmethod
    def _excel(tmp_path, monkeypatch):
        import pandas as pd

        import scripts.load_initial_data as carga

        ruta = tmp_path / "maestro.xlsx"
        pd.DataFrame([
            {"codigo_plan": "A1", "nombre": "Con horas", "horas": 4,
             "codigo_guarani": "-", "periodo": "cuatrimestral", "electiva": False},
            {"codigo_plan": "A2", "nombre": "Sin horas", "horas": "-",
             "codigo_guarani": "-", "periodo": "anual", "electiva": False},
        ]).to_excel(ruta, index=False)
        monkeypatch.setattr(carga, "MAESTRO_MATERIAS", ruta)
        return carga

    def test_las_materias_cargadas_por_el_script_nacen_con_la_teoria_completa(
        self, motor, tmp_path, monkeypatch
    ):
        carga = self._excel(tmp_path, monkeypatch)
        _reiniciar_la_app(1)  # base nueva y vacía

        with Session(motor) as s:
            carga.load_materias(s)
        with Session(motor) as s:
            con, sin = s.get(MateriaDB, "A1"), s.get(MateriaDB, "A2")
            assert (con.horas_semanales, con.horas_teoria, con.horas_laboratorio) == (4, 4, 0)
            assert (sin.horas_semanales, sin.horas_teoria, sin.horas_laboratorio) == (None, None, None)

    def test_y_los_reinicios_siguientes_no_cambian_nada(self, motor, tmp_path, monkeypatch):
        carga = self._excel(tmp_path, monkeypatch)
        _reiniciar_la_app(1)
        with Session(motor) as s:
            carga.load_materias(s)

        def horas():
            with Session(motor) as s:
                return [(m.codigo, m.horas_semanales, m.horas_teoria, m.horas_laboratorio)
                        for m in s.exec(select(MateriaDB).order_by(MateriaDB.codigo))]

        antes = horas()
        _reiniciar_la_app(2)  # (asigna el grupo "Sin clasificar": eso no son horas)

        assert horas() == antes == [("A1", 4, 4, 0), ("A2", None, None, None)]

    def test_una_materia_creada_a_mano_en_una_base_nueva_no_se_pisa_al_reiniciar(self, motor):
        """El usuario arranca la app vacía y carga una materia con teoría
        vacía y laboratorio: reiniciar no tiene que volver a llenarla."""
        _reiniciar_la_app(1)
        with Session(motor) as s:
            sin_clasificar = s.exec(
                select(GrupoMateriaDB).where(GrupoMateriaDB.es_sin_clasificar == True)  # noqa: E712
            ).one()
            s.add(MateriaDB(codigo="N1", nombre="A mano", horas_semanales=9,
                            horas_teoria=None, horas_laboratorio=6, grupo_id=sin_clasificar.id))
            s.commit()

        _reiniciar_la_app(2)

        with Session(motor) as s:
            m = s.get(MateriaDB, "N1")
            assert (m.horas_teoria, m.horas_laboratorio) == (None, 6)


class TestVirtualDelDictadoSeConserva:
    """D-033 (b): "Conservar lo elegido"."""

    def _base_con_dictados(self):
        eng = _motor_memoria()
        with Session(eng) as s:
            s.add(MateriaDB(codigo="V", nombre="Virtual", virtual=True))
            s.add(MateriaDB(codigo="P", nombre="Presencial", virtual=False))
            s.commit()
            s.add(DictadoDB(id="d-v", materia_codigo="V", dictado_codigo="V-1", virtual=True))
            s.add(DictadoDB(id="d-p", materia_codigo="P", dictado_codigo="P-1", virtual=False))
            s.add(DictadoDB(id="d-h", materia_codigo="P", dictado_codigo="P-2", virtual=None))
            s.add(DictadoDB(id="d-o", materia_codigo="P", dictado_codigo="P-3", virtual=True))
            s.commit()
        return eng

    def test_los_explicitos_iguales_a_la_materia_se_conservan(self):
        eng = self._base_con_dictados()
        conexion._migrate_dictado_virtual_a_nullable(eng)
        conexion._migrate_dictado_virtual_a_nullable(eng)
        with Session(eng) as s:
            valores = {d.id: d.virtual for d in s.exec(select(DictadoDB)).all()}
        assert valores == {"d-v": True, "d-p": False, "d-h": None, "d-o": True}

    def test_el_esquema_viejo_sigue_normalizando_una_vez_al_convertir(self):
        """Con `virtual` NOT NULL (modelo viejo) el valor era una copia de la
        materia, no una elección: al convertir la tabla se pasa a Heredar."""
        eng = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
        )
        with eng.connect() as conn:
            conn.exec_driver_sql("CREATE TABLE materias (codigo VARCHAR PRIMARY KEY, virtual BOOLEAN)")
            conn.exec_driver_sql("INSERT INTO materias VALUES ('V', 1), ('P', 0)")
            conn.exec_driver_sql("""
                CREATE TABLE dictados (
                    id VARCHAR NOT NULL PRIMARY KEY,
                    materia_codigo VARCHAR NOT NULL,
                    dictado_codigo VARCHAR NOT NULL DEFAULT '',
                    inicio_dictado DATE, fin_dictado DATE,
                    activo BOOLEAN NOT NULL DEFAULT 1,
                    activo_override_manual BOOLEAN,
                    virtual BOOLEAN NOT NULL DEFAULT 0
                )
            """)
            conn.exec_driver_sql(
                "INSERT INTO dictados (id, materia_codigo, dictado_codigo, virtual) VALUES "
                "('copia-v', 'V', 'V-1', 1), ('copia-p', 'P', 'P-1', 0), ('distinto', 'P', 'P-2', 1)"
            )
            conn.commit()
        conexion._migrate_dictado_virtual_a_nullable(eng)
        with eng.connect() as conn:
            valores = dict(conn.exec_driver_sql("SELECT id, virtual FROM dictados").fetchall())
        assert valores == {"copia-v": None, "copia-p": None, "distinto": 1}
        # y una vez convertida, lo que el usuario elija ya no se toca
        with eng.connect() as conn:
            conn.exec_driver_sql("UPDATE dictados SET virtual = 1 WHERE id = 'copia-v'")
            conn.commit()
        conexion._migrate_dictado_virtual_a_nullable(eng)
        with eng.connect() as conn:
            assert conn.exec_driver_sql(
                "SELECT virtual FROM dictados WHERE id = 'copia-v'"
            ).fetchone()[0] == 1


ANTIGUA = RAIZ / "data" / "database_backup_2026-04-19_consolidado.db"


@pytest.mark.skipif(not ANTIGUA.exists(), reason="no está la copia antigua de la base")
class TestActualizarDesdeUnaBaseAntigua:
    """La versión nueva abre una base de abril (esquema viejo) y la migra;
    abrir la app otra vez después no cambia nada."""

    def test_migra_y_despues_un_reinicio_no_cambia_nada(self, tmp_path, monkeypatch):
        copia = tmp_path / "antigua.db"
        shutil.copy(ANTIGUA, copia)
        eng = _motor_archivo(copia)
        monkeypatch.setattr(conexion, "engine", eng)
        conexion.reset_init_state()
        try:
            conexion.init_db()  # primer arranque con la versión nueva
            antes = _foto(eng)

            _reiniciar_la_app(veces=2)

            despues = _foto(eng)
            cambiaron = [t for t in antes if antes[t] != despues.get(t)]
            assert cambiaron == [], f"un arranque posterior modificó datos en: {cambiaron}"
        finally:
            conexion.reset_init_state()
