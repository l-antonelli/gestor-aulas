"""Generar plan desde un cronograma con problemas de contenido (R5-03, D-076).

Decisión de Luciano: "Permitir con advertencia". Un cronograma validado y al
día, pero con faltantes, conflictos o caminos imposibles, se puede usar para
generar un plan si el usuario confirma explícitamente una lista de esos
problemas. Uno sin validar o con cambios posteriores sigue sin poder usarse
(sus números no son confiables).
"""
from __future__ import annotations

from src.services.cronograma_validation_service import (
    ValidationStatus,
    texto_advertencia_generar_plan,
)


def _estado(*, validado=True, stale=False, problemas=()) -> ValidationStatus:
    return ValidationStatus(
        validation=object() if validado else None,  # type: ignore[arg-type]
        stale=stale,
        problemas=list(problemas),
        listo_para_plan=validado and not stale and not problemas,
        badge="",
    )


class TestGenerableConAdvertencia:
    def test_validado_al_dia_con_problemas_se_puede_con_advertencia(self):
        e = _estado(problemas=["29 materias faltantes"])
        assert e.listo_para_plan is False
        assert e.generable_con_advertencia is True

    def test_listo_no_necesita_advertencia(self):
        assert _estado().generable_con_advertencia is False

    def test_sin_validar_no_se_puede(self):
        assert _estado(validado=False).generable_con_advertencia is False

    def test_con_cambios_posteriores_no_se_puede(self):
        e = _estado(stale=True, problemas=["2 conflictos de horario"])
        assert e.generable_con_advertencia is False


class TestTextoAdvertencia:
    def test_lista_cada_problema_y_pide_confirmar(self):
        t = texto_advertencia_generar_plan(
            "Horarios 1C 2026 Consolidados",
            [
                "29 materias faltantes",
                "2 conflictos de horario intra-grupo",
                "2 bloqueos de camino de cursada",
            ],
        )
        assert "**Horarios 1C 2026 Consolidados**" in t
        for p in (
            "29 materias faltantes",
            "2 conflictos de horario intra-grupo",
            "2 bloqueos de camino de cursada",
        ):
            assert f"- {p}" in t
        assert "confirmá" in t.lower()
