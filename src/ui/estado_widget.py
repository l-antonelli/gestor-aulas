"""Conciliación entre el valor de un control y el valor en la base.

Un control de Streamlit con `key` conserva su valor en `session_state`
aunque la base cambie por otro camino (otra sesión, otra página). Sin
conciliar, la pantalla muestra el valor viejo y, al aplicar, se pisa el
cambio ajeno.

Para cada control se guarda la *base*: el valor de la base que la persona
vio la última vez que el control estuvo sincronizado. Con eso, en cada
render se distingue:

- el control no se tocó y la base cambió -> se refresca al valor nuevo;
- la persona lo editó y la base no cambió -> edición pendiente normal;
- la persona lo editó y la base cambió debajo -> conflicto: no se pisa.

`reconciliar_widget` debe llamarse ANTES de crear el control en esa
corrida: Streamlit no deja escribir `session_state[key]` después.
"""

from __future__ import annotations

from typing import Any, MutableMapping

_FALTA = object()


def registrar_base(base: MutableMapping, key: str, valor_db: Any) -> None:
    """Anota el valor de la base de un control recién creado (sin pisar uno previo)."""
    base.setdefault(key, valor_db)


def reconciliar_widget(
    estado: MutableMapping, base: MutableMapping, key: str, valor_db: Any,
) -> str:
    """Concilia `estado[key]` con `valor_db` y devuelve qué pasó.

    Resultados: ``"nuevo"`` (el control todavía no existe: usará el valor de
    la base), ``"sincronizado"``, ``"refrescado"`` (se actualizó el estado),
    ``"editado"`` (edición pendiente) o ``"conflicto"`` (la base cambió
    debajo de una edición: el estado no se toca).
    """
    if key not in estado:
        base[key] = valor_db
        return "nuevo"
    visto = base.get(key, _FALTA)
    if visto is _FALTA:
        base[key] = visto = valor_db
    actual = estado[key]
    if actual == valor_db:
        base[key] = valor_db
        return "sincronizado"
    if actual == visto:
        estado[key] = valor_db
        base[key] = valor_db
        return "refrescado"
    if visto == valor_db:
        return "editado"
    return "conflicto"
