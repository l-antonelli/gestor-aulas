"""Copia de seguridad automática antes de migrar (D-034 c, D-036).

Cuando se abre una versión nueva de la app sobre una base existente (en el
instalador: la base del usuario en %LOCALAPPDATA%\\GestorAulas\\data), las
migraciones reescriben datos viejos del usuario. `init_db()` guarda antes una
copia de la base si la versión de la app cambió desde la última vez que
migró (`PRAGMA user_version`), se queda con las últimas 3 y, si la copia
falla, NO migra.
"""

from __future__ import annotations

import sqlite3

import pytest
from sqlalchemy.pool import NullPool
from sqlmodel import create_engine

import src.database.connection as conexion
import src.database.respaldo as respaldo


def _motor(ruta):
    return create_engine(
        f"sqlite:///{ruta}",
        poolclass=NullPool,
        connect_args={"check_same_thread": False},
    )


def _version_de_usuario(ruta) -> int:
    con = sqlite3.connect(ruta)
    try:
        return con.execute("PRAGMA user_version").fetchone()[0]
    finally:
        con.close()


def _contenido(ruta) -> dict[str, list[str]]:
    con = sqlite3.connect(ruta)
    try:
        tablas = [r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )]
        return {t: sorted(map(repr, con.execute(f'SELECT * FROM "{t}"'))) for t in tablas}
    finally:
        con.close()


def _crear_base_del_usuario(ruta) -> None:
    """Una base "de la versión anterior": tablas con datos y user_version 0."""
    con = sqlite3.connect(ruta)
    con.execute("CREATE TABLE materias (codigo VARCHAR PRIMARY KEY, nombre VARCHAR)")
    con.execute("INSERT INTO materias VALUES ('M1', 'Cargada por el usuario')")
    con.commit()
    con.close()


@pytest.fixture(name="app")
def app_fixture(tmp_path, monkeypatch):
    """La app apuntada a una base temporal, con la versión fijada en 0.13.1
    y las migraciones neutralizadas (acá sólo importa el respaldo)."""
    ruta = tmp_path / "datos" / "database.db"
    ruta.parent.mkdir()
    monkeypatch.setattr(conexion, "engine", _motor(ruta))
    version = {"actual": "0.13.1"}
    monkeypatch.setattr(respaldo, "version_de_la_app", lambda: version["actual"])
    migraciones: list[int] = []
    monkeypatch.setattr(conexion, "_run_migrations", lambda eng: migraciones.append(1))
    conexion.reset_init_state()

    class App:
        db = ruta
        backups = ruta.parent / "backups"
        version_actual = version
        corridas_de_migraciones = migraciones

        @staticmethod
        def abrir():
            conexion.reset_init_state()
            conexion.init_db()

        @staticmethod
        def archivos():
            return sorted(p.name for p in App.backups.glob("*")) if App.backups.exists() else []

    yield App
    conexion.reset_init_state()


class TestCodigoDeVersion:
    @pytest.mark.parametrize("texto,esperado", [
        ("0.13.1", 1301), ("0.14.0", 1400), ("1.2.3", 10203), ("0.9.12", 912),
    ])
    def test_codifica_mayor_menor_parche(self, texto, esperado):
        assert respaldo.codigo_de_version(texto) == esperado

    @pytest.mark.parametrize("texto", [None, "", "abc", "1.2"])
    def test_version_ilegible_da_none(self, texto):
        assert respaldo.codigo_de_version(texto) is None

    def test_la_version_real_sale_de_pyproject(self):
        v = respaldo.version_de_la_app()
        assert respaldo.codigo_de_version(v) is not None


