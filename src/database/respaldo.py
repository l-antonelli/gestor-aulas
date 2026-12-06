"""Copia de seguridad automática de la base antes de migrarla.

Al abrir una versión nueva de la app sobre una base existente, las
migraciones reescriben datos viejos del usuario (por ejemplo, renumeran los
códigos de restricción de las corridas guardadas) y una falla a mitad de
camino dejaría la base en un estado intermedio. `init_db()` llama acá antes de
migrar:

- La versión de la app que migró por última vez se guarda en el propio
  archivo SQLite (``PRAGMA user_version``, sin tablas nuevas) como
  ``mayor*10000 + menor*100 + parche`` (0.13.1 -> 1301).
- Si la versión actual es distinta (incluye una base que nunca la tuvo: la
  primera apertura con una versión que trae esta función), se copia la base
  a ``<carpeta de la base>/backups/database_pre-v<versión>_<fecha>.db``.
- Se conservan las últimas ``COPIAS_A_CONSERVAR``; sólo se borran archivos
  con ese nombre, nunca otros que haya en la carpeta.
- Si la copia falla se levanta ``RespaldoError`` y NO se migra.
- Si la base es de una versión más nueva que la app (se reinstaló una
  versión vieja) no se copia ni se baja el marcador.
- Una base en memoria, o un archivo que todavía no existe, no se copia.
"""

from __future__ import annotations

import logging
import os
import re
import sqlite3
import tomllib
from datetime import datetime
from pathlib import Path

logger = logging.getLogger(__name__)

COPIAS_A_CONSERVAR = 3
CARPETA_DE_COPIAS = "backups"
PATRON_DE_COPIAS = "database_pre-v*.db"

_VERSION = re.compile(r"^(\d+)\.(\d+)\.(\d+)")


class RespaldoError(RuntimeError):
    """No se pudo hacer la copia de seguridad previa a la migración."""


def version_de_la_app() -> str | None:
    """Versión de ``pyproject.toml`` (que viaja con la app, instalada o
    portable). ``None`` si no se puede leer."""
    try:
        ruta = Path(__file__).resolve().parents[2] / "pyproject.toml"
        return tomllib.loads(ruta.read_text(encoding="utf-8"))["project"]["version"]
    except Exception:  # noqa: BLE001 - sin versión no se respalda, pero se migra
        logger.warning("No pude leer la versión de la app desde pyproject.toml")
        return None


def codigo_de_version(version: str | None) -> int | None:
    """``"0.13.1"`` -> ``1301``. ``None`` si no tiene forma mayor.menor.parche."""
    if not version:
        return None
    m = _VERSION.match(version.strip())
    if not m:
        return None
    mayor, menor, parche = (int(x) for x in m.groups())
    return mayor * 10000 + menor * 100 + parche


def _ruta_de_la_base(eng) -> Path | None:
    """Archivo de la base SQLite, o ``None`` si es en memoria u otro motor."""
    if eng.url.get_backend_name() != "sqlite":
        return None
    db = eng.url.database
    if not db or db == ":memory:":
        return None
    return Path(db)


def _version_guardada(ruta: Path) -> int:
    con = sqlite3.connect(ruta)
    try:
        return con.execute("PRAGMA user_version").fetchone()[0]
    finally:
        con.close()


def _tiene_tablas(ruta: Path) -> bool:
    con = sqlite3.connect(ruta)
    try:
        return con.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type = 'table'"
        ).fetchone()[0] > 0
    finally:
        con.close()


def _copiar_con_api_de_sqlite(origen: Path, destino: Path) -> None:
    """Copia consistente con la API de respaldo de SQLite (sirve aunque otra
    conexión tenga la base abierta), y verifica que la copia abra."""
    src = sqlite3.connect(origen)
    dst = sqlite3.connect(destino)
    try:
        src.backup(dst)
        n_src = src.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()[0]
        n_dst = dst.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()[0]
        if n_src != n_dst:
            raise OSError("la copia no coincide con la base original")
    finally:
        dst.close()
        src.close()


def _rotar(carpeta: Path) -> None:
    copias = sorted(
        carpeta.glob(PATRON_DE_COPIAS),
        key=lambda p: (p.stat().st_mtime_ns, p.name),
        reverse=True,
    )
    for vieja in copias[COPIAS_A_CONSERVAR:]:
        try:
            vieja.unlink()
        except OSError:
            logger.warning("No pude borrar la copia vieja %s", vieja)


def respaldar_antes_de_migrar(eng, version: str) -> Path | None:
    """Copia la base si la versión de la app cambió desde la última migración.

    Devuelve la ruta de la copia, o ``None`` si no hacía falta. Levanta
    ``RespaldoError`` si hacía falta y no se pudo: quien la llama no debe
    migrar.
    """
    codigo = codigo_de_version(version)
    ruta = _ruta_de_la_base(eng)
    if codigo is None or ruta is None:
        return None
    if not ruta.exists() or ruta.stat().st_size == 0 or not _tiene_tablas(ruta):
        return None  # base nueva: no hay datos que proteger

    guardada = _version_guardada(ruta)
    if guardada == codigo:
        return None
    if guardada > codigo:
        logger.warning(
            "La base fue migrada por una versión más nueva (%s) que esta app (%s): "
            "no se hace copia ni se baja el marcador.", guardada, codigo,
        )
        return None

    carpeta = ruta.parent / CARPETA_DE_COPIAS
    nombre = f"database_pre-v{version}_{datetime.now():%Y-%m-%d_%H%M%S}.db"
    destino = carpeta / nombre
    temporal = carpeta / (nombre + ".tmp")
    try:
        carpeta.mkdir(parents=True, exist_ok=True)
        _copiar_con_api_de_sqlite(ruta, temporal)
        os.replace(temporal, destino)  # recién ahora cuenta como copia
    except Exception as e:  # noqa: BLE001
        try:
            temporal.unlink(missing_ok=True)
        except OSError:
            pass
        raise RespaldoError(
            f"No pude hacer la copia de seguridad de la base antes de actualizarla "
            f"({e}). No se migró nada: la base quedó como estaba. Liberá espacio en "
            f"disco o revisá los permisos de {carpeta} y volvé a abrir la aplicación."
        ) from e
    logger.info("Copia de seguridad previa a migrar: %s", destino)
    _rotar(carpeta)
    return destino


def marcar_version(eng, version: str) -> None:
    """Guarda la versión de la app como la última que migró esta base."""
    codigo = codigo_de_version(version)
    ruta = _ruta_de_la_base(eng)
    if codigo is None or ruta is None or not ruta.exists():
        return
    # Nunca bajar el marcador (se reinstaló una versión más vieja).
    if _version_guardada(ruta) > codigo:
        return
    con = sqlite3.connect(ruta)
    try:
        con.execute(f"PRAGMA user_version = {int(codigo)}")
        con.commit()
    finally:
        con.close()
