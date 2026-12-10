"""Arma la base limpia del release (y de la demo) a partir de una base de trabajo.

Decisiones: D-059 (pedido), D-061 (modos de fábrica), D-062, D-063, D-064 y
D-069. Plan: ``PLAN_BASE_DEMO.md`` del programa gestor-aulas.

Qué hace, sobre una **copia** del origen (el origen nunca se modifica):

1. Migra la copia con las migraciones de esta versión de la app (los modos
   DURO/BLANDO de fábrica de cada grupo los pone esa migración).
2. Borra el clon ``2026-1C-demo-saturacion`` con su plan, las comisiones
   huérfanas, las validaciones huérfanas, el cronograma de prueba y el
   historial (``change_log``, corridas, clases, pronósticos).
3. Pone las reglas en default: ninguna carrera dicta recursado, las materias
   heredan, los dictados heredan la virtualidad, las obligatorias son
   presenciales y las optativas/electivas virtuales (a nivel materia), y borra
   el ``cupo = 1`` de materia.
4. Conserva del Plan v0 sus comisiones y horarios (y sus conflictos aceptados,
   sin los cuales el plan no cierra), los normaliza (horarios con Virtual
   explícito heredan, comisiones con cupo 1 pasan a 0, sin carrera asignada) y
   reapunta el plan al cronograma consolidado.
5. Deja una validación fresca del cronograma y del plan, compacta y verifica.

``derivar_con_corrida`` copia la base resultante y le agrega **una** corrida
del asignador con los modos de fábrica de cada grupo.

Nunca escribe en ``data/database.db`` del repo ni sobre un archivo existente.

Uso::

    uv run python scripts/construir_base_demo.py \\
        --origen <copia de la base de trabajo> \\
        --sin-corrida <salida>.db [--con-corrida <salida>.db] [--medir-duro]
"""

from __future__ import annotations

import argparse
import shutil
import sqlite3
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DB_DEL_REPO = REPO_ROOT / "data" / "database.db"


@dataclass(frozen=True)
class Nombres:
    """Cómo se llaman, en la base de trabajo, las cosas que se tocan."""

    ciclo_clon: str = "2026-1C-demo-saturacion"
    plan: str = "Plan v0"
    cronograma: str = "Horarios 1C 2026 Consolidados"
    cronograma_prueba: str = "2026 2C Test"
    # D-077: excepción a "obligatorias presenciales": Trabajo Final (G30) es
    # virtual a nivel materia (sus dictados heredan).
    obligatorias_virtuales: tuple[str, ...] = ("G30",)


# --------------------------------------------------------------------------
# Guardas y copia
# --------------------------------------------------------------------------

def _verificar_destino(origen: Path, destino: Path) -> None:
    destino_abs = destino.resolve()
    if destino_abs == DB_DEL_REPO.resolve():
        raise ValueError(
            "No escribo en data/database.db del repo: reemplazarla es otro "
            "paso, con su decisión y su comando exacto."
        )
    if destino_abs == origen.resolve():
        raise ValueError("El destino no puede ser el origen.")
    if destino_abs.exists():
        raise FileExistsError(f"El destino ya existe: {destino_abs}")


def _copiar(origen: Path, destino: Path) -> None:
    """Copia consistente con la API de SQLite; el origen se abre de sólo lectura."""
    destino.parent.mkdir(parents=True, exist_ok=True)
    src = sqlite3.connect(f"file:{origen.resolve()}?mode=ro", uri=True)
    dst = sqlite3.connect(destino)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()


def _engine(path: Path):
    from sqlalchemy.pool import NullPool
    from sqlmodel import create_engine

    return create_engine(
        f"sqlite:///{path}", poolclass=NullPool,
        connect_args={"check_same_thread": False},
    )