class TestRespaldoAlCambiarLaVersion:
    def test_primer_arranque_con_version_nueva_respalda_antes_de_migrar(self, app):
        _crear_base_del_usuario(app.db)
        antes = _contenido(app.db)

        app.abrir()

        archivos = app.archivos()
        assert len(archivos) == 1
        assert archivos[0].startswith("database_pre-v0.13.1_") and archivos[0].endswith(".db")
        assert _contenido(app.backups / archivos[0]) == antes  # copia fiel, previa a migrar
        assert _version_de_usuario(app.db) == 1301
        assert app.corridas_de_migraciones == [1]

    def test_misma_version_no_vuelve_a_copiar(self, app):
        _crear_base_del_usuario(app.db)
        app.abrir()
        app.abrir()
        app.abrir()
        assert len(app.archivos()) == 1

    def test_version_nueva_vuelve_a_copiar(self, app):
        _crear_base_del_usuario(app.db)
        app.abrir()
        app.version_actual["actual"] = "0.14.0"
        app.abrir()
        assert len(app.archivos()) == 2
        assert _version_de_usuario(app.db) == 1400

    def test_guarda_sólo_las_últimas_3(self, app):
        _crear_base_del_usuario(app.db)
        for v in ["0.13.1", "0.13.2", "0.14.0", "0.14.1", "0.15.0"]:
            app.version_actual["actual"] = v
            app.abrir()
        archivos = app.archivos()
        assert len(archivos) == 3
        assert [a.split("_")[1] for a in archivos] == ["pre-v0.14.0", "pre-v0.14.1", "pre-v0.15.0"]

    def test_la_rotación_no_toca_archivos_ajenos(self, app):
        _crear_base_del_usuario(app.db)
        app.backups.mkdir()
        (app.backups / "mi_copia_manual.db").write_bytes(b"x")
        for v in ["0.13.1", "0.13.2", "0.14.0", "0.14.1"]:
            app.version_actual["actual"] = v
            app.abrir()
        assert "mi_copia_manual.db" in app.archivos()
        assert len([a for a in app.archivos() if a.startswith("database_pre-v")]) == 3

    def test_base_nueva_no_tiene_nada_que_respaldar(self, app):
        assert not app.db.exists()
        app.abrir()
        assert app.archivos() == []
        assert _version_de_usuario(app.db) == 1301  # igual queda marcada


class TestSiFallaElRespaldo:
    def test_no_migra_y_avisa(self, app, monkeypatch):
        _crear_base_del_usuario(app.db)

        def falla(*a, **k):
            raise OSError("disco lleno")

        monkeypatch.setattr(respaldo, "_copiar_con_api_de_sqlite", falla)
        with pytest.raises(respaldo.RespaldoError) as e:
            app.abrir()
        assert "no se migró" in str(e.value).lower()
        assert "disco lleno" in str(e.value)
        assert app.corridas_de_migraciones == []  # no migró
        assert _version_de_usuario(app.db) == 0  # no quedó marcada como migrada
        assert app.archivos() == []  # ni un archivo a medias

    def test_cuando_se_arregla_el_problema_reintenta(self, app, monkeypatch):
        _crear_base_del_usuario(app.db)
        real = respaldo._copiar_con_api_de_sqlite
        estado = {"falla": True}

        def a_veces(origen, destino):
            if estado["falla"]:
                raise OSError("disco lleno")
            return real(origen, destino)

        monkeypatch.setattr(respaldo, "_copiar_con_api_de_sqlite", a_veces)
        with pytest.raises(respaldo.RespaldoError):
            app.abrir()
        estado["falla"] = False
        app.abrir()
        assert len(app.archivos()) == 1
        assert app.corridas_de_migraciones == [1]


