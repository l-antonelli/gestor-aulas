"""Arma una ``ComisionDB`` de plan para los tests, con el peso que se quiera y
sin renormalizar (el código de la app usa ``agregar_comision_a_plan``)."""
import uuid
from typing import Optional

from sqlmodel import Session

from src.database.models import ComisionDB
from src.services.comision_service import _next_numero_libre, _resolve_default_cupo


def crear_comision_de_plan(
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
    if numero is None:
        numero = _next_numero_libre(
            session, materia_codigo, plan_cursada_id=plan_cursada_id,
        )
    com = ComisionDB(
        id=str(uuid.uuid4()),
        materia_codigo=materia_codigo,
        schedule_id=None,
        plan_cursada_id=plan_cursada_id,
        dictado_id=dictado_id,
        comision_key=f"{materia_codigo}-{numero:03d}",
        nombre=nombre or f"Comisión {numero}",
        numero=numero,
        cupo=cupo if cupo is not None else _resolve_default_cupo(session, materia_codigo),
        descripcion=descripcion,
        coef_asignacion=coef_asignacion,
        carrera_asignada=carrera_asignada,
    )
    session.add(com)
    session.commit()
    session.refresh(com)
    return com
