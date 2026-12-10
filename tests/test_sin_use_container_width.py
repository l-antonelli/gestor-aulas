"""Sin ``use_container_width`` (hallazgo 15 de la revisión del asignador).

Streamlit 1.52.2 avisa en la consola "use_container_width se quitará después
de 2025-12-31" y la reemplaza por ``width="stretch"`` (o ``"content"``). El
aviso ensucia la consola de la demo y el parámetro se rompe con una versión
nueva.
"""

from __future__ import annotations

import ast
import inspect
from pathlib import Path

import pytest
import streamlit as st

RAIZ = Path(__file__).resolve().parent.parent
ARCHIVOS = sorted(
    list((RAIZ / "src").rglob("*.py")) + list((RAIZ / "app").rglob("*.py"))
)


def _llamadas_con(argumento: str):
    for ruta in ARCHIVOS:
        arbol = ast.parse(ruta.read_text(encoding="utf-8"))
        for nodo in ast.walk(arbol):
            if isinstance(nodo, ast.Call) and any(
                k.arg == argumento for k in nodo.keywords
            ):
                yield ruta, nodo


def test_ningun_widget_usa_use_container_width():
    usos = [
        f"{r.relative_to(RAIZ)}:{n.lineno}"
        for r, n in _llamadas_con("use_container_width")
    ]
    assert usos == []


def test_los_widgets_con_ancho_aceptan_el_parametro_width():
    """`width=` sólo se pasa a funciones de Streamlit que lo aceptan."""
    mal = []
    for ruta, nodo in _llamadas_con("width"):
        if not isinstance(nodo.func, ast.Attribute):
            continue
        funcion = getattr(st, nodo.func.attr, None)
        if funcion is None or not callable(funcion):
            continue
        if "width" not in inspect.signature(funcion).parameters:
            mal.append(f"{ruta.relative_to(RAIZ)}:{nodo.lineno} {nodo.func.attr}")
    assert mal == []
