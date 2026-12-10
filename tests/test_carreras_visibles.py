"""Qué carreras dibuja la pestaña Dictados de Ciclos (R5-06, D-093/D-094).

Dibujar el cuerpo de las 11 carreras y de Comunes (≈940 selectores) hacía
lento el cambio de ciclo. Ahora sólo se dibujan las carreras que la persona
eligió, más las que tienen cambios sin guardar (si se dejaran de dibujar,
Streamlit tiraría el valor de sus selectores y el cambio se perdería).
"""
from __future__ import annotations

from src.ui.carreras_visibles import (
    COMUNES,
    carreras_con_pendientes,
    carreras_a_dibujar,
    agregar_elegida,
)


class TestCarrerasConPendientes:
    def test_selector_de_virtual_de_una_carrera(self):
        assert carreras_con_pendientes(["virtual_exc_IA_abc-123"]) == {"IA"}

    def test_selector_de_recursado_de_una_carrera(self):
        assert carreras_con_pendientes(["rec_mat_exc_IM_MAT101"]) == {"IM"}

    def test_lo_de_comunes_cuenta_como_comunes_aunque_traiga_una_carrera(self):
        claves = ["virtual_com_IA_abc", "rec_mat_com_IS_MAT101"]
        assert carreras_con_pendientes(claves) == {COMUNES}

    def test_varias_claves_se_juntan(self):
        claves = ["virtual_exc_IA_a", "rec_mat_exc_IA_M1", "rec_mat_exc_IM_M2"]
        assert carreras_con_pendientes(claves) == {"IA", "IM"}

    def test_claves_que_no_son_de_selectores_se_ignoran(self):
        assert carreras_con_pendientes(["dict_q", "virtual_", "rec_mat_"]) == set()

    def test_sin_claves(self):
        assert carreras_con_pendientes([]) == set()


class TestCarrerasADibujar:
    def test_por_defecto_no_se_dibuja_ninguna(self):
        assert carreras_a_dibujar([], set()) == set()

    def test_se_dibujan_las_elegidas(self):
        assert carreras_a_dibujar(["IA", COMUNES], set()) == {"IA", COMUNES}

    def test_una_carrera_con_pendientes_se_dibuja_aunque_no_este_elegida(self):
        assert carreras_a_dibujar(["IA"], {"IM"}) == {"IA", "IM"}


class TestAgregarElegida:
    def test_agrega_al_final(self):
        assert agregar_elegida(["IA"], "IM") == ["IA", "IM"]

    def test_no_repite(self):
        assert agregar_elegida(["IA", "IM"], "IA") == ["IA", "IM"]

    def test_desde_vacio(self):
        assert agregar_elegida([], "IA") == ["IA"]

    def test_no_modifica_la_lista_original(self):
        original = ["IA"]
        agregar_elegida(original, "IM")
        assert original == ["IA"]