class TestCasosBorde:
    def test_bajar_de_version_no_respalda_ni_baja_el_marcador(self, app):
        _crear_base_del_usuario(app.db)
        app.version_actual["actual"] = "0.14.0"
        app.abrir()
        app.version_actual["actual"] = "0.13.1"  # se reinstaló una versión vieja
        app.abrir()  # no tiene que fallar
        assert len(app.archivos()) == 1  # sólo el de la subida
        assert _version_de_usuario(app.db) == 1400

    def test_base_en_memoria_se_ignora(self, monkeypatch):
        monkeypatch.setattr(conexion, "engine", create_engine("sqlite://"))
        monkeypatch.setattr(conexion, "_run_migrations", lambda eng: None)
        conexion.reset_init_state()
        try:
            conexion.init_db()  # no tiene que fallar ni crear carpetas
        finally:
            conexion.reset_init_state()

    def test_sin_version_legible_no_respalda_y_migra(self, app, monkeypatch):
        _crear_base_del_usuario(app.db)
        monkeypatch.setattr(respaldo, "version_de_la_app", lambda: None)
        app.abrir()
        assert app.archivos() == []
        assert app.corridas_de_migraciones == [1]


@pytest.fixture(name="app_real")
def app_real_fixture(tmp_path, monkeypatch):
    """Como `app` pero SIN neutralizar `_run_migrations`: la base se crea con
    `init_db` real en una versión vieja y se le carga un dato del usuario."""
    ruta = tmp_path / "datos" / "database.db"
    ruta.parent.mkdir()
    monkeypatch.setattr(conexion, "engine", _motor(ruta))
    version = {"actual": "0.12.0"}
    monkeypatch.setattr(respaldo, "version_de_la_app", lambda: version["actual"])
    conexion.reset_init_state()
    conexion.init_db()
    with conexion.engine.connect() as conn:
        conn.exec_driver_sql(
            "INSERT INTO sedes (id, nombre, es_default_comunes) VALUES (99, 'Sede del usuario', 0)"
        )
        conn.commit()
    version["actual"] = "0.13.1"
    conexion.reset_init_state()  # el usuario abre la app ya actualizada

    class App:
        db = ruta
        backups = ruta.parent / "backups"

        @staticmethod
        def archivos():
            return sorted(p.name for p in App.backups.glob("*")) if App.backups.exists() else []

    yield App
    conexion.reset_init_state()


class TestSiLaMigracionFallaACadaRerun:
    """Una migración que falla a mitad deja la base medio migrada; Streamlit
    reintenta `init_db()` en cada rerun. La copia buena (la previa al primer
    intento) no se puede perder ni reemplazar por la base a medio migrar."""

    @staticmethod
    def _migracion_que_falla_a_medias(monkeypatch):
        def a_medias(eng):
            with eng.connect() as conn:
                conn.exec_driver_sql("UPDATE sedes SET nombre = 'A MEDIO MIGRAR' WHERE id = 99")
                conn.commit()
            raise RuntimeError("falla simulada a mitad de la migración")

        monkeypatch.setattr(conexion, "_migrate_horas_teoria_desde_semanales", a_medias)

    def test_los_reruns_no_vuelven_a_copiar_la_base_medio_migrada(self, app_real, monkeypatch):
        original = _contenido(app_real.db)
        self._migracion_que_falla_a_medias(monkeypatch)

        for _ in range(6):  # seis reruns de Streamlit
            with pytest.raises(RuntimeError, match="falla simulada"):
                conexion.init_db()

        copias = [a for a in app_real.archivos() if a.startswith("database_pre-v0.13.1_")]
        assert len(copias) == 1
        assert _contenido(app_real.backups / copias[0]) == original  # la ORIGINAL
        assert _version_de_usuario(app_real.db) == 1200  # no quedó marcada como migrada

    def test_cuando_se_arregla_la_falla_migra_y_marca_sin_copiar_otra_vez(self, app_real, monkeypatch):
        real = conexion._migrate_horas_teoria_desde_semanales
        self._migracion_que_falla_a_medias(monkeypatch)
        with pytest.raises(RuntimeError):
            conexion.init_db()
        monkeypatch.setattr(conexion, "_migrate_horas_teoria_desde_semanales", real)

        conexion.init_db()

        assert _version_de_usuario(app_real.db) == 1301
        assert len([a for a in app_real.archivos() if a.startswith("database_pre-v")]) == 1