def _migrar(path: Path) -> None:
    """Lo mismo que ``init_db()`` pero sobre esta base y sin respaldo."""
    from sqlmodel import SQLModel

    from src.database import connection, respaldo
    from src.services import change_log_service  # noqa: F401  (registra hooks)

    eng = _engine(path)
    try:
        SQLModel.metadata.create_all(eng)
        connection._run_migrations(eng)
        version = respaldo.version_de_la_app()
        if version:
            respaldo.marcar_version(eng, version)
    finally:
        eng.dispose()


# --------------------------------------------------------------------------
# Pasos de limpieza (SQL con claves foráneas activadas: falla fuerte)
# --------------------------------------------------------------------------

def _uno(con: sqlite3.Connection, sql: str, *args):
    fila = con.execute(sql, args).fetchone()
    return fila[0] if fila else None


def _borrar_plan(con: sqlite3.Connection, plan_id: str) -> None:
    for tabla in ("clases", "lp_runs", "plan_validations",
                  "ignored_conflicts", "materia_forecast_config"):
        con.execute(f"DELETE FROM {tabla} WHERE plan_cursada_id=?", (plan_id,))
    con.execute(
        "DELETE FROM horarios WHERE comision_id IN "
        "(SELECT id FROM comisiones WHERE plan_cursada_id=?)", (plan_id,))
    con.execute("DELETE FROM comisiones WHERE plan_cursada_id=?", (plan_id,))
    con.execute("DELETE FROM planificaciones_cursada WHERE id=?", (plan_id,))


def _borrar_clon_y_huerfanos(con: sqlite3.Connection, nombres: Nombres) -> None:
    clon = nombres.ciclo_clon
    for (plan_id,) in con.execute(
        "SELECT id FROM planificaciones_cursada WHERE ciclo_id=?", (clon,)
    ).fetchall():
        _borrar_plan(con, plan_id)
    con.execute("DELETE FROM dictado_ciclo WHERE ciclo_id=?", (clon,))
    con.execute("DELETE FROM dictados WHERE id NOT IN "
                "(SELECT dictado_id FROM dictado_ciclo)")
    con.execute("DELETE FROM ciclo_plan_version WHERE ciclo_id=?", (clon,))
    con.execute("DELETE FROM ciclos WHERE id=?", (clon,))
    # Comisiones de cronogramas que ya no existen.
    huerfanas = ("SELECT id FROM comisiones WHERE schedule_id IS NOT NULL "
                 "AND schedule_id NOT IN (SELECT id FROM schedules)")
    con.execute(f"DELETE FROM horarios WHERE comision_id IN ({huerfanas})")
    con.execute(f"DELETE FROM comisiones WHERE id IN ({huerfanas})")
    con.execute("DELETE FROM schedule_validations WHERE schedule_id NOT IN "
                "(SELECT id FROM schedules)")


def _borrar_cronograma_de_prueba(path: Path, nombres: Nombres) -> None:
    """Por el servicio, que sabe qué cuelga de un cronograma."""
    from sqlmodel import Session, select

    from src.database.models import ScheduleDB
    from src.services.schedule_service import delete_schedule

    eng = _engine(path)
    try:
        with Session(eng) as s:
            for sch in s.exec(select(ScheduleDB).where(
                    ScheduleDB.nombre == nombres.cronograma_prueba)).all():
                delete_schedule(s, sch.id)
    finally:
        eng.dispose()


def _reglas_a_default(
    con: sqlite3.Connection, obligatorias_virtuales: tuple[str, ...] = (),
) -> None:
    con.execute("UPDATE carreras SET dicta_recursado=0")
    con.execute("UPDATE materias SET dicta_recursado=NULL "
                "WHERE dicta_recursado IS NOT NULL")
    con.execute("UPDATE materias SET cupo=NULL WHERE cupo=1")
    # Obligatorias presenciales, optativas/electivas (de la materia o de algún
    # plan de estudio) virtuales; los dictados heredan.
    con.execute(
        "UPDATE materias SET virtual = CASE WHEN codigo IN ("
        "SELECT codigo FROM materias WHERE optativa=1 UNION "
        "SELECT materia_codigo FROM plan_estudio WHERE optativa=1"
        ") THEN 1 ELSE 0 END")
    for codigo in obligatorias_virtuales:
        if con.execute("UPDATE materias SET virtual=1 WHERE codigo=?",
                       (codigo,)).rowcount != 1:
            raise ValueError(
                f"La materia {codigo!r} (obligatoria virtual, D-077) no existe.")
    con.execute("UPDATE dictados SET virtual=NULL WHERE virtual IS NOT NULL")


