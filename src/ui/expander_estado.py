"""Mantiene abierto un expander cuyo título cambió por una acción de la persona.

En Streamlit un `st.expander` no tiene `key`: si su título cambia, es otro
elemento y vuelve cerrado (`expanded=False`). Como el título de cada carrera
resume dictados, virtuales y excepciones, casi cualquier acción lo cambia.
`expanded_tras_cambio` recuerda el último título de cada expander y, si
cambió mientras los filtros eran los mismos, lo deja abierto.
"""

from __future__ import annotations

from typing import Hashable


def expanded_tras_cambio(
    estado: dict, clave: Hashable, firma: Hashable, titulo: str,
) -> bool:
    """¿Debe estar abierto el expander `clave`?

    estado: dict guardado en `st.session_state` (se modifica).
    firma: lo que, si cambia, hace que los títulos cambien sin que haya sido
        una acción sobre los datos (ciclo, filtros, "abrir/cerrar todas").
        Con otra firma se parte de cero: todo vuelve a su estado por defecto.
    """
    if estado.get("firma") != firma:
        estado["firma"] = firma
        estado["titulos"] = {}
        estado["abiertos"] = set()
    titulos: dict = estado["titulos"]
    anterior = titulos.get(clave)
    titulos[clave] = titulo
    if anterior is not None and anterior != titulo:
        estado["abiertos"].add(clave)
    return clave in estado["abiertos"]
