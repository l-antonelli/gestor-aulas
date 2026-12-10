"""Horas guardadas en UTC, mostradas en hora local.

La base guarda los instantes (por ejemplo ``LPRunDB.run_at``) en UTC y sin
zona. Mostrarlos tal cual los adelanta 3 horas en Argentina: una corrida de
las 14:23 figuraba como 17:23.
"""

from __future__ import annotations

from datetime import datetime, timezone, tzinfo
from typing import Optional

FORMATO_FECHA_HORA = "%Y-%m-%d %H:%M"


def utc_a_local(
    instante: datetime, zona: Optional[tzinfo] = None,
) -> datetime:
    """Convierte un instante UTC a hora local.

    Un valor sin zona se toma como UTC (así lo guarda la base). Sin ``zona``
    se usa la del equipo, que es la que corresponde a quien mira la pantalla
    (la PC de la demo está en hora argentina) y no requiere el paquete
    ``tzdata`` en Windows.
    """
    if instante.tzinfo is None:
        instante = instante.replace(tzinfo=timezone.utc)
    return instante.astimezone(zona)


def formatear_hora_local(
    instante: datetime, zona: Optional[tzinfo] = None,
    formato: str = FORMATO_FECHA_HORA,
) -> str:
    """``instante`` UTC como texto en hora local (``2026-12-09 14:29``)."""
    return utc_a_local(instante, zona).strftime(formato)