# D-093: la descripción no puede decir "Actual" (queda vieja sola).
DESCRIPCIONES_DE_CICLOS = {
    "2026-1C": "Primer cuatrimestre 2026",
    "2026-2C": "Segundo cuatrimestre 2026",
}


def _descripciones_de_ciclos(con: sqlite3.Connection) -> None:
    for ciclo_id, descripcion in DESCRIPCIONES_DE_CICLOS.items():
        if con.execute("UPDATE ciclos SET descripcion=? WHERE id=?",
                       (descripcion, ciclo_id)).rowcount != 1:
            raise ValueError(f"El ciclo {ciclo_id!r} no existe.")


def _una_fila(con: sqlite3.Connection, tabla: str, nombre: str) -> str:
    ids = [r[0] for r in con.execute(
        f"SELECT id FROM {tabla} WHERE nombre=?", (nombre,)).fetchall()]
    if len(ids) != 1:
        raise ValueError(
            f"Esperaba exactamente 1 fila en {tabla} llamada {nombre!r} y "
            f"hay {len(ids)}.")
    return ids[0]


def _plan_limpio_y_normalizado(
    con: sqlite3.Connection, plan_id: str, cronograma_id: str,
) -> None:
    for tabla in ("clases", "lp_runs", "plan_validations",
                  "materia_forecast_config"):
        con.execute(f"DELETE FROM {tabla} WHERE plan_cursada_id=?", (plan_id,))
    con.execute(
        "UPDATE horarios SET aula_id=NULL, aula_asignada_manualmente=0 "
        "WHERE comision_id IN "
        "(SELECT id FROM comisiones WHERE plan_cursada_id=?)", (plan_id,))
    con.execute("UPDATE planificaciones_cursada SET schedule_id=? WHERE id=?",
                (cronograma_id, plan_id))
    # D-064 D-M: se conserva lo acomodado a mano, normalizado.
    con.execute("UPDATE horarios SET virtual=NULL WHERE virtual=1")
    con.execute("UPDATE schedule_entries SET virtual=NULL WHERE virtual=1")
    con.execute("UPDATE comisiones SET cupo=0 WHERE cupo=1")
    con.execute("UPDATE comisiones SET carrera_asignada=NULL "
                "WHERE carrera_asignada IS NOT NULL")


def _validaciones_frescas(path: Path, plan_id: str, cronograma_id: str) -> None:
    from sqlalchemy import text
    from sqlmodel import Session

    from src.database.models import ScheduleDB
    from src.services import cronograma_validation_service as cvs
    from src.services import plan_validation_service as pvs

    eng = _engine(path)
    try:
        with Session(eng) as s:
            s.exec(text("DELETE FROM schedule_validations"))
            s.exec(text("DELETE FROM plan_validations "
                        "WHERE plan_cursada_id = :p").bindparams(p=plan_id))
            s.commit()
            ciclo_id = s.get(ScheduleDB, cronograma_id).ciclo_id
            # Con "excluir optativas" activado, el valor por defecto del panel.
            cvs.persist_validation(s, cvs.validar_cronograma(
                s, cronograma_id, ciclo_id, exclude_optativas=True))
            pvs.persist_validation(s, pvs.validar_plan(
                s, plan_id, exclude_optativas=True))
    finally:
        eng.dispose()


def _vaciar_historial_y_compactar(path: Path) -> None:
    con = sqlite3.connect(path)
    try:
        con.execute("DELETE FROM change_log")
        con.commit()
        con.execute("VACUUM")
    finally:
        con.close()


