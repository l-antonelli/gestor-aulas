"""Dictados de Ciclos sólo dibuja las carreras elegidas (R5-06, D-094).

Por defecto no se abre ninguna: cada carrera es una fila con su resumen y un
botón "Abrir"; "Abrir todas" dibuja todo como antes.
"""
from __future__ import annotations

from streamlit.testing.v1 import AppTest

from tests.test_ciclos_estado_obsoleto import (  # noqa: F401  (fixtures y helpers)
    PAGINA, _abrir, base_temporal,
)

CLAVE = "dict_mostrar"


def _selectores_de_materias(at):
    return [
        s for s in at.selectbox
        if s.key and s.key.startswith(("rec_mat_", "virtual_"))
    ]


def _expander_k(at):
    return next((e for e in at.expander if e.label.startswith("🎓 K")), None)


def _textos(at) -> str:
    return "\n".join(m.value for m in at.markdown)


def test_por_defecto_no_se_dibuja_el_cuerpo_de_ninguna_carrera(base_temporal):
    at = _abrir(todas=False)
    assert _selectores_de_materias(at) == []
    assert _expander_k(at) is None
    assert at.multiselect(key=CLAVE).value == []


def test_la_carrera_cerrada_muestra_su_resumen_y_un_boton_para_abrirla(base_temporal):
    at = _abrir(todas=False)
    assert "🎓 K · Carrera K — 🟢 1 dictado" in _textos(at)
    assert at.button(key="dict_abrir_K") is not None


def test_el_boton_abrir_dibuja_esa_carrera_abierta(base_temporal):
    at = _abrir(todas=False)
    at.button(key="dict_abrir_K").click()
    at.run()
    assert not at.exception, at.exception
    assert _expander_k(at).proto.expanded is True
    assert len(_selectores_de_materias(at)) > 0
    assert at.multiselect(key=CLAVE).value == ["K"]


def test_abrir_todas_dibuja_todo_y_cerrar_todas_lo_saca(base_temporal):
    at = _abrir(todas=False)
    at.button(key="dict_open_all").click()
    at.run()
    assert not at.exception, at.exception
    assert _expander_k(at) is not None
    assert len(_selectores_de_materias(at)) > 0
    at.button(key="dict_close_all").click()
    at.run()
    assert not at.exception, at.exception
    assert _selectores_de_materias(at) == []
    assert at.multiselect(key=CLAVE).value == []


def test_elegir_en_el_selector_dibuja_la_carrera(base_temporal):
    at = _abrir(todas=False)
    at.multiselect(key=CLAVE).select("K")
    at.run()
    assert not at.exception, at.exception
    assert _expander_k(at) is not None


def test_una_carrera_con_cambios_sin_guardar_sigue_dibujada_aunque_se_saque(base_temporal):
    at = _abrir(todas=False)
    at.button(key="dict_abrir_K").click()
    at.run()
    clave_virtual = next(
        s.key for s in at.selectbox if s.key and s.key.startswith("virtual_")
    )
    at.selectbox(key=clave_virtual).select("Virtual")
    at.run()
    assert any("Cambios sin guardar" in m.value for m in at.markdown)

    at.multiselect(key=CLAVE).unselect("K")
    at.run()
    assert not at.exception, at.exception
    # No se perdió el cambio: la carrera sigue dibujada y el selector lo conserva.
    assert _expander_k(at) is not None
    assert at.selectbox(key=clave_virtual).value == "Virtual"
    assert any("Cambios sin guardar" in m.value for m in at.markdown)


def test_al_guardar_la_carrera_deja_de_estar_forzada(base_temporal):
    at = _abrir(todas=False)
    at.button(key="dict_abrir_K").click()
    at.run()
    clave_virtual = next(
        s.key for s in at.selectbox if s.key and s.key.startswith("virtual_")
    )
    at.selectbox(key=clave_virtual).select("Virtual")
    at.run()
    at.multiselect(key=CLAVE).unselect("K")
    at.run()
    at.button(key="btn_apply_batch_pending").click()
    at.run()
    assert not at.exception, at.exception
    at.run()
    assert _expander_k(at) is None


def test_volver_a_elegir_el_mismo_ciclo_conserva_lo_elegido(base_temporal):
    at = _abrir(todas=False)
    at.button(key="dict_abrir_K").click()
    at.run()
    assert _expander_k(at) is not None
    at.selectbox(key="sel_ciclo_dictados").select("2026-1C")  # mismo ciclo: se conserva
    at.run()
    assert _expander_k(at) is not None


def test_cambiar_de_ciclo_no_dibuja_selectores_de_materias(base_temporal):
    """El costo del cambio de ciclo era dibujar ≈940 selectores."""
    at = AppTest.from_file(PAGINA, default_timeout=120)
    at.run()
    at.selectbox(key="sel_ciclo_dictados").select("2026-1C")
    at.run()
    assert not at.exception, at.exception
    assert _selectores_de_materias(at) == []
