"""`init_db()` corre las migraciones una sola vez por proceso (D-032 c, D-036).

Streamlit re-ejecuta cada página en cada interacción y cada página llama
`init_db()`: antes, eso corría ~60 `ALTER TABLE` fallidos y varias
migraciones de datos en cada clic. Ahora la primera llamada migra y las
siguientes, en el mismo proceso y sobre la misma base, vuelven enseguida.

También cubre el arreglo de la base nueva y vacía: la sede por defecto se
sembraba sin `es_default_comunes` (columna NOT NULL sin default cuando la
tabla la crea `create_all`) y `init_db()` fallaba.
"""

from __future__ import annotations

import threading
import time

import pytest
from sqlalchemy.pool import NullPool
from sqlmodel import create_engine

import src.database.connection as conexion


def _motor(ruta):
    return create_engine(
        f"sqlite:///{ruta}",
        poolclass=NullPool,
        connect_args={"check_same_thread": False},
    )


@pytest.fixture(name="motor")
def motor_fixture(tmp_path, monkeypatch):
    """Apunta el módulo a una base de archivo temporal, con el estado de
    "ya migré" limpio antes y después."""
    eng = _motor(tmp_path / "t.db")
    monkeypatch.setattr(conexion, "engine", eng)
    conexion.reset_init_state()
    yield eng
    conexion.reset_init_state()


@pytest.fixture(name="espia")
def espia_fixture(monkeypatch):
    """Cuenta cuántas veces se ejecuta `_run_migrations` (sin cambiarla)."""
    real = conexion._run_migrations
    llamadas: list[str] = []

    def contando(eng):
        llamadas.append(str(eng.url))
        return real(eng)

    monkeypatch.setattr(conexion, "_run_migrations", contando)
    return llamadas


class TestBaseNuevaYVacia:
    def test_init_db_no_falla_y_siembra_una_sede(self, motor):
        conexion.init_db()
        with motor.connect() as conn:
            filas = conn.exec_driver_sql(
                "SELECT nombre, es_default_comunes FROM sedes"
            ).fetchall()
        assert filas == [("Pellegrini", 0)]

    def test_sembrar_la_sede_no_depende_del_default_de_la_columna(self, motor):
        """`create_all` deja `es_default_comunes` NOT NULL sin default: el
        INSERT de la semilla tiene que mandarlo explícito."""
        from sqlmodel import SQLModel

        SQLModel.metadata.create_all(motor)
        with motor.connect() as conn:
            conexion._seed_default_sede_if_empty(conn)
            n = conn.exec_driver_sql("SELECT COUNT(*) FROM sedes").fetchone()[0]
        assert n == 1


class TestUnaVezPorProceso:
    def test_la_segunda_llamada_no_vuelve_a_migrar(self, motor, espia):
        conexion.init_db()
        conexion.init_db()
        conexion.init_db()
        assert len(espia) == 1

    def test_force_vuelve_a_migrar(self, motor, espia):
        conexion.init_db()
        conexion.init_db(force=True)
        assert len(espia) == 2

    def test_reset_init_state_equivale_a_un_arranque_nuevo(self, motor, espia):
        conexion.init_db()
        conexion.reset_init_state()
        conexion.init_db()
        assert len(espia) == 2

    def test_otra_base_se_migra_aparte(self, motor, espia, tmp_path, monkeypatch):
        conexion.init_db()
        monkeypatch.setattr(conexion, "engine", _motor(tmp_path / "otra.db"))
        conexion.init_db()
        assert len(espia) == 2
        assert espia[0] != espia[1]

    def test_si_la_migracion_falla_no_queda_marcada(self, motor, monkeypatch):
        real = conexion._run_migrations
        estado = {"falla": True, "llamadas": 0}

        def a_veces_falla(eng):
            estado["llamadas"] += 1
            if estado["falla"]:
                raise RuntimeError("falla simulada")
            return real(eng)

        monkeypatch.setattr(conexion, "_run_migrations", a_veces_falla)
        with pytest.raises(RuntimeError, match="falla simulada"):
            conexion.init_db()
        estado["falla"] = False
        conexion.init_db()  # reintenta: no quedó marcada como hecha
        assert estado["llamadas"] == 2

    def test_llamadas_concurrentes_migran_una_sola_vez(self, motor, monkeypatch):
        real = conexion._run_migrations
        llamadas: list[int] = []

        def lenta(eng):
            llamadas.append(1)
            time.sleep(0.2)  # da tiempo a que las otras entren al lock
            return real(eng)

        monkeypatch.setattr(conexion, "_run_migrations", lenta)
        hilos = [threading.Thread(target=conexion.init_db) for _ in range(6)]
        for h in hilos:
            h.start()
        for h in hilos:
            h.join()
        assert len(llamadas) == 1