# --------------------------------------------------------------------------
# API
# --------------------------------------------------------------------------

def construir_base(
    origen: Path, destino: Path, *, nombres: Nombres = Nombres(),
) -> dict:
    """Arma la base **sin corrida** en ``destino`` y la verifica."""
    origen, destino = Path(origen), Path(destino)
    _verificar_destino(origen, destino)
    _copiar(origen, destino)
    try:
        _migrar(destino)
        con = sqlite3.connect(destino)
        con.execute("PRAGMA foreign_keys=ON")
        try:
            _borrar_clon_y_huerfanos(con, nombres)
            con.commit()
        finally:
            con.close()
        _borrar_cronograma_de_prueba(destino, nombres)

        con = sqlite3.connect(destino)
        con.execute("PRAGMA foreign_keys=ON")
        try:
            _reglas_a_default(con, nombres.obligatorias_virtuales)
            _descripciones_de_ciclos(con)
            plan_id = _una_fila(con, "planificaciones_cursada", nombres.plan)
            cronograma_id = _una_fila(con, "schedules", nombres.cronograma)
            _plan_limpio_y_normalizado(con, plan_id, cronograma_id)
            con.commit()
        finally:
            con.close()

        _validaciones_frescas(destino, plan_id, cronograma_id)
        _vaciar_historial_y_compactar(destino)
        return verificar(destino, con_corrida=False, nombres=nombres)
    except BaseException:
        destino.unlink(missing_ok=True)  # no dejar una base a medias
        raise


def derivar_con_corrida(
    sin_corrida: Path, destino: Path, *, nombres: Nombres = Nombres(),
) -> dict:
    """Copia la base sin corrida y le agrega **una** corrida del asignador con
    el modo de fábrica de cada grupo."""
    from sqlmodel import Session

    from src.services.asignacion_aulas_service import LPConfig, run_lp
    from src.services.grupo_materia_service import modos_de_los_grupos

    sin_corrida, destino = Path(sin_corrida), Path(destino)
    _verificar_destino(sin_corrida, destino)
    _copiar(sin_corrida, destino)
    try:
        con = sqlite3.connect(destino)
        try:
            plan_id = _uno(con, "SELECT id FROM planificaciones_cursada")
            cronograma_id = _uno(
                con, "SELECT schedule_id FROM planificaciones_cursada")
        finally:
            con.close()
        eng = _engine(destino)
        try:
            with Session(eng) as s:
                resultado = run_lp(s, plan_id, LPConfig(
                    modos_por_grupo=modos_de_los_grupos(s)))
                # Se lee dentro de la sesión: la corrida queda desligada al salir.
                estado, mensaje = resultado.status, resultado.error_message
        finally:
            eng.dispose()
        if estado != "optimal":
            raise RuntimeError(
                f"El asignador no dio óptimo con los modos de fábrica: "
                f"{estado}. {mensaje or ''}")
        _validaciones_frescas(destino, plan_id, cronograma_id)
        con = sqlite3.connect(destino)
        try:
            con.execute("VACUUM")
        finally:
            con.close()
        return verificar(destino, con_corrida=True, nombres=nombres)
    except BaseException:
        destino.unlink(missing_ok=True)
        raise


