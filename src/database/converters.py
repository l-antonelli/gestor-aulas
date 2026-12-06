"""
Converters between SQLModel (DB) and Pydantic (Domain) models.

This module provides bidirectional conversion functions to maintain
separation between persistence layer and domain logic.
"""

from typing import Union, overload

# Domain models
from src.domain.problem.aula import Aula
from src.domain.problem.sede import Sede
from src.domain.problem.materia import Materia
from src.domain.problem.comision import Comision
from src.domain.problem.horario import Horario
from src.domain.problem.carrera import Carrera

# DB models
from src.database.models import (
    AulaDB,
    SedeDB,
    MateriaDB,
    ComisionDB,
    HorarioDB,
    CarreraDB,
)

# Type aliases for clarity
DomainModel = Union[Aula, Sede, Materia, Comision, Horario, Carrera]
DBModel = Union[AulaDB, SedeDB, MateriaDB, ComisionDB, HorarioDB, CarreraDB]


# =============================================================================
# Domain -> DB Converters
# =============================================================================

@overload
def to_db(domain: Aula) -> AulaDB: ...
@overload
def to_db(domain: Sede) -> SedeDB: ...
@overload
def to_db(domain: Materia) -> MateriaDB: ...
@overload
def to_db(domain: Comision) -> ComisionDB: ...
@overload
def to_db(domain: Horario) -> HorarioDB: ...
@overload
def to_db(domain: Carrera) -> CarreraDB: ...

def to_db(domain: DomainModel) -> DBModel:
    """Convert a domain model to its DB equivalent."""

    if isinstance(domain, Aula):
        return AulaDB(
            id=domain.id,
            sede_id=domain.sede_id,
            codigo_aula=domain.codigo_aula,
            nombre=domain.nombre,
            capacidad=domain.capacidad,
            tipo=domain.tipo,
            descripcion=domain.descripcion,
        )

    if isinstance(domain, Sede):
        return SedeDB(id=domain.id, nombre=domain.nombre)

    if isinstance(domain, Materia):
        return MateriaDB(
            codigo=domain.codigo,
            nombre=domain.nombre,
            codigo_guarani=domain.codigo_guarani,
            cupo=domain.cupo,
            horas_semanales=domain.horas_semanales,
            horas_teoria=domain.horas_teoria,
            horas_laboratorio=domain.horas_laboratorio,
            periodo=domain.periodo,
            active=domain.active,
            virtual=domain.virtual,
            optativa=domain.optativa,
            dicta_recursado=domain.dicta_recursado,
        )

    if isinstance(domain, Comision):
        return ComisionDB(
            id=domain.id,
            materia_codigo=domain.materia_codigo,
            plan_cursada_id=domain.plan_cursada_id,
            comision_key=domain.comision_key,
            nombre=domain.nombre,
            numero=domain.numero,
            cupo=domain.cupo,
        )

    if isinstance(domain, Horario):
        return HorarioDB(
            id=domain.id,
            comision_id=domain.comision_id,
            codigo_materia=domain.codigo_materia,
            dia=domain.dia,
            hora_inicio=domain.hora_inicio,
            hora_fin=domain.hora_fin,
        )

    if isinstance(domain, Carrera):
        return CarreraDB(
            codigo=domain.codigo,
            nombre=domain.nombre,
            titulo_otorgado=domain.titulo_otorgado,
            duracion_anios=domain.duracion_anios,
            cantidad_materias=domain.cantidad_materias,
            dicta_recursado=domain.dicta_recursado,
        )

    raise TypeError(f"Unknown domain model type: {type(domain)}")


# =============================================================================
# DB -> Domain Converters
# =============================================================================

@overload
def to_domain(db: AulaDB) -> Aula: ...
@overload
def to_domain(db: SedeDB) -> Sede: ...
@overload
def to_domain(db: MateriaDB) -> Materia: ...
@overload
def to_domain(db: ComisionDB) -> Comision: ...
@overload
def to_domain(db: HorarioDB) -> Horario: ...
@overload
def to_domain(db: CarreraDB) -> Carrera: ...

def to_domain(db: DBModel) -> DomainModel:
    """Convert a DB model to its domain equivalent."""

    if isinstance(db, AulaDB):
        return Aula(
            id=db.id,
            sede_id=db.sede_id,
            codigo_aula=db.codigo_aula,
            nombre=db.nombre,
            capacidad=db.capacidad,
            tipo=db.tipo,
            descripcion=db.descripcion,
        )

    if isinstance(db, SedeDB):
        return Sede(id=db.id, nombre=db.nombre)

    if isinstance(db, MateriaDB):
        return Materia(
            codigo=db.codigo,
            nombre=db.nombre,
            codigo_guarani=db.codigo_guarani,
            cupo=db.cupo,
            horas_semanales=db.horas_semanales,
            horas_teoria=db.horas_teoria,
            horas_laboratorio=db.horas_laboratorio,
            periodo=db.periodo,
            active=db.active,
            virtual=db.virtual,
            optativa=db.optativa,
            dicta_recursado=db.dicta_recursado,
        )

    if isinstance(db, ComisionDB):
        return Comision(
            id=db.id,
            materia_codigo=db.materia_codigo,
            plan_cursada_id=db.plan_cursada_id,
            comision_key=db.comision_key or "",
            nombre=db.nombre,
            numero=db.numero,
            cupo=db.cupo,
        )

    if isinstance(db, HorarioDB):
        return Horario(
            id=db.id,
            comision_id=db.comision_id,
            codigo_materia=db.codigo_materia,
            dia=db.dia,
            hora_inicio=db.hora_inicio,
            hora_fin=db.hora_fin,
        )

    if isinstance(db, CarreraDB):
        return Carrera(
            codigo=db.codigo,
            nombre=db.nombre,
            titulo_otorgado=db.titulo_otorgado,
            duracion_anios=db.duracion_anios,
            cantidad_materias=db.cantidad_materias,
            dicta_recursado=db.dicta_recursado,
        )

    raise TypeError(f"Unknown DB model type: {type(db)}")


# =============================================================================
# Batch Converters (convenience functions)
# =============================================================================

def to_db_list(domains: list[DomainModel]) -> list[DBModel]:
    """Convert a list of domain models to DB models."""
    return [to_db(d) for d in domains]


def to_domain_list(dbs: list[DBModel]) -> list[DomainModel]:
    """Convert a list of DB models to domain models."""
    return [to_domain(d) for d in dbs]
