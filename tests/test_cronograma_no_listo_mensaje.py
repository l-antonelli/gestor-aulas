"""El asistente "Generar plan" explica por qué un cronograma no sirve (R1-04).

Antes, cuando ningún cronograma estaba listo, el aviso mandaba siempre a
"Cronogramas → Validar". Pero si el cronograma ya está validado y al día y el
problema es su contenido (materias faltantes, conflictos de horario), volver a
validar no lo habilita: el texto engañaba.
"""

from __future__ import annotations

from src.services.cronograma_validation_service import (
    ValidationStatus,
    explicar_cronogramas_no_listos,
)


def _estado(*, validado: bool, stale: bool = False, problemas=()) -> ValidationStatus:
    return ValidationStatus(
        validation=object() if validado else None,  # type: ignore[arg-type]
        stale=stale,
        problemas=list(problemas),
        listo_para_plan=validado and not stale and not problemas,
        badge="",
    )


def test_con_problemas_de_contenido_no_manda_a_validar():
    texto = explicar_cronogramas_no_listos(
        [_estado(validado=True, problemas=["29 materias faltantes"])]
    )
    assert "contenido" in texto
    assert "no lo arregla" in texto or "no los arregla" in texto
    assert "Validar" not in texto


def test_sin_validar_manda_a_validar():
    texto = explicar_cronogramas_no_listos([_estado(validado=False)])
    assert "Validar" in texto
    assert "contenido" not in texto


def test_con_cambios_posteriores_manda_a_validar():
    texto = explicar_cronogramas_no_listos([_estado(validado=True, stale=True)])
    assert "Validar" in texto


def test_mezcla_dice_las_dos_cosas():
    texto = explicar_cronogramas_no_listos([
        _estado(validado=True, problemas=["2 conflictos de horario"]),
        _estado(validado=False),
    ])
    assert "contenido" in texto
    assert "Validar" in texto
