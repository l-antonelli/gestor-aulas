"""Mantiene abierto el expander donde se actuó, sin abrir todos por una acción masiva.

En Streamlit un `st.expander` no tiene `key`: si su título cambia, es otro
elemento y vuelve cerrado (`expanded=False`). Como el título de cada carrera
resume dictados, virtuales y excepciones, casi cualquier acción lo cambia.

`actualizar_abiertos` recibe, en cada pasada, los títulos de todos los
expanders y recuerda cuáles cambiaron desde la pasada anterior:

- cambió uno solo -> fue una acción sobre ese expander: queda abierto;
- cambiaron varios -> acción masiva (p. ej. "Crear los N dictados que
  faltan"): no se abre ninguno nuevo y lo que estaba abierto no se toca.
"""

from __future__ import annotations

from typing import Hashable


def actualizar_abiertos(
    estado: dict, firma: Hashable, titulos: dict[Hashable, str],
) -> None:
    """Registra los títulos de esta pasada y marca el expander que cambió.

    estado: dict guardado en `st.session_state` (se modifica).
    firma: lo que, si cambia, hace que los títulos cambien sin que haya sido
        una acción sobre los datos (ciclo, filtros, "abrir/cerrar todas").
        Con otra firma se parte de cero: todo vuelve a estar cerrado.
    titulos: clave del expander -> título de esta pasada.
    """
    if estado.get("firma") != firma:
        estado["firma"] = firma
        estado["abiertos"] = set()
        estado["titulos"] = dict(titulos)
        return
    anteriores: dict = estado.get("titulos", {})
    cambiaron = [
        k for k, t in titulos.items() if k in anteriores and anteriores[k] != t
    ]
    if len(cambiaron) == 1:
        estado["abiertos"].add(cambiaron[0])
    estado["titulos"] = dict(titulos)


def esta_abierto(estado: dict, clave: Hashable) -> bool:
    return clave in estado.get("abiertos", ())