def verificar(
    path: Path, *, con_corrida: bool, nombres: Nombres | None = None,
    exigir_version_actual: bool = True,
) -> dict:
    """Comprueba las invariantes de la base limpia y devuelve un resumen.
    Levanta ``AssertionError`` con el nombre de lo que está mal.

    ``exigir_version_actual=False`` acepta una base de una versión anterior de
    la app (la app la migra al abrirla), para las bases que viajan en el repo."""
    from src.database import respaldo
    from src.database.models import modo_de_fabrica

    path = Path(path)
    con = sqlite3.connect(path)
    try:
        def n(sql: str) -> int:
            return con.execute(sql).fetchone()[0]

        assert con.execute("PRAGMA foreign_key_check").fetchall() == [], \
            "foreign_key_check con filas"
        actual = respaldo.codigo_de_version(respaldo.version_de_la_app())
        version = n("PRAGMA user_version")
        if exigir_version_actual:
            assert version == actual, "user_version distinto de la app"
        else:
            assert version <= actual, "user_version más nuevo que la app"
        assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok", \
            "integrity_check"
        for ciclo_id, descripcion in DESCRIPCIONES_DE_CICLOS.items():
            assert con.execute("SELECT descripcion FROM ciclos WHERE id=?",
                               (ciclo_id,)).fetchone() == (descripcion,), \
                f"descripción del ciclo {ciclo_id}"
        assert n("SELECT count(*) FROM dictados WHERE virtual IS NOT NULL") == 0, \
            "dictados con Virtual explícito"
        assert n("SELECT count(*) FROM carreras WHERE dicta_recursado=1") == 0, \
            "carreras que dictan recursado"
        assert n("SELECT count(*) FROM materias "
                 "WHERE dicta_recursado IS NOT NULL") == 0, \
            "materias con recursado propio"
        assert n("SELECT count(*) FROM materias WHERE cupo=1") == 0, \
            "materias con cupo 1"
        excepciones = (nombres or Nombres()).obligatorias_virtuales
        marcas = ",".join("?" * len(excepciones)) or "''"
        assert con.execute(
            "SELECT count(*) FROM materias WHERE virtual=1 AND codigo NOT IN "
            "(SELECT codigo FROM materias WHERE optativa=1 UNION "
            "SELECT materia_codigo FROM plan_estudio WHERE optativa=1) "
            f"AND codigo NOT IN ({marcas})", excepciones,
        ).fetchone()[0] == 0, "materias obligatorias virtuales"
        assert con.execute(
            f"SELECT count(*) FROM materias WHERE virtual=0 "
            f"AND codigo IN ({marcas})", excepciones,
        ).fetchone()[0] == 0, "excepción obligatoria virtual presencial"
        assert n("SELECT count(*) FROM materias WHERE virtual=0 AND codigo IN "
                 "(SELECT codigo FROM materias WHERE optativa=1 UNION "
                 "SELECT materia_codigo FROM plan_estudio WHERE optativa=1)") == 0, \
            "materias optativas presenciales"
        assert n("SELECT count(*) FROM horarios WHERE virtual=1") == 0, \
            "horarios con Virtual explícito"
        assert n("SELECT count(*) FROM comisiones WHERE cupo=1") == 0, \
            "comisiones con cupo 1"
        assert n("SELECT count(*) FROM comisiones "
                 "WHERE carrera_asignada IS NOT NULL") == 0, \
            "comisiones con carrera asignada"
        assert n("SELECT count(*) FROM planificaciones_cursada") == 1, \
            "planes distintos de 1"
        assert n("SELECT count(*) FROM schedules") == 1, \
            "cronogramas distintos de 1"
        assert n("SELECT count(*) FROM planificaciones_cursada WHERE schedule_id "
                 "NOT IN (SELECT id FROM schedules)") == 0, \
            "plan apuntando a un cronograma inexistente"
        if nombres is not None:
            assert n("SELECT count(*) FROM ciclos WHERE id='%s'"
                     % nombres.ciclo_clon) == 0, "ciclo clon presente"
        assert n("SELECT count(*) FROM comisiones WHERE schedule_id IS NOT NULL "
                 "AND schedule_id NOT IN (SELECT id FROM schedules)") == 0, \
            "comisiones huérfanas"
        assert n("SELECT count(*) FROM clases") == 0, "clases"
        assert n("SELECT count(*) FROM materia_forecast_config") == 0, \
            "pronósticos fijados"
        assert n("SELECT count(*) FROM plan_validations") == 1, \
            "validaciones de plan distintas de 1"
        assert n("SELECT count(*) FROM schedule_validations") == 1, \
            "validaciones de cronograma distintas de 1"
        assert n("SELECT count(*) FROM lp_runs") == (1 if con_corrida else 0), \
            "corridas del asignador"
        con_aula = n("SELECT count(*) FROM horarios WHERE aula_id IS NOT NULL")
        if con_corrida:
            assert con_aula > 0, "la corrida no asignó aulas"
        else:
            assert con_aula == 0, "horarios con aula asignada"
        assert n("SELECT count(*) FROM horarios "
                 "WHERE aula_asignada_manualmente=1") == 0, \
            "pins manuales"

        carreras_por_grupo: dict[str, list[str]] = {}
        for gid, carrera in con.execute(
                "SELECT grupo_id, carrera_codigo FROM grupo_materia_carrera"):
            carreras_por_grupo.setdefault(gid, []).append(carrera)
        for gid, nombre, sin_clasificar, modo in con.execute(
                "SELECT id, nombre, es_sin_clasificar, modo_asignacion "
                "FROM grupo_materia").fetchall():
            esperado = modo_de_fabrica(
                nombre, bool(sin_clasificar), carreras_por_grupo.get(gid, []))
            assert modo == esperado, \
                f"modo del grupo {nombre!r}: {modo}, de fábrica {esperado}"

        presenciales = n(
            "SELECT count(*) FROM horarios h JOIN comisiones c "
            "ON c.id=h.comision_id JOIN materias m ON m.codigo=h.codigo_materia "
            "WHERE coalesce(h.virtual, m.virtual, 0)=0")
        return {
            "planes": n("SELECT count(*) FROM planificaciones_cursada"),
            "comisiones": n("SELECT count(*) FROM comisiones"),
            "horarios": n("SELECT count(*) FROM horarios"),
            "horarios_presenciales": presenciales,
            "horarios_con_aula": con_aula,
            "lp_runs": n("SELECT count(*) FROM lp_runs"),
            "ciclos": n("SELECT count(*) FROM ciclos"),
            "dictados": n("SELECT count(*) FROM dictados"),
            "tamano_mb": round(path.stat().st_size / 1e6, 2),
        }
    finally:
        con.close()


