"""Qué carreras dibuja la pestaña Dictados de Ciclos (R5-06, D-093/D-094).

Streamlit dibuja el contenido de un expander aunque esté cerrado: con 11
carreras y Comunes eran ≈940 selectores en cada cambio de ciclo. Ahora el
cuerpo de una carrera sólo se dibuja si la persona la eligió en "Carreras a
mostrar" (por defecto ninguna) o si tiene cambios sin guardar: si se dejara
de dibujar, Streamlit descartaría el valor de sus selectores y el cambio
se perdería en silencio.
"""
from __future__ import annotations

from typing import Iterable

COMUNES = "comunes"

# virtual_{ns}_{carrera}_{dictado_id}  ->  partes[1] = ns, partes[2] = carrera
# rec_mat_{ns}_{carrera}_{materia}     ->  partes[2] = ns, partes[3] = carrera
_PREFIJOS = {"virtual": 1, "rec_mat": 2}


def carreras_con_pendientes(claves: Iterable[str]) -> set[str]:
    """Carreras (o `COMUNES`) a las que pertenecen los selectores con cambios.

    Las claves son las de los selectores de Modalidad y de Recursado. Lo que
    se dibuja en Comunes cuenta como `COMUNES`, aunque su clave lleve el
    código de una de sus carreras.
    """
    resultado: set[str] = set()
    for clave in claves:
        for prefijo, i_ns in _PREFIJOS.items():
            if not clave.startswith(prefijo + "_"):
                continue
            partes = clave.split("_")
            if len(partes) <= i_ns + 1 or not partes[i_ns + 1]:
                break
            ns, carrera = partes[i_ns], partes[i_ns + 1]
            resultado.add(COMUNES if ns == "com" else carrera)
            break
    return resultado


def carreras_a_dibujar(
    elegidas: Iterable[str], con_pendientes: Iterable[str],
) -> set[str]:
    """Las elegidas por la persona más las que tienen cambios sin guardar."""
    return set(elegidas) | set(con_pendientes)


def agregar_elegida(elegidas: Iterable[str], codigo: str) -> list[str]:
    """Lista nueva con `codigo` agregado al final (sin repetirlo)."""
    lista = list(elegidas)
    if codigo not in lista:
        lista.append(codigo)
    return lista
