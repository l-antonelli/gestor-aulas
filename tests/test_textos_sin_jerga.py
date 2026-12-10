"""Sin jerga en los textos que ve la Secretaría (hallazgo 12, D-092).

λ, R4, R10, "pigeonhole" y "Hall" salían en el chequeo de factibilidad, en
las explicaciones del diagnóstico y en las ayudas de Grupos y Aulas. Los
códigos de regla (``R11``, ``compat-hall``) siguen siendo identificadores
internos: la pantalla muestra su nombre en palabras (``nombre_regla``).
"""

from __future__ import annotations

import re

import pytest
from streamlit.testing.v1 import AppTest

from src.services.factibilidad_service import nombre_regla
from tests.test_asignacion_panel_modos import _script_r11
from tests.test_mapa_saturacion_textos import JERGA, RAIZ, _textos_de_pantalla

ARCHIVOS = [
    "src/services/factibilidad_service.py",
    "src/services/asignacion_aulas_helpers.py",
    "src/services/asignacion_aulas_service.py",
    "src/ui/aula_cronograma_view.py",
    "src/ui/grupo_materia_editor.py",
    "app/pages/1_📚_Materias.py",
    "app/pages/5_📊_Cursada.py",
]


@pytest.mark.parametrize("archivo", ARCHIVOS)
def test_los_textos_de_pantalla_no_tienen_jerga(archivo):
    con_jerga = [
        (n, t[:70]) for n, t in _textos_de_pantalla(RAIZ / archivo)
        if JERGA.search(t)
    ]
    assert con_jerga == []


def _codigos_que_emite_el_chequeo() -> set[str]:
    fuente = (RAIZ / "src/services/factibilidad_service.py").read_text(
        encoding="utf-8",
    )
    codigos = set(re.findall(r'codigo_regla="([^"]+)"', fuente))
    codigos |= set(re.findall(r'codigo = "([^"]+)"', fuente))
    return codigos


def test_todo_codigo_del_chequeo_tiene_nombre_en_palabras():
    codigos = _codigos_que_emite_el_chequeo()
    assert {"R4", "R11", "compat-hall", "compat-pigeonhole"} <= codigos
    for codigo in codigos:
        nombre = nombre_regla(codigo)
        assert nombre != codigo, codigo
        assert not JERGA.search(nombre), nombre


def test_un_codigo_desconocido_se_muestra_tal_cual():
    assert nombre_regla("otra-cosa") == "otra-cosa"


def test_el_chequeo_muestra_el_nombre_de_la_regla_y_no_el_codigo(tmp_path):
    at = AppTest.from_function(
        _script_r11, args=(str(tmp_path / "db.sqlite"),), default_timeout=90,
    )
    at.run()
    for gid in ("GA", "GB"):
        at.radio(key=f"asig_modo_grupo_{gid}").set_value("DURO")
    at.run()
    at.button(key="asig_check_run").click().run()
    assert not at.exception, at.exception
    visibles = " ".join(
        [e.label for e in at.expander] + [c.value for c in at.caption]
        + [m.value for m in at.markdown] + [e.value for e in at.error]
    )
    assert "bloqueo(s) detectado(s)" in visibles
    assert nombre_regla("R11") in visibles
    assert not re.search(r"\*\*R\d+", visibles), visibles


def test_las_pruebas_del_diagnostico_se_muestran_en_palabras():
    from src.services.asignacion_aulas_helpers import nombre_prueba_iis

    assert nombre_prueba_iis("R8") == "restricción de sede"
    assert nombre_prueba_iis("R8 · Grupo X") == "restricción de sede · Grupo X"
    assert nombre_prueba_iis("combinaciones · resto") == "combinaciones · resto"
    assert not JERGA.search(nombre_prueba_iis("R11"))