def medir_duro(base: Path) -> dict:
    """Corre el asignador con todos los grupos en DURO sobre una copia
    temporal (la base no se toca). Sirve para el caso infactible de la demo."""
    from sqlmodel import Session

    from src.services.asignacion_aulas_service import LPConfig, run_lp
    from src.services.grupo_materia_service import modos_de_los_grupos

    with tempfile.TemporaryDirectory() as tmp:
        copia = Path(tmp) / "copia.db"
        shutil.copyfile(base, copia)
        eng = _engine(copia)
        try:
            with Session(eng) as s:
                plan_id = s.connection().exec_driver_sql(
                    "SELECT id FROM planificaciones_cursada").fetchone()[0]
                modos = {g: "DURO" for g in modos_de_los_grupos(s)}
                t0 = time.time()
                r = run_lp(s, plan_id, LPConfig(modos_por_grupo=modos))
                return {"status": r.status, "segundos": round(time.time() - t0, 1),
                        "mensaje": (r.error_message or "")[:200]}
        finally:
            eng.dispose()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--origen", required=True, type=Path,
                    help="copia de la base de trabajo (sólo se lee)")
    ap.add_argument("--sin-corrida", required=True, type=Path,
                    help="salida: la base principal del release")
    ap.add_argument("--con-corrida", type=Path,
                    help="salida opcional: la misma base con 1 corrida hecha")
    ap.add_argument("--medir-duro", action="store_true",
                    help="mide el asignador con todos los grupos en DURO")
    args = ap.parse_args(argv)

    resumen = construir_base(args.origen, args.sin_corrida)
    print("sin corrida:", resumen)
    if args.con_corrida:
        print("con corrida:", derivar_con_corrida(args.sin_corrida, args.con_corrida))
    if args.medir_duro:
        print("todo DURO:", medir_duro(args.sin_corrida))
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(REPO_ROOT))
    raise SystemExit(main())
