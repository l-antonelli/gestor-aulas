"""
Sistema de Asignación de Aulas - Main Streamlit App

Run with: streamlit run app/main.py
"""

from pathlib import Path
from textwrap import dedent

import streamlit as st
from src.database.connection import init_db

# Initialize database on first run
init_db()

st.set_page_config(
    page_title="Sistema de Asignación de Aulas",
    page_icon="🏫",
    layout="wide",
)


def inicio() -> None:
    """Portada: lo que se ve al abrir la aplicación."""

    st.title("🏫 Sistema de Asignación de Aulas")
    st.markdown("### FCEIA - Universidad Nacional de Rosario")

    st.divider()

    st.markdown(dedent("""
    ## Bienvenido

    Este sistema permite gestionar la asignación óptima de aulas para el dictado de clases.

    ### Módulos disponibles

    Usa el menú lateral para navegar entre las secciones:

    - **📚 Materias**: Gestión de asignaturas académicas y relación con carreras
    - **🏛️ Aulas**: Gestión de espacios físicos
    - **🎓 Carreras**: Carreras y planes de estudio
    - **📆 Ciclos**: Períodos lectivos y dictados
    - **📊 Cursada**: Planes de cursada (comisiones, horarios y asignación automática de aulas)
    - **📅 Cronogramas**: Cronogramas de horarios (templates que alimentan los planes)
    - **📈 Inscriptos**: Inscriptos históricos por materia (base del pronóstico de demanda)
    - **📜 Historial**: Registro de cambios en el catálogo

    ### Funcionalidades Destacadas

    - **Carga de horarios**: Importación desde archivo o entrada manual, con creación automática de comisiones
    - **Validación de cupo**: Al editar comisiones, se valida que la suma de cupos no exceda el cupo de la materia
    - **Planes de estudio**: Relación materia-carrera con año y cuatrimestre del plan

    ### Estado del Sistema
    """))

    # Show quick stats
    from src.database.connection import get_session
    from src.database.models import MateriaDB, AulaDB, HorarioDB
    from src.services.comision_service import contar_comisiones_de_planes
    from sqlmodel import select

    with next(get_session()) as session:
        n_materias = len(list(session.exec(select(MateriaDB)).all()))
        n_aulas = len(list(session.exec(select(AulaDB)).all()))
        n_comisiones = contar_comisiones_de_planes(session)
        n_horarios = len(list(session.exec(select(HorarioDB)).all()))

    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Materias", n_materias)
    col2.metric("Aulas", n_aulas)
    col3.metric(
        "Comisiones (en planes)",
        n_comisiones,
        help=(
            "Comisiones de todos los planes de cursada. No cuenta las "
            "plantillas que traen los cronogramas."
        ),
    )
    col4.metric("Horarios", n_horarios)


# Menú lateral: la portada se llama "Inicio" (con el archivo suelto, Streamlit
# la rotulaba "main") y las páginas siguen el orden de sus números.
_paginas = [st.Page(inicio, title="Inicio", icon="🏠", default=True)]
_paginas += [
    st.Page(f"pages/{ruta.name}")
    for ruta in sorted((Path(__file__).parent / "pages").glob("*.py"))
]
st.navigation(_paginas).run()
