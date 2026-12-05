"""Que cada control muestre lo que hay en la base tras cualquier acción.

Un control de Streamlit con `key` tiene dos copias de su valor: la del
servidor (`session_state`) y la del navegador. Si el servidor vuelve a crear
el control con `index=`/`value=` (porque la acción terminó en `st.rerun()`
antes de dibujarlo, porque la clave se limpió, etc.), el navegador sigue
mostrando el valor viejo aunque el servidor "crea" que muestra el nuevo.
Sólo asignar `session_state[key]` antes de crear el control le avisa al
navegador que cambie (campo `set_value` del protocolo).

Por eso cada control se concilia con la base ANTES de crearlo y se le
asigna siempre el valor de la base, salvo que la persona lo haya editado y
todavía no aplicó (cambio pendiente). Para distinguir "lo editó" de "quedó
viejo" se guarda la *base vista*: el valor de la base con el que el control
quedó sincronizado la última vez.

Los controles se crean SIN `index=`/`value=`: el valor sale siempre de
`session_state` (si no, Streamlit avisa que el control tiene dos valores).
"""

from __future__ import annotations

from typing import Any, MutableMapping

_FALTA = object()


def reconciliar_widget(
    estado: MutableMapping, base: MutableMapping, key: str, valor_db: Any,
) -> str:
    """Deja `estado[key]` mostrando la base (o el cambio pendiente) y dice qué pasó.

    Resultados: ``"nuevo"`` (el control todavía no existía: se fija al valor de
    la base), ``"sincronizado"``, ``"refrescado"`` (la base cambió y el control
    no se había tocado: se actualiza), ``"editado"`` (cambio pendiente de la
    persona: se respeta) o ``"reemplazado"`` (había un cambio pendiente pero la
    base cambió por otra acción: gana la base).

    Hay que llamarla ANTES de crear el control en esa corrida: Streamlit no
    deja escribir `session_state[key]` después.
    """
    if key not in estado:
        estado[key] = valor_db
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
    estado[key] = valor_db
    base[key] = valor_db
    return "reemplazado"
