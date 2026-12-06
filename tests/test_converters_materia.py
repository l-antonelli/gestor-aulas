"""El conversor de Materia tiene que copiar TODOS los campos (D-035).

Antes `to_domain(MateriaDB)` y `to_db(Materia)` omitían `dicta_recursado`,
`horas_teoria` y `horas_laboratorio`: el formulario de Materias nunca
mostraba el Recursado guardado y guardar cualquier cambio lo borraba.
"""

from __future__ import annotations

from src.database.converters import to_db, to_domain
from src.database.models import MateriaDB
from src.domain.problem.materia import Materia

# Valores distintos de los de por defecto, para que un campo omitido se note.
FILA = dict(
    codigo="X1", nombre="Materia X", codigo_guarani="G-9", cupo=40,
    horas_semanales=6.5, horas_teoria=4.5, horas_laboratorio=2.0,
    periodo="anual", active=False, virtual=True, optativa=True,
    dicta_recursado=False,
)


def test_la_muestra_cubre_todos_los_campos_del_dominio():
    """Si se agrega un campo a Materia, este test obliga a sumarlo a FILA."""
    assert set(Materia.model_fields) <= set(FILA)


def test_to_domain_copia_todos_los_campos():
    dominio = to_domain(MateriaDB(**FILA))
    for campo in Materia.model_fields:
        assert getattr(dominio, campo) == FILA[campo], campo


def test_to_db_copia_todos_los_campos():
    fila = to_db(Materia(**FILA))
    for campo in Materia.model_fields:
        assert getattr(fila, campo) == FILA[campo], campo


def test_ida_y_vuelta_conserva_el_recursado_propio_en_sus_tres_estados():
    for valor in (None, True, False):
        fila = MateriaDB(**{**FILA, "dicta_recursado": valor})
        assert to_domain(fila).dicta_recursado is valor
        assert to_db(to_domain(fila)).dicta_recursado is valor


def test_el_servicio_lee_y_guarda_sin_perder_el_recursado_ni_las_horas():
    """Lo que hace el formulario de Materias: leer, editar un campo, guardar."""
    from sqlalchemy.pool import StaticPool
    from sqlmodel import Session, SQLModel, create_engine

    from src.services.crud_services import materia_service

    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        s.add(MateriaDB(**FILA))
        s.commit()
        leida = materia_service.get(s, "X1")
        assert leida.dicta_recursado is False
        assert (leida.horas_teoria, leida.horas_laboratorio) == (4.5, 2.0)
        materia_service.update(s, leida.model_copy(update={"nombre": "Otro nombre"}))
        s.expire_all()
        fila = s.get(MateriaDB, "X1")
        assert fila.nombre == "Otro nombre"
        assert fila.dicta_recursado is False
        assert (fila.horas_teoria, fila.horas_laboratorio) == (4.5, 2.0)
