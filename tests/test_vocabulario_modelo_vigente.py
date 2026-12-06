"""Guardas de vocabulario y de código inalcanzable (auditoría pre-demo).

El modelo de sedes por carrera (``CarreraSedeDB`` + sede default de
comunes) fue reemplazado por los grupos de materias (``GrupoMateriaDB``);
``ComisionDB.carrera_asignada`` es hoy sólo una etiqueta visual. Estos
tests evitan que los textos que ve el usuario (ayuda del asignador,
mensajes de diagnóstico, portada) o los docstrings vuelvan a describir el
modelo viejo.

Cada entrada es ``(archivo, frase)``: la frase NO debe aparecer en el
archivo. Se normaliza el código fuente (se unen los literales
adyacentes y se colapsan los espacios) para que las frases cortadas en
varias líneas se detecten igual. No se escanea todo el repo a propósito:
``carrera_sede_service.py``, las migraciones de ``connection.py`` y el
docstring de ``CarreraSedeDB`` describen el modelo viejo como historia.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent

FRASES_OBSOLETAS: list[tuple[str, str]] = [
    # --- T1a: panel y mensajes del asignador ---------------------------
    ("src/ui/asignacion_panel.py", "Carreras** → sedes habilitadas"),
    ("src/ui/asignacion_panel.py", "si no, sede de la carrera"),
    ("src/ui/asignacion_panel.py", "la carrera no tiene sedes habilitadas"),
    ("src/ui/asignacion_resultado_ui.py", "sedes habilitadas para cada carrera"),
    ("src/services/asignacion_aulas_helpers.py", "habilitadas para la carrera o la sede default"),
    ("src/services/asignacion_aulas_helpers.py", "restriccion de sede por carrera"),
    # --- T1b: páginas y docstring de ComisionDB ------------------------
    ("app/pages/3_🎓_Carreras.py", "sedes habilitadas para dictar sus materias"),
    ("app/main.py", "**📊 Planes**"),
    ("src/database/models.py", "sobrescribe la restriccion de sede del LP"),
    # --- T2: comentario de LPConfig ------------------------------------
    ("src/services/asignacion_aulas_service.py", "sede de la carrera si no"),
    # --- T4: comentarios que hablaban de un "override de sede" ---------
    ("src/database/models.py", "Override de la carrera que define la sede admisible"),
    ("src/database/connection.py", "Override de la carrera que define la sede admisible"),
    ("src/services/plan_generation_service.py", "Heredar override de sede del template"),
    ("src/services/schedule_service.py", "el override de carrera de sede"),
    ("src/services/cronograma_import_service.py", "el override de sede del LP"),
    ("src/services/asignacion_aulas_service.py", "respetando el override de carrera"),
    # --- T4: estructuras del override que se escribían y nunca se leían --
    ("src/services/asignacion_aulas_service.py", "carrera_asignada_de_horario"),
    ("src/services/asignacion_aulas_service.py", "carrera_asignada_por_comision"),
]


def _normalizado(ruta: str) -> str:
    texto = (RAIZ / ruta).read_text(encoding="utf-8")
    # Une literales adyacentes ("abc"\n    "def") y colapsa espacios.
    texto = re.sub(r'"\s*\n\s*f?"', "", texto)
    return re.sub(r"\s+", " ", texto)


@pytest.mark.parametrize("ruta,frase", FRASES_OBSOLETAS)
def test_no_describe_el_modelo_viejo_de_sedes(ruta: str, frase: str) -> None:
    assert frase not in _normalizado(ruta), (
        f"{ruta} todavía dice «{frase}»: las sedes se configuran por "
        "grupo de materias (Materias → Grupos de materias)."
    )


def test_la_portada_nombra_todas_las_paginas() -> None:
    """``app/main.py`` lista los módulos del menú: no puede quedar uno afuera
    ni con un nombre que ya no existe (la página 5 se llama «Cursada»)."""
    portada = (RAIZ / "app/main.py").read_text(encoding="utf-8")
    for pagina in sorted((RAIZ / "app/pages").glob("*.py")):
        nombre = pagina.stem.split("_", 2)[2]  # "5_📊_Cursada" -> "Cursada"
        assert f"**{pagina.stem.split('_')[1]} {nombre}**" in portada, (
            f"La portada no lista la página {pagina.name}."
        )


def _codigo_inalcanzable() -> list[str]:
    hallazgos = []
    for base in ("app", "src"):
        for ruta in sorted((RAIZ / base).rglob("*.py")):
            arbol = ast.parse(ruta.read_text(encoding="utf-8"))
            for nodo in ast.walk(arbol):
                for campo in ("body", "orelse", "finalbody"):
                    bloque = getattr(nodo, campo, None)
                    if not isinstance(bloque, list):
                        continue
                    for i, sentencia in enumerate(bloque[:-1]):
                        if isinstance(
                            sentencia,
                            (ast.Return, ast.Raise, ast.Continue, ast.Break),
                        ):
                            hallazgos.append(
                                f"{ruta.relative_to(RAIZ)}:{bloque[i + 1].lineno}"
                            )
    return hallazgos


def test_no_hay_codigo_inalcanzable_en_app_ni_src() -> None:
    assert _codigo_inalcanzable() == []