class TestLaRotacionNoBorraLaUltimaCopiaDeUnaVersionAnterior:
    @staticmethod
    def _copia(carpeta, version, dia, segundos):
        import os

        ruta = carpeta / f"database_pre-v{version}_2026-12-{dia:02d}_000000.db"
        ruta.write_bytes(b"x")
        os.utime(ruta, (segundos, segundos))
        return ruta.name

    def test_conserva_la_ultima_de_la_version_anterior_aunque_sobren_de_la_actual(self, tmp_path):
        carpeta = tmp_path / "backups"
        carpeta.mkdir()
        vieja = self._copia(carpeta, "0.12.0", 1, 1_000)
        for i in range(2, 6):  # cuatro de la versión actual, más nuevas
            self._copia(carpeta, "0.13.1", i, 1_000 + i)

        respaldo._rotar(carpeta, "0.13.1")

        assert vieja in [p.name for p in carpeta.iterdir()]

    def test_sigue_dejando_sólo_3_cuando_son_de_versiones_distintas(self, tmp_path):
        carpeta = tmp_path / "backups"
        carpeta.mkdir()
        for i, v in enumerate(["0.11.0", "0.12.0", "0.12.1", "0.13.0", "0.13.1"], start=1):
            self._copia(carpeta, v, i, 1_000 + i)

        respaldo._rotar(carpeta, "0.13.1")

        assert sorted(p.name.split("_")[1] for p in carpeta.iterdir()) == [
            "pre-v0.12.1", "pre-v0.13.0", "pre-v0.13.1"
        ]


class TestElAvisoDeUnRespaldoFallido:
    """Streamlit reejecuta la página (y `init_db()`) en cada interacción: si el
    respaldo falla no se puede volver a copiar 65 MB en cada rerun ni mostrar
    un traceback."""

    @staticmethod
    def _copia_que_falla(monkeypatch):
        llamadas: list[int] = []

        def falla(*a, **k):
            llamadas.append(1)
            raise OSError("disco lleno")

        monkeypatch.setattr(respaldo, "_copiar_con_api_de_sqlite", falla)
        return llamadas

    def test_los_reruns_no_vuelven_a_copiar(self, app, monkeypatch):
        _crear_base_del_usuario(app.db)
        intentos = self._copia_que_falla(monkeypatch)

        for _ in range(5):  # cinco reruns, sin reiniciar la app
            with pytest.raises(respaldo.RespaldoError, match="disco lleno"):
                conexion.init_db()

        assert intentos == [1]
        assert app.corridas_de_migraciones == []

    def test_al_reiniciar_la_app_vuelve_a_intentar(self, app, monkeypatch):
        _crear_base_del_usuario(app.db)
        intentos = self._copia_que_falla(monkeypatch)
        with pytest.raises(respaldo.RespaldoError):
            conexion.init_db()

        with pytest.raises(respaldo.RespaldoError):
            app.abrir()  # reinicia el estado: es un arranque nuevo

        assert intentos == [1, 1]

    def test_en_streamlit_muestra_el_mensaje_y_corta_la_página_sin_traceback(self, app, monkeypatch):
        from streamlit.testing.v1 import AppTest

        _crear_base_del_usuario(app.db)
        self._copia_que_falla(monkeypatch)

        def pagina():
            import streamlit as st

            from src.database.connection import init_db

            init_db()
            st.write("CONTENIDO DE LA PÁGINA")

        for _ in range(2):  # y en el segundo rerun, lo mismo
            at = AppTest.from_function(pagina).run()
            assert not at.exception
            assert len(at.error) == 1
            assert "No pude hacer la copia de seguridad" in at.error[0].value
            assert "disco lleno" in at.error[0].value
            assert not at.markdown  # la página se cortó antes del contenido
