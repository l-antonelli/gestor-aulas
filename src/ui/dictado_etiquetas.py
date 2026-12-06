"""Etiquetas y excepciones de cada entrada (dictado o falta de dictado) en Ciclos.

Una *excepción* 🔶 es algo del ciclo que se aparta del catálogo: un dictado
que existe aunque Recursado dice que la materia no se dicta en este
cuatrimestre, o una modalidad (virtual/presencial) distinta a la de la
materia.
"""

from __future__ import annotations

from typing import Optional

REC_OPCIONES = ["Como la carrera", "Sí", "No"]
VIRT_OPCIONES = ["Como la materia", "Virtual", "Presencial"]

EXCEPCION_RECURSADO = (
    "existe aunque, según Recursado, la materia no se dicta en este "
    "cuatrimestre."
)


def etiqueta_excepciones(n: int) -> str:
    """"🔶 1 excepción" / "🔶 N excepciones" (concuerda en número)."""
    return f"🔶 {n} excepción" if n == 1 else f"🔶 {n} excepciones"


def rec_label(valor: Optional[bool]) -> str:
    """Recursado de la materia (`MateriaDB.dicta_recursado`) -> opción del selector."""
    return REC_OPCIONES[0] if valor is None else ("Sí" if valor else "No")


def rec_valor(label: str) -> Optional[bool]:
    """Opción del selector de Recursado -> valor de `MateriaDB.dicta_recursado`."""
    return None if label == REC_OPCIONES[0] else label == "Sí"


def virt_label(valor: Optional[bool]) -> str:
    """Modalidad del dictado (`DictadoDB.virtual`) -> opción del selector."""
    return VIRT_OPCIONES[0] if valor is None else ("Virtual" if valor else "Presencial")


def virt_valor(label: str) -> Optional[bool]:
    """Opción del selector de modalidad -> valor de `DictadoDB.virtual`."""
    return None if label == VIRT_OPCIONES[0] else label == "Virtual"


def excepcion_modalidad(
    dictado_virtual: Optional[bool], materia_virtual: bool,
) -> Optional[str]:
    """Texto de la excepción si el dictado fuerza una modalidad distinta a la de la materia."""
    if dictado_virtual is None or dictado_virtual == bool(materia_virtual):
        return None
    if dictado_virtual:
        return "este ciclo se dicta sólo virtual (la materia es presencial)."
    return "este ciclo se dicta sólo presencial (la materia es virtual)."


def es_virtual(dictado_virtual: Optional[bool], materia_virtual: bool) -> bool:
    """Modalidad efectiva en el ciclo: la del dictado y, si hereda (None), la de la materia."""
    return bool(materia_virtual if dictado_virtual is None else dictado_virtual)


def etiqueta_virtuales(n: int) -> str:
    """"🌐 1 virtual" / "🌐 N virtuales" (concuerda en número)."""
    return f"🌐 {n} virtual" if n == 1 else f"🌐 {n} virtuales"


def resumen_expander(n_con: int, n_sin: int, n_virt: int, n_exc: int) -> str:
    """Resumen del título de un expander (carrera o Comunes), sin contadores en 0.

    `n_con`: dictados · `n_sin`: materias sin dictado · `n_virt`: dictados
    virtuales · `n_exc`: dictados con alguna excepción 🔶."""
    partes = []
    if n_con:
        partes.append(f"🟢 {n_con} dictado" + ("" if n_con == 1 else "s"))
    if n_sin:
        partes.append(f"🔘 {n_sin} sin dictado")
    if n_virt:
        partes.append(etiqueta_virtuales(n_virt))
    if n_exc:
        partes.append(etiqueta_excepciones(n_exc))
    return " · ".join(partes) or "sin materias"


def estado_resumen(
    tiene_dictado: bool, *, exc_recursado: bool, exc_modalidad: bool,
    virtual: bool = False,
) -> str:
    """Estado resumido que va arriba a la derecha de cada entrada.

    `virtual`: la modalidad efectiva del dictado en el ciclo es virtual (sólo
    se muestra si hay dictado)."""
    base = "🟢 Con dictado" if tiene_dictado else "🔘 Sin dictado"
    if tiene_dictado and virtual:
        base += " · 🌐 virtual"
    if exc_recursado and exc_modalidad:
        return f"{base} · 🔶 Excepción de Recursado y de modalidad"
    if exc_recursado:
        return f"{base} · 🔶 Excepción de Recursado"
    if exc_modalidad:
        return f"{base} · 🔶 Modalidad distinta a la materia"
    return base
