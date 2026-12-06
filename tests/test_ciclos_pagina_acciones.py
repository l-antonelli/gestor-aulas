"""Botones de la parte superior de Ciclos (D-035, tanda 2), con la página real.

Un botón, un efecto: "Crear" sólo crea y "Borrar huérfanos" sólo borra; ya
no hay "Sincronizar" ni un masivo que mezcle las dos cosas.
"""

from __future__ import annotations

from sqlmodel import Session, select

from src.database.models import DictadoDB, MateriaDB, PlanEstudioDB

from tests.test_ciclos_estado_obsoleto import (  # noqa: F401  (fixtures y helpers)
    _abrir, _textos, base_temporal,
)


def _agregar_materia_sin_dictado(eng, ids, codigo="M2"):
    with Session(eng) as s:
        s.add(MateriaDB(codigo=codigo, nombre=f"Materia {codigo}", periodo="cuatrimestral", active=True))
        s.flush()
        s.add(PlanEstudioDB(
            plan_version_id=ids["pv1"], materia_codigo=codigo,
            carrera_codigo="K", anio_plan=1, cuatrimestre_plan="2C",
        ))
        s.commit()


def _etiquetas(at):
    return {b.key: b.label for b in at.button if b.key}


def test_con_todo_creado_el_boton_de_crear_esta_deshabilitado(base_temporal):
    at = _abrir()
    boton = at.button(key="btn_create_dictados")
    assert boton.label == "➕ Crear dictados (ya están todos)"
    assert boton.disabled is True


def test_el_boton_de_crear_dice_cuantos_faltan_y_los_crea(base_temporal):
    eng, ids = base_temporal
    _agregar_materia_sin_dictado(eng, ids)
    at = _abrir()
    boton = at.button(key="btn_create_dictados")
    assert boton.label == "➕ Crear el dictado que falta"
    assert boton.disabled is False
    boton.click()
    at.run()
    with Session(eng) as s:
        assert {d.materia_codigo for d in s.exec(select(DictadoDB)).all()} == {"M1", "M2"}
    assert at.button(key="btn_create_dictados").disabled is True


def test_ya_no_hay_controles_de_sincronizar(base_temporal):
    eng, ids = base_temporal
    _agregar_materia_sin_dictado(eng, ids)
    at = _abrir()
    claves = set(_etiquetas(at))
    for viejo in ("btn_recompute_dictados", "btn_apply_sync", "btn_cancel_sync",
                  "btn_apply_all_divergencias_2026-1C"):
        assert viejo not in claves
    assert "Sincronizar" not in _textos(at)
    assert "Sincronizar" not in " ".join(_etiquetas(at).values())


def test_el_panel_de_la_pagina_usa_el_titulo_nuevo(base_temporal):
    eng, ids = base_temporal
    _agregar_materia_sin_dictado(eng, ids)
    texto = _textos(_abrir())
    assert "El ciclo no coincide con el plan" in texto
    assert "faltan 1" in texto


def test_crear_dictado_de_fila_dice_el_efecto(base_temporal):
    eng, ids = base_temporal
    _agregar_materia_sin_dictado(eng, ids)
    at = _abrir()
    assert at.button(key="btn_create_2026-1C_M2").label == "✅ Crear dictado"


def test_la_ayuda_de_la_pagina_define_recursado_y_las_excepciones(base_temporal):
    at = _abrir()
    texto = " ".join(m.value for m in at.markdown)
    assert "Recursado" in texto and "otro cuatrimestre" in texto
    assert "🔶" in texto and "excepción" in texto.lower()
