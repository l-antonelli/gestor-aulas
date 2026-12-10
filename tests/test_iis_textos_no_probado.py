"""Cómo se muestra una regla que el diagnóstico no alcanzó a probar
(hallazgo 2 de la revisión Opus, D-095).

Antes una prueba cortada por tiempo llegaba con `feasible_relajado=False` y se
mostraba como "✅ no es problema por sí sola"; y "combina varias condiciones"
salía aunque hubiera reglas sin probar. Las dos afirmaciones eran falsas: lo no
probado no se sabe.
"""
from __future__ import annotations

from src.services.asignacion_aulas_helpers import (
    encabezado_regla_iis,
    texto_sin_causa_iis,
)

DESC = "más clases simultáneas que aulas disponibles"


class TestEncabezadoRegla:
    def test_no_probada_por_tiempo_no_dice_que_no_es_problema(self):
        det = {"feasible_relajado": False, "no_probado_por_tiempo": True}
        titulo, abierto = encabezado_regla_iis("R3", det, None, DESC)
        assert "no probado por tiempo" in titulo
        assert "✅" not in titulo and "no es problema" not in titulo
        assert titulo.startswith("⏱️")
        assert abierto is False

    def test_con_error_del_solver_se_dice_otra_cosa(self):
        det = {"feasible_relajado": False, "no_probado_por_error": True}
        titulo, _ = encabezado_regla_iis("R3", det, None, DESC)
        assert "falló el solver" in titulo and "tiempo" not in titulo
        assert "✅" not in titulo

    def test_probada_que_no_arregla_sigue_siendo_no_es_problema(self):
        det = {"feasible_relajado": False}
        titulo, abierto = encabezado_regla_iis("R3", det, None, DESC)
        assert "✅" in titulo and "no es problema por sí sola" in titulo
        assert abierto is False

    def test_causa_principal_abierta(self):
        det = {"feasible_relajado": True, "es_falso_positivo": False}
        titulo, abierto = encabezado_regla_iis("R8", det, "R8", DESC)
        assert "(causa principal)" in titulo and abierto is True

    def test_culpable_secundaria(self):
        det = {"feasible_relajado": True, "es_falso_positivo": False}
        titulo, abierto = encabezado_regla_iis("R11", det, "R8", DESC)
        assert "también podría aportar" in titulo and abierto is True

    def test_falso_positivo(self):
        det = {"feasible_relajado": True, "es_falso_positivo": True}
        titulo, abierto = encabezado_regla_iis("R4", det, None, DESC)
        assert "probablemente no es la causa real" in titulo and abierto is False


class TestTextoSinCausa:
    def test_sin_pruebas_pendientes_dice_que_combina_varias_condiciones(self):
        t = texto_sin_causa_iis([])
        assert "combina varias condiciones" in t

    def test_con_pruebas_sin_hacer_no_afirma_que_combina(self):
        t = texto_sin_causa_iis(["R8", "R11"])
        assert "combina varias condiciones" not in t
        assert "restricción de sede, sedes consecutivas" in t
        assert "R8" not in t
        assert "tiempo" in t
