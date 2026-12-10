"""Textos y colores del mapa de saturación (hallazgos 4, 7, 10, 11 y 12 de la
revisión del asignador, 2026-12-09).

- 4/11: "Sólo compatibles (labs)" no hacía nada con la categoría "Peor caso",
  pero el texto y la leyenda de "Total sin sede" decían que sí.
- 7: nada avisaba que el mapa cuenta aulas y no plazas.
- 10: con un solo laboratorio compatible por materia, toda celda 1/1 salía
  amarilla y la sede entera 🟡 sin que compitieran varios horarios.
- 12: λ, R4, R10, "pigeonhole" y "Hall" en los textos de pantalla.
"""

from __future__ import annotations

import ast
import itertools
import re
from pathlib import Path

import pytest

from src.ui import asignacion_resultado_ui as ui

RAIZ = Path(__file__).resolve().parent.parent

JERGA = re.compile(r"λ|\bR\d+\b|pigeonhole|\bHall\b", re.IGNORECASE)


def _textos_de_pantalla(ruta: Path) -> list[tuple[int, str]]:
    """Cadenas del módulo que pueden llegar a la pantalla: todas menos las
    docstrings y los códigos internos sin espacios (``"R8"``,
    ``"compat-hall"``)."""
    arbol = ast.parse(ruta.read_text(encoding="utf-8"))
    docstrings: set[int] = set()
    for nodo in ast.walk(arbol):
        if isinstance(nodo, (ast.Module, ast.FunctionDef, ast.ClassDef)):
            if (
                nodo.body
                and isinstance(nodo.body[0], ast.Expr)
                and isinstance(nodo.body[0].value, ast.Constant)
            ):
                docstrings.add(id(nodo.body[0].value))
    out = []
    for nodo in ast.walk(arbol):
        if (
            isinstance(nodo, ast.Constant)
            and isinstance(nodo.value, str)
            and id(nodo) not in docstrings
            and len(nodo.value) > 4
            and re.search(r"\s", nodo.value)  # sin espacios = código interno
            # etiquetas internas de las pruebas del diagnóstico ("R8 · grupo"):
            # en pantalla pasan por nombre_prueba_iis
            and not re.match(r"R\d+ · ", nodo.value)
        ):
            out.append((nodo.lineno, nodo.value))
    return out


# ------------------------------------------------------------- hallazgo 4 / 11

@pytest.mark.parametrize("categoria, esperado", [
    ("peor", "catalogo"),
    ("teorica", "catalogo"),
    ("laboratorio", "compatibles"),
])
def test_solo_compatibles_aplica_unicamente_a_laboratorios(categoria, esperado):
    assert ui.oferta_efectiva(categoria, "compatibles") == esperado


def test_el_control_de_oferta_sale_solo_en_laboratorios():
    assert ui.mostrar_control_oferta(True, "laboratorio")
    assert not ui.mostrar_control_oferta(True, "peor")
    assert not ui.mostrar_control_oferta(True, "teorica")
    assert not ui.mostrar_control_oferta(False, "laboratorio")


def test_la_leyenda_no_habla_de_oferta_de_labs_fuera_de_laboratorios():
    texto = ui._mapa_caption(
        modo="saturacion", vista="total", categoria="peor",
        oferta=ui.oferta_efectiva("peor", "compatibles"),
    )
    assert "sólo compatibles" not in texto.lower()
    assert "oferta de labs" not in texto.lower()


# ------------------------------------------------------------------ hallazgo 7

def test_el_mapa_avisa_que_cuenta_aulas_y_no_plazas():
    texto = ui._mapa_caption(
        modo="saturacion", vista="preferida", categoria="peor",
        oferta="catalogo",
    )
    assert "aulas, no plazas" in texto
    assert "Sobre-ocupados" in texto


# ----------------------------------------------------------------- hallazgo 10

def test_un_horario_contra_un_aula_no_es_amarillo():
    # 1/1: un solo horario usa el único aula, nadie compite.
    assert ui.ratio_para_color(demanda=1, ratio=1.0) <= 0.8


def test_dos_horarios_contra_dos_aulas_siguen_ajustados():
    assert 0.8 < ui.ratio_para_color(demanda=2, ratio=1.0) <= 1.0


def test_un_horario_sin_aula_sigue_en_rojo():
    assert ui.ratio_para_color(demanda=1, ratio=1.5) > 1.0


def test_sin_demanda_no_cambia():
    assert ui.ratio_para_color(demanda=0, ratio=0.0) == 0.0


# ----------------------------------------------------------------- hallazgo 12

@pytest.mark.parametrize(
    "modo, vista, categoria, oferta",
    list(itertools.product(
        ["saturacion", "ocupacion"], ["dura", "preferida", "total"],
        ["peor", "teorica", "laboratorio"], ["catalogo", "compatibles"],
    )),
)
def test_la_leyenda_del_mapa_no_tiene_jerga(modo, vista, categoria, oferta):
    texto = ui._mapa_caption(
        modo=modo, vista=vista, categoria=categoria, oferta=oferta,
    )
    assert not JERGA.search(texto), texto


def test_los_textos_de_pantalla_del_resultado_no_tienen_jerga():
    ruta = RAIZ / "src" / "ui" / "asignacion_resultado_ui.py"
    con_jerga = [
        (n, t[:70]) for n, t in _textos_de_pantalla(ruta) if JERGA.search(t)
    ]
    assert con_jerga == []
