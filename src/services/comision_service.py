"""Servicio de gestión de comisiones (``ComisionDB``).

Una ``ComisionDB`` representa una división de una materia para
distribuir alumnos. En este proyecto una comisión pertenece a:

- **Un cronograma** (``schedule_id`` seteado): comisión "template" que
  define atributos (nombre, cupo, carrera_asignada, descripción) para
  las entries de ese cronograma. Al generar un plan desde el
  cronograma, estas comisiones se **clonan** al plan (nuevos IDs)
  preservando atributos.
- **Un plan de cursada** (``plan_cursada_id`` seteado): entidad viva
  del plan. Los ``HorarioDB`` del plan apuntan aca.

El XOR "exactamente uno de los dos FKs seteado" no es un constraint de
DB (SQLite no soporta CHECK con OR facilmente); se valida al crear /
actualizar en este servicio.

El campo ``carrera_asignada`` sobreescribe la restriccion de sede del
LP (ver RF-LP-15).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Optional

from sqlmodel import Session, select

from src.database.models import (
    ComisionDB,
    HorarioDB,
    MateriaDB,
    ScheduleEntryDB,
)


# =============================================================================
# Errores tipados
# =============================================================================

@dataclass
class ValidationResult:
    """Resultado de una operación con validaciones."""
    ok: bool = True
    errores: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


# =============================================================================
# Creación
# =============================================================================

def _resolve_default_cupo(session: Session, materia_codigo: str) -> int:
    """Devuelve el cupo default de la materia, o 30 si no está definido."""
    mat = session.get(MateriaDB, materia_codigo)
    if mat is not None and mat.cupo:
        return int(mat.cupo)
    return 30


def _next_numero_libre(
    session: Session,
    materia_codigo: str,
    *,
    schedule_id: Optional[str] = None,
    plan_cursada_id: Optional[str] = None,
) -> int:
    """Devuelve el siguiente `numero` libre para una materia dentro
    de un scope (cronograma o plan)."""
    query = select(ComisionDB.numero).where(
        ComisionDB.materia_codigo == materia_codigo,
    )
    if schedule_id is not None:
        query = query.where(ComisionDB.schedule_id == schedule_id)
    elif plan_cursada_id is not None:
        query = query.where(ComisionDB.plan_cursada_id == plan_cursada_id)
    else:
        raise ValueError("Debe especificar schedule_id o plan_cursada_id.")
    usados = {int(n) for n in session.exec(query).all()}
    n = 1
    while n in usados:
        n += 1
    return n


def create_comision_for_schedule(
    session: Session,
    schedule_id: str,
    materia_codigo: str,
    *,
    nombre: str = "",
    numero: Optional[int] = None,
    cupo: Optional[int] = None,
    descripcion: str = "",
    carrera_asignada: Optional[str] = None,
    commit: bool = True,
) -> ComisionDB:
    """Crea una ``ComisionDB`` asociada a un cronograma.

    Si ``numero`` no se especifica, autoderiva el próximo libre para la
    materia en ese cronograma. Si ``cupo`` no se especifica, usa
    ``MateriaDB.cupo`` (o 30 como fallback).

    ``commit=False`` hace ``flush()`` en vez de ``commit()`` — lo usan
    los flujos que necesitan que varias creaciones queden en una única
    transacción (fix atomicidad 2026-09-23, auditoría H10: antes un
    fallo a mitad del loop del importer dejaba el shadow mutilado con
    comisiones huérfanas porque cada creación commiteaba el borrado
    previo).
    """
    if numero is None:
        numero = _next_numero_libre(
            session, materia_codigo, schedule_id=schedule_id,
        )
    if cupo is None:
        cupo = _resolve_default_cupo(session, materia_codigo)
    if not nombre:
        nombre = f"Comisión {numero}"

    com = ComisionDB(
        id=str(uuid.uuid4()),
        materia_codigo=materia_codigo,
        schedule_id=schedule_id,
        plan_cursada_id=None,
        comision_key=f"{materia_codigo}-{numero:03d}",
        nombre=nombre,
        numero=numero,
        cupo=cupo,
        descripcion=descripcion,
        coef_asignacion=1.0,
        carrera_asignada=carrera_asignada,
    )
    session.add(com)
    if commit:
        session.commit()
        session.refresh(com)
    else:
        session.flush()
    return com


def create_comision_for_plan(
    session: Session,
    plan_cursada_id: str,
    materia_codigo: str,
    *,
    nombre: str = "",
    numero: Optional[int] = None,
    cupo: Optional[int] = None,
    descripcion: str = "",
    carrera_asignada: Optional[str] = None,
    dictado_id: Optional[str] = None,
    coef_asignacion: float = 1.0,
) -> ComisionDB:
    """Crea una ``ComisionDB`` asociada a un plan de cursada."""
    if numero is None:
        numero = _next_numero_libre(
            session, materia_codigo, plan_cursada_id=plan_cursada_id,
        )
    if cupo is None:
        cupo = _resolve_default_cupo(session, materia_codigo)
    if not nombre:
        nombre = f"Comisión {numero}"

    com = ComisionDB(
        id=str(uuid.uuid4()),
        materia_codigo=materia_codigo,
        schedule_id=None,
        plan_cursada_id=plan_cursada_id,
        dictado_id=dictado_id,
        comision_key=f"{materia_codigo}-{numero:03d}",
        nombre=nombre,
        numero=numero,
        cupo=cupo,
        descripcion=descripcion,
        coef_asignacion=coef_asignacion,
        carrera_asignada=carrera_asignada,
    )
    session.add(com)
    session.commit()
    session.refresh(com)
    return com


def numeros_para_n_comisiones(existentes, n: int) -> list[int]:
    """Números de comisión que se ofrecen para una materia con ``n``
    comisiones: los que ya existen (la cátedra puede haber numerado 101 y
    102, o dejar un hueco) y, si faltan, los enteros libres más chicos desde
    1. Nunca oculta una comisión que existe. Hallazgo H4 de la auditoría: la
    cantidad no es el mayor código, así que 101 y 102 son 2 comisiones y no
    102."""
    numeros = sorted({int(x) for x in existentes if int(x) >= 1})
    candidato = 1
    while len(numeros) < max(n, 1):
        if candidato not in numeros:
            numeros.append(candidato)
        candidato += 1
    return sorted(numeros)


def _ajustar_pesos_a_uno(
    comisiones: list[ComisionDB], *, suma_objetivo: float = 1.0,
) -> None:
    """Escala ``coef_asignacion`` de ``comisiones`` para que sumen
    ``suma_objetivo``, conservando las proporciones que ya tenían (con los
    pesos por defecto, uniformes, siguen siendo uniformes). Si todos están en
    cero, reparte parejo. No hace commit: lo hace el llamador."""
    if not comisiones:
        return
    suma = sum(c.coef_asignacion for c in comisiones)
    for c in comisiones:
        c.coef_asignacion = (
            suma_objetivo * c.coef_asignacion / suma
            if suma > 0 else suma_objetivo / len(comisiones)
        )


def _comisiones_de_materia_en_plan(
    session: Session, plan_cursada_id: str, materia_codigo: str,
) -> list[ComisionDB]:
    return list(session.exec(
        select(ComisionDB)
        .where(ComisionDB.plan_cursada_id == plan_cursada_id)
        .where(ComisionDB.materia_codigo == materia_codigo)
    ).all())


def agregar_comision_a_plan(
    session: Session,
    plan_cursada_id: str,
    materia_codigo: str,
    *,
    numero: Optional[int] = None,
    nombre: Optional[str] = None,
    cupo: Optional[int] = None,
    commit: bool = True,
) -> ComisionDB:
    """Abre una comisión nueva en un plan **y deja los pesos de la materia
    sumando 1** (hallazgo H1 de la auditoría de comisiones).

    La comisión nueva pesa ``1/n`` (n = comisiones de la materia con la
    nueva) y las que ya había se escalan para completar ``1 - 1/n``
    conservando sus proporciones: con pesos por defecto queda uniforme y
    con pesos puestos a mano se respeta el reparto relativo. Sin esto, el
    asignador (demanda = pronóstico × peso) veía el doble de alumnos.

    ``numero`` por defecto es el mayor de la materia más uno; ``nombre``,
    ``Comision <número>`` (igual que las comisiones de un plan generado).
    ``commit=False`` sólo hace ``flush`` (para flujos con una transacción).
    """
    existentes = _comisiones_de_materia_en_plan(
        session, plan_cursada_id, materia_codigo,
    )
    if numero is None:
        numero = max((c.numero for c in existentes), default=0) + 1
    n_total = len(existentes) + 1
    peso_nueva = 1.0 / n_total
    _ajustar_pesos_a_uno(existentes, suma_objetivo=1.0 - peso_nueva)
    for c in existentes:
        session.add(c)

    com = ComisionDB(
        id=str(uuid.uuid4()),
        materia_codigo=materia_codigo,
        schedule_id=None,
        plan_cursada_id=plan_cursada_id,
        comision_key=f"{materia_codigo}-{numero:03d}",
        nombre=nombre or f"Comision {numero}",
        numero=numero,
        cupo=cupo if cupo is not None else _resolve_default_cupo(
            session, materia_codigo,
        ),
        descripcion="",
        coef_asignacion=peso_nueva,
    )
    session.add(com)
    if commit:
        session.commit()
        session.refresh(com)
    else:
        session.flush()
    return com


# =============================================================================
# Lectura
# =============================================================================

def list_comisiones_for_schedule_materia(
    session: Session,
    schedule_id: str,
    materia_codigo: str,
) -> list[ComisionDB]:
    """Comisiones de una materia en un cronograma, ordenadas por número."""
    return list(session.exec(
        select(ComisionDB)
        .where(ComisionDB.schedule_id == schedule_id)
        .where(ComisionDB.materia_codigo == materia_codigo)
        .order_by(ComisionDB.numero)  # type: ignore[arg-type]
    ).all())


def list_comisiones_for_schedule(
    session: Session, schedule_id: str,
) -> list[ComisionDB]:
    """Todas las comisiones de un cronograma."""
    return list(session.exec(
        select(ComisionDB)
        .where(ComisionDB.schedule_id == schedule_id)
        .order_by(ComisionDB.materia_codigo, ComisionDB.numero)  # type: ignore[arg-type]
    ).all())


def list_comisiones_for_plan_materia(
    session: Session, plan_cursada_id: str, materia_codigo: str,
) -> list[ComisionDB]:
    """Comisiones de una materia en un plan, ordenadas por número."""
    return list(session.exec(
        select(ComisionDB)
        .where(ComisionDB.plan_cursada_id == plan_cursada_id)
        .where(ComisionDB.materia_codigo == materia_codigo)
        .order_by(ComisionDB.numero)  # type: ignore[arg-type]
    ).all())


# =============================================================================
# Actualización
# =============================================================================

def update_comision(
    session: Session, comision_id: str, **campos,
) -> ComisionDB:
    """Actualiza campos de una comisión existente.

    Campos aceptados: ``nombre``, ``numero``, ``cupo``, ``descripcion``,
    ``carrera_asignada``, ``coef_asignacion``, ``dictado_id``.
    """
    com = session.get(ComisionDB, comision_id)
    if com is None:
        raise ValueError(f"Comisión '{comision_id}' no encontrada.")

    allowed = {
        "nombre", "numero", "cupo", "descripcion",
        "carrera_asignada", "coef_asignacion", "dictado_id",
    }
    for key, val in campos.items():
        if key not in allowed:
            raise ValueError(f"Campo '{key}' no permitido en update_comision")
        setattr(com, key, val)

    # Regenerar comision_key si cambia numero.
    if "numero" in campos:
        com.comision_key = f"{com.materia_codigo}-{com.numero:03d}"

    session.add(com)
    session.commit()
    session.refresh(com)
    return com


# =============================================================================
# Borrado (con guardas)
# =============================================================================

def delete_comision(
    session: Session, comision_id: str,
) -> ValidationResult:
    """Borra una comisión. Bloqueado si tiene entries u horarios
    asociados — el usuario debe reasignarlos primero.

    Si la comisión es de un plan, los pesos (``coef_asignacion``) de las
    que quedan en la materia se reescalan para sumar 1 (H1).
    """
    res = ValidationResult(ok=True)
    com = session.get(ComisionDB, comision_id)
    if com is None:
        res.ok = False
        res.errores.append(f"Comisión '{comision_id}' no encontrada.")
        return res

    n_entries = session.exec(
        select(ScheduleEntryDB.id).where(
            ScheduleEntryDB.comision_id == comision_id,
        )
    ).first()
    if n_entries:
        res.ok = False
        res.errores.append(
            "No se puede borrar: la comisión tiene entries asociadas "
            "en el cronograma. Reasignalos o borrá las entries primero."
        )
        return res

    n_horarios = session.exec(
        select(HorarioDB.id).where(HorarioDB.comision_id == comision_id)
    ).first()
    if n_horarios:
        res.ok = False
        res.errores.append(
            "No se puede borrar: la comisión tiene horarios asociados "
            "en el plan. Reasignalos o borrá los horarios primero."
        )
        return res

    plan_id, materia = com.plan_cursada_id, com.materia_codigo
    session.delete(com)
    session.flush()
    if plan_id is not None:
        # H1: cerrar una comisión del plan no puede dejar la demanda de la
        # materia partida; las que quedan vuelven a sumar 1.
        restantes = _comisiones_de_materia_en_plan(session, plan_id, materia)
        _ajustar_pesos_a_uno(restantes)
        for c in restantes:
            session.add(c)
    session.commit()
    return res


# =============================================================================
# Clonado cronograma -> plan
# =============================================================================

def clone_comisiones_for_plan(
    session: Session,
    schedule_id: str,
    plan_cursada_id: str,
    *,
    solo_materias: Optional[set[str]] = None,
) -> dict[str, str]:
    """Clona todas las comisiones "template" de un cronograma como
    comisiones del plan (nuevos IDs, ``plan_cursada_id`` seteado,
    ``schedule_id=None``).

    Devuelve el mapa ``{comision_id_original: comision_id_clon}`` para
    que el caller pueda reasignar entries/horarios.

    Si ``solo_materias`` se especifica, sólo clona comisiones de esas
    materias.
    """
    origen = list_comisiones_for_schedule(session, schedule_id)
    if solo_materias is not None:
        origen = [c for c in origen if c.materia_codigo in solo_materias]

    mapa: dict[str, str] = {}
    for c in origen:
        clon = ComisionDB(
            id=str(uuid.uuid4()),
            materia_codigo=c.materia_codigo,
            plan_cursada_id=plan_cursada_id,
            schedule_id=None,
            dictado_id=c.dictado_id,
            comision_key=c.comision_key,
            nombre=c.nombre,
            numero=c.numero,
            cupo=c.cupo,
            descripcion=c.descripcion,
            coef_asignacion=c.coef_asignacion,
            carrera_asignada=c.carrera_asignada,
        )
        session.add(clon)
        mapa[c.id] = clon.id
    session.commit()
    return mapa


# =============================================================================
# Helper: obtener o crear una comisión "por número" (compat con flujos
# viejos donde el usuario ingresa un int).
# =============================================================================

def get_or_create_comision_by_numero(
    session: Session,
    materia_codigo: str,
    numero: int,
    *,
    schedule_id: Optional[str] = None,
    plan_cursada_id: Optional[str] = None,
) -> ComisionDB:
    """Busca una comisión con ese ``numero`` en el scope
    (cronograma o plan) y la crea con defaults si no existe.

    Sirve para flujos legacy y para autoderivación en preview.
    """
    query = select(ComisionDB).where(
        ComisionDB.materia_codigo == materia_codigo,
    ).where(ComisionDB.numero == numero)
    if schedule_id is not None:
        query = query.where(ComisionDB.schedule_id == schedule_id)
    elif plan_cursada_id is not None:
        query = query.where(ComisionDB.plan_cursada_id == plan_cursada_id)
    else:
        raise ValueError("Debe especificar schedule_id o plan_cursada_id.")
    existente = session.exec(query).first()
    if existente is not None:
        return existente

    if schedule_id is not None:
        return create_comision_for_schedule(
            session, schedule_id, materia_codigo, numero=numero,
        )
    assert plan_cursada_id is not None
    return create_comision_for_plan(
        session, plan_cursada_id, materia_codigo, numero=numero,
    )
