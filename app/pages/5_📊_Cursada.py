"""Gestion de Planes de Cursada - Hub central de planificacion.

Flujo: Cronograma (schedule) → Validar cobertura → Generar Plan → Clases
"""

import streamlit as st
from datetime import timedelta
from sqlmodel import select, func, col
from src.database.connection import get_session, init_db
from src.database.models import (
    PlanificacionCursadaDB, ComisionDB, HorarioDB, ClaseDB, MateriaDB,
    CicloPlanVersionDB, PlanCarreraVersionDB, PlanEstudioDB,
    CarreraDB, ConfiguracionHoraria,
)
from src.database.crud import ciclo_crud, get_or_create_config, update_config
from src.services.plan_generation_service import (
    generate_plan_from_preview,
    preview_plan_from_schedule,
    generate_time_slots,
)

init_db()


def _fmt_hours(h: float) -> str:
    """Format hours: '18h' if integer, '17.5h' otherwise."""
    return f"{h:g}h"


def _parse_minutes(val) -> int | None:
    """Parse a time value to total minutes. Handles time objects and 'HH:MM' strings."""
    if hasattr(val, "hour"):
        return val.hour * 60 + val.minute
    if isinstance(val, str) and ":" in val:
        parts = val.split(":")
        try:
            return int(parts[0]) * 60 + int(parts[1])
        except ValueError:
            return None
    return None


def _time_str(val) -> str:
    """Convert a time value to 'HH:MM' string."""
    if hasattr(val, "strftime"):
        return val.strftime("%H:%M")
    if isinstance(val, str):
        return val[:5]
    return str(val)


st.set_page_config(page_title="Cursada", page_icon="📊", layout="wide")
st.title("📊 Cursada")

# =============================================================================
# Selector global de ciclo + plan en sidebar. Ver `src/ui/planes_sidebar.py`.
# Todas las pestañas leen del ``sel_ciclo`` y ``sel_plan`` de acá.
# =============================================================================
from src.ui.planes_sidebar import render_ciclo_plan_sidebar

with next(get_session()) as session:
    sel_ciclo, sel_plan = render_ciclo_plan_sidebar(session)

if sel_ciclo is None:
    st.info(
        "Seleccioná un **ciclo activo** en el panel lateral para "
        "empezar. Si no hay ciclos, creá uno desde la página de "
        "Ciclos."
    )
    st.stop()

# Cargamos la lista completa de ciclos para las pestañas que la usan
# (por ejemplo, el wizard puede necesitar cambiar de ciclo).
with next(get_session()) as session:
    ciclos = ciclo_crud.get_all(session, limit=100)
ciclo_ids = [c.id for c in ciclos]
ciclos_map = {c.id: c for c in ciclos}

# Pestañas condicionales: Detalle/Grilla/Aulas sólo aparecen cuando
# hay un plan activo. Sin plan, mostramos únicamente las que operan
# a nivel ciclo (Planes del ciclo, Configuración).
if sel_plan is None:
    tab_planes, tab_config = st.tabs([
        "📋 Planes del ciclo",
        "⚙️ Configuración",
    ])
    tab_detalle = None
    tab_grilla = None
    tab_aulas = None
else:
    (
        tab_planes, tab_detalle, tab_grilla, tab_aulas, tab_config,
    ) = st.tabs([
        "📋 Planes del ciclo",
        "🔍 Detalle del Plan",
        "📋 Horarios", "🏛️ Aulas", "⚙️ Configuración",
    ])


# =============================================================================
# Helper: faltantes por carrera (legacy, ya no usado en esta pagina)
# =============================================================================
def _get_faltantes_por_carrera(
    session, ciclo_id: str, materias_en_schedule: set[str],
) -> list[dict]:
    """Return enriched faltantes grouped by carrera with plan info and reasons.

    NOTA: La fuente de verdad para faltantes ahora es
    `src/services/cronograma_validation_service.py::_get_faltantes_por_carrera`,
    que toma como base los dictados del ciclo (semántica nueva:
    existencia = activación). Este helper queda sin uso acá (la
    pestaña Validación se movió a Cronogramas) pero se deja por si
    algún consumidor externo lo importaba.
    """
    ciclo = ciclo_crud.get(session, ciclo_id)
    if not ciclo:
        return []
    cuatri_ciclo = f"{ciclo.numero}C"  # "1C" or "2C"

    # Get plan versions linked to this ciclo
    cpv_rows = session.exec(
        select(CicloPlanVersionDB).where(CicloPlanVersionDB.ciclo_id == ciclo_id)
    ).all()

    result = []
    for cpv in cpv_rows:
        pv = session.get(PlanCarreraVersionDB, cpv.plan_version_id)
        if not pv:
            continue
        carrera = session.get(CarreraDB, pv.carrera_codigo)
        if not carrera:
            continue

        # Get all plan_estudio entries for this plan version
        pe_rows = session.exec(
            select(PlanEstudioDB)
            .where(PlanEstudioDB.plan_version_id == pv.id)
            .order_by(PlanEstudioDB.anio_plan, PlanEstudioDB.cuatrimestre_plan)
        ).all()

        # Filter to missing materias only
        faltantes_pe = [
            pe for pe in pe_rows
            if pe.materia_codigo not in materias_en_schedule
        ]
        if not faltantes_pe:
            continue

        # Batch load materia info
        falt_codigos = list({pe.materia_codigo for pe in faltantes_pe})
        mats_db = session.exec(
            select(MateriaDB).where(col(MateriaDB.codigo).in_(falt_codigos))
        ).all()
        mat_map = {m.codigo: m for m in mats_db}

        materias_faltantes = []
        for pe in faltantes_pe:
            mat = mat_map.get(pe.materia_codigo)
            if not mat:
                continue

            cuatri = pe.cuatrimestre_plan
            if cuatri and cuatri == cuatri_ciclo:
                razon = f"Materia del {cuatri_ciclo}, sin horarios"
            elif cuatri and cuatri.lower() == "anual":
                razon = "Materia anual, se espera en ambos cuatrimestres"
            elif cuatri:
                if carrera.dicta_recursado:
                    razon = f"Es de {cuatri}, incluida por recursado"
                else:
                    razon = f"Es de {cuatri} (carrera no dicta recursado)"
            else:
                razon = "Sin cuatrimestre asignado en el plan"

            materias_faltantes.append({
                "codigo": mat.codigo,
                "nombre": mat.nombre,
                "anio_plan": pe.anio_plan,
                "cuatrimestre_plan": pe.cuatrimestre_plan,
                "optativa": pe.optativa,
                "periodo": mat.periodo,
                "horas_semanales": mat.horas_semanales,
                "virtual": mat.virtual,
                "razon": razon,
            })

        if materias_faltantes:
            result.append({
                "carrera_codigo": carrera.codigo,
                "carrera_nombre": carrera.nombre,
                "plan_version_nombre": pv.nombre,
                "dicta_recursado": carrera.dicta_recursado,
                "materias": materias_faltantes,
            })

    result.sort(key=lambda x: x["carrera_codigo"])
    return result



# =============================================================================
# Helper: render del editor de Plan (reutilizable desde Detalle y desde wizard)
# =============================================================================
def _render_plan_editor(
    sel_plan_id: str, planes_detalle: list, key_ns: str = "detalle",
) -> None:
    """Renderiza el editor del plan: metadata, estadisticas y panel de
    validacion unificado.

    El panel de validacion (`render_validation(source='plan', ...)`)
    incluye cobertura, conflictos de horarios, particion teoria/lab,
    detalle por carrera, detalle por materia con editor inline
    (comisiones, horarios, coef, forecast) y vista calendario.

    Reutilizable desde el tab Detalle (con selector externo) y desde el
    paso 2 del wizard de Generar Plan (con plan_id ya conocido).

    Args:
        sel_plan_id: id del plan a editar.
        planes_detalle: lista de PlanificacionCursadaDB que contiene al
            menos el plan en cuestion (se busca por id).
        key_ns: namespace para las keys de session_state que NO incluyen
            el plan_id. Default "detalle"; el wizard pasa "wizard" para
            evitar colisiones si ambas pestañas se renderean en el mismo run.
    """
    sel_plan = next(p for p in planes_detalle if p.id == sel_plan_id)
    sel_ciclo_detalle = sel_plan.ciclo_id

    # --- Cabecera identificatoria ---
    # La metadata (nombre, descripción, método de forecast) se edita
    # inline desde la lista de **📋 Planes del ciclo**. Acá sólo la
    # mostramos como referencia.
    st.markdown(f"#### {sel_plan.nombre}")
    if sel_plan.descripcion:
        st.caption(sel_plan.descripcion)
    st.caption(
        "Para renombrar, cambiar descripción o método de forecast "
        "por defecto, andá a **📋 Planes del ciclo → ✏️ Editar "
        "metadata**."
    )

    st.divider()

    # --- Statistics panel ---
    st.markdown("#### Estadísticas")
    with next(get_session()) as session:
        n_materias = session.exec(
            select(func.count(func.distinct(ComisionDB.materia_codigo)))
            .where(ComisionDB.plan_cursada_id == sel_plan_id)
        ).one()
        n_comisiones = session.exec(
            select(func.count(ComisionDB.id))
            .where(ComisionDB.plan_cursada_id == sel_plan_id)
        ).one()
        n_horarios = session.exec(
            select(func.count(HorarioDB.id))
            .join(ComisionDB, HorarioDB.comision_id == ComisionDB.id)
            .where(ComisionDB.plan_cursada_id == sel_plan_id)
        ).one()
        n_horarios_con_aula = session.exec(
            select(func.count(HorarioDB.id))
            .join(ComisionDB, HorarioDB.comision_id == ComisionDB.id)
            .where(ComisionDB.plan_cursada_id == sel_plan_id)
            .where(HorarioDB.aula_id.is_not(None))  # type: ignore[union-attr]
        ).one()

    s1, s2, s3, s4 = st.columns(4)
    s1.metric("Materias", n_materias)
    s2.metric("Comisiones", n_comisiones)
    s3.metric("Horarios", n_horarios)
    s4.metric("Horarios con aula", n_horarios_con_aula)

    st.divider()

    # --- Panel de calidad del resultado (Fase 6) ---
    _render_panel_calidad(sel_plan_id, key_ns=f"calidad_{key_ns}_{sel_plan_id}")

    st.divider()

    # --- Acciones del plan ---
    _render_acciones_del_plan(
        sel_plan_id, key_ns=f"plan_acciones_{key_ns}_{sel_plan_id}",
    )

    st.divider()

    # --- Validations panel ---
    st.markdown("#### Validaciones")
    from src.ui.validation_ui import render_validation
    render_validation(
        source="plan",
        plan_id=sel_plan_id,
        key_ns=f"plan_val_{key_ns}_{sel_plan_id}",
    )


def _render_panel_calidad(plan_id: str, key_ns: str) -> None:
    """Panel 📊 Calidad del resultado (Fase 6).

    Muestra en 4 tarjetas las métricas más importantes y expanders
    con el detalle. Todo se computa contra el estado actual del plan
    (`HorarioDB.aula_id` + forecast).
    """
    from src.services.metricas_calidad_service import (
        compute_metricas_calidad,
    )

    st.markdown("#### 📊 Calidad del resultado")
    st.caption(
        "Panel para evaluar de un vistazo cómo está de bien resuelto "
        "el plan: cuántos horarios recibieron aula, cuántos quedaron "
        "apretados o con espacio de sobra, cuántas aulas del catálogo "
        "quedaron ociosas, y qué pasó en la última corrida del "
        "asignador."
    )

    with next(get_session()) as session:
        m = compute_metricas_calidad(session, plan_id)

    # --- Fila 1: cobertura ---
    with st.container(border=True):
        st.markdown("**🎯 Cobertura**")
        c1, c2, c3, c4 = st.columns(4)
        c1.metric(
            "Asignados",
            f"{m.cobertura.n_horarios_asignados}/{m.cobertura.n_horarios_total}",
            help=(
                "Horarios activos del plan que tienen aula asignada. "
                "Idealmente coincide con el total."
            ),
        )
        c2.metric(
            "Sin aula",
            m.cobertura.n_horarios_sin_aula,
            help=(
                "Horarios que no tienen aula. Correr el asignador o "
                "asignar a mano desde el panel de aulas."
            ),
        )
        c3.metric(
            "En sede preferida",
            m.cobertura.n_horarios_en_sede_preferida,
            help=(
                "Horarios que cayeron en la sede preferida de la "
                "materia: la de su laboratorio o, si no tiene, la "
                "primera sede de su grupo. Cuanto más alto, mejor."
            ),
        )
        c4.metric(
            "En sede alternativa",
            m.cobertura.n_horarios_en_sede_alternativa,
            help=(
                "Horarios que cayeron en una sede admisible pero no "
                "preferida — típicamente porque la preferida se "
                "saturó. Se pueden ver los detalles en el mapa de "
                "saturación (vista Preferida vs. Máxima)."
            ),
        )
        if m.cobertura.n_horarios_sin_sede_preferida > 0:
            st.caption(
                f"ℹ️ {m.cobertura.n_horarios_sin_sede_preferida} "
                "horario(s) no tienen sede preferida: su grupo no declara "
                "sedes (lista de sedes vacía) y la materia no tiene "
                "laboratorio que la fije."
            )

    # --- Fila 2: sobre/sub ocupación ---
    with st.container(border=True):
        st.markdown("**⚖️ Ajuste al forecast de inscriptos**")
        c1, c2, c3, c4 = st.columns(4)
        c1.metric(
            "Sobreocupados",
            m.ocupacion.n_sobreocupados,
            help=(
                "Cantidad de horarios donde los inscriptos "
                "esperados superan la capacidad del aula. Idealmente 0."
            ),
        )
        c2.metric(
            "Sobrecupo total",
            f"{m.ocupacion.sobrecupo_total_asientos} asientos",
            help=(
                "Sumatoria de asientos faltantes a lo largo de todos "
                "los horarios sobreocupados. Alumnos que no entran "
                "si se cumple el forecast."
            ),
        )
        c3.metric(
            "Subutilizados",
            m.ocupacion.n_subutilizados,
            help=(
                "Horarios donde el aula es notablemente más grande "
                "que los inscriptos esperados, con la tolerancia de "
                "sub-utilización de la última corrida (sin corridas, la "
                "de fábrica: 35 %)."
            ),
        )
        c4.metric(
            "Subutilización total",
            f"{m.ocupacion.subutilizacion_total_asientos} asientos",
            help=(
                "Sumatoria de asientos ociosos a lo largo de todos "
                "los horarios subutilizados."
            ),
        )
        c1b, c2b, c3b = st.columns(3)
        c1b.metric(
            "Ratio promedio",
            f"{m.ocupacion.ratio_promedio:.0%}",
            help=(
                "Promedio de `inscriptos / capacidad` sobre todos "
                "los horarios asignados. Un valor cerca de 90% "
                "indica un buen aprovechamiento."
            ),
        )
        c2b.metric(
            "Mediana (P50)",
            f"{m.ocupacion.ratio_p50:.0%}",
            help=(
                "La mitad de los horarios tiene un ratio de "
                "ocupación menor a este valor."
            ),
        )
        c3b.metric(
            "P90",
            f"{m.ocupacion.ratio_p90:.0%}",
            help=(
                "El 90% de los horarios tiene un ratio menor a "
                "este valor. Sirve para detectar apretados."
            ),
        )
        if m.ocupacion.peor_sobreocupado:
            p = m.ocupacion.peor_sobreocupado
            with st.expander(
                f"🔴 Peor sobreocupación: {p['materia_nombre']} "
                f"({p['faltantes']} alumnos afuera)"
            ):
                st.markdown(
                    f"- **Materia**: {p['materia']} — {p['materia_nombre']}\n"
                    f"- **Comisión**: {p['comision']}\n"
                    f"- **Día/Hora**: {p['dia']} {p['hora_inicio']}–{p['hora_fin']}\n"
                    f"- **Aula**: {p['aula']} (capacidad {p['capacidad']})\n"
                    f"- **Inscriptos esperados**: {p['inscriptos_esperados']}\n"
                    f"- **Alumnos sin lugar**: {p['faltantes']}"
                )
        if m.ocupacion.peor_subutilizado:
            p = m.ocupacion.peor_subutilizado
            with st.expander(
                f"🔵 Peor subutilización: {p['materia_nombre']} "
                f"({p['ociosos']} asientos ociosos)"
            ):
                st.markdown(
                    f"- **Materia**: {p['materia']} — {p['materia_nombre']}\n"
                    f"- **Comisión**: {p['comision']}\n"
                    f"- **Día/Hora**: {p['dia']} {p['hora_inicio']}–{p['hora_fin']}\n"
                    f"- **Aula**: {p['aula']} (capacidad {p['capacidad']})\n"
                    f"- **Inscriptos esperados**: {p['inscriptos_esperados']}\n"
                    f"- **Asientos ociosos**: {p['ociosos']}"
                )

    # --- Fila 3: distribución de aulas ---
    with st.container(border=True):
        st.markdown("**🏛️ Uso del catálogo de aulas**")
        c1, c2, c3 = st.columns(3)
        c1.metric(
            "Aulas usadas",
            f"{m.aulas.n_aulas_usadas}/{m.aulas.n_aulas_catalogo}",
            help=(
                "Aulas del catálogo que tienen al menos un horario "
                "asignado. Las restantes están ociosas."
            ),
        )
        c2.metric(
            "Aulas ociosas",
            m.aulas.n_aulas_ociosas,
            help=(
                "Aulas del catálogo sin horarios asignados en este "
                "plan. Podrías reasignar horarios sobreocupados "
                "hacia estas aulas, o descartarlas del catálogo."
            ),
        )
        c3.metric(
            "Con carga alta",
            m.aulas.n_aulas_carga_alta,
            help=(
                "Aulas cuyo uso es notablemente mayor al promedio. "
                "Aporta para detectar aulas 'sobrecalentadas'."
            ),
        )
        if m.aulas.concentracion_por_sede:
            with st.expander(
                f"Concentración por sede ({len(m.aulas.concentracion_por_sede)} sedes)"
            ):
                import pandas as pd
                df = pd.DataFrame(m.aulas.concentracion_por_sede)
                df["porcentaje"] = df["porcentaje"].apply(
                    lambda x: f"{x:.1f}%"
                )
                st.dataframe(
                    df[["sede_nombre", "n_horarios", "porcentaje"]].rename(
                        columns={
                            "sede_nombre": "Sede",
                            "n_horarios": "Horarios asignados",
                            "porcentaje": "% del total",
                        }
                    ),
                    hide_index=True, use_container_width=True,
                )
        if m.aulas.aulas_ociosas:
            with st.expander(
                f"Aulas ociosas ({len(m.aulas.aulas_ociosas)})"
            ):
                import pandas as pd
                st.dataframe(
                    pd.DataFrame(m.aulas.aulas_ociosas).rename(
                        columns={
                            "aula_nombre": "Aula",
                            "sede": "Sede",
                            "tipo": "Tipo",
                            "capacidad": "Cap.",
                        }
                    )[["Aula", "Sede", "Tipo", "Cap."]],
                    hide_index=True, use_container_width=True,
                )

    # --- Fila 4: LP + traslados ---
    with st.container(border=True):
        st.markdown("**🧮 Estado del asignador y traslados intersede**")
        c1, c2, c3, c4 = st.columns(4)
        if m.lp.fecha_ultima_corrida:
            c1.metric(
                "Última corrida",
                m.lp.fecha_ultima_corrida,
                help=(
                    f"Estado: {m.lp.status_ultima_corrida}. Refleja "
                    "cuándo se corrió el asignador por última vez."
                ),
            )
        else:
            c1.metric("Última corrida", "—", help="Todavía no corriste el asignador.")
        c2.metric(
            "Valor del objetivo",
            (
                f"{m.lp.objetivo:.1f}"
                if m.lp.objetivo is not None else "—"
            ),
            help=(
                "Valor de la función objetivo (menor es mejor). "
                "Sirve para comparar corridas con configuraciones "
                "distintas: si bajás λ_sede_pref y el objetivo se "
                "mantiene, la corrida fue más flexible."
            ),
        )
        c3.metric(
            "Tiempo del solve",
            (
                f"{m.lp.tiempo_solve_segundos:.1f}s"
                if m.lp.tiempo_solve_segundos is not None else "—"
            ),
            help=(
                "Segundos que tardó CBC en resolver la última "
                "corrida. Útil para calibrar el timeout."
            ),
        )
        c4.metric(
            "Traslados intersede",
            m.lp.n_comisiones_con_traslado_intersede,
            help=(
                "Cantidad de comisiones que tienen al menos un par "
                "de horarios contiguos en sedes distintas con gap "
                "menor al margen configurado. Idealmente 0 (o el "
                "margen configurado es demasiado bajo)."
            ),
        )
        if m.lp.detalle_traslados:
            with st.expander(
                f"Detalle de traslados intersede ({len(m.lp.detalle_traslados)})"
            ):
                import pandas as pd
                st.dataframe(
                    pd.DataFrame(m.lp.detalle_traslados).rename(
                        columns={
                            "comision": "Comisión",
                            "materia": "Materia",
                            "dia": "Día",
                            "hora_fin_1": "Fin 1",
                            "hora_inicio_2": "Inicio 2",
                            "gap_minutos": "Gap (min)",
                            "sede_1": "Sede 1",
                            "sede_2": "Sede 2",
                            "aula_1": "Aula 1",
                            "aula_2": "Aula 2",
                        }
                    ),
                    hide_index=True, use_container_width=True,
                )


def _render_acciones_del_plan(
    plan_id: str, key_ns: str,
) -> None:
    """Panel '🔧 Acciones del plan': agrupa botones que disparan
    operaciones derivadas sobre el plan (auto-completar tipos, etc.).

    Abre su propia ``session`` para preview y para apply (no reusa la
    del scope envolvente, que ya está cerrada en este punto del render).
    """
    # Forzar reload del módulo de acciones para que cualquier cambio en
    # el service sea efectivo sin reiniciar streamlit (Python cachea
    # módulos en sys.modules; los imports normales devuelven el objeto
    # viejo).
    import importlib
    import src.services.plan_actions_service as _pas_module
    _pas_module = importlib.reload(_pas_module)
    aplicar_auto_completar_tipos = _pas_module.aplicar_auto_completar_tipos
    preview_auto_completar_tipos = _pas_module.preview_auto_completar_tipos
    st.markdown("#### 🔧 Acciones del plan")

    with st.expander("✏️ Auto-completar tipo de horarios por materia", expanded=False):
        st.caption(
            "Cuando una materia declara sólo horas de teoría (o sólo "
            "de laboratorio), el tipo de cada horario queda "
            "determinado de antemano. Esta acción guarda ese tipo "
            "directamente en cada horario para que las vistas y la "
            "asignación de aulas no lo tengan que deducir cada vez. "
            "Sólo afecta horarios con tipo todavía sin determinar."
        )

        # Mostrar cualquier resultado/error de la última corrida.
        result_key = f"{key_ns}_autotipos_lastresult"
        last_result = st.session_state.pop(result_key, None)
        if last_result:
            kind, msg = last_result
            if kind == "ok":
                st.success(msg)
            elif kind == "info":
                st.info(msg)
            else:
                st.error(msg)

        # Preview "live": en cada render mostramos qué pasaría si se
        # corre la acción. No requiere botón previo. Si total=0
        # informamos. Si total>0 mostramos un botón único para aplicar.
        with next(get_session()) as _ps:
            preview = preview_auto_completar_tipos(_ps, plan_id)

        if preview.total == 0:
            if preview.materias_sin_horas or preview.materias_mixtas:
                _parts = []
                if preview.materias_mixtas:
                    _parts.append(
                        f"{len(preview.materias_mixtas)} materia(s) "
                        "con teoría y laboratorio (el tipo lo decide "
                        "la asignación automática)"
                    )
                if preview.materias_sin_horas:
                    _parts.append(
                        f"{len(preview.materias_sin_horas)} materia(s) "
                        "sin horas declaradas"
                    )
                st.info(
                    "No hay nada para auto-completar. "
                    + " · ".join(_parts) + "."
                )
            else:
                st.success(
                    "✅ Todos los horarios del plan ya tienen tipo "
                    "asignado o no son inferibles."
                )
        else:
            st.warning(
                f"Hay **{preview.total} horario(s)** auto-completables: "
                f"{len(preview.a_teorica)} a teórica, "
                f"{len(preview.a_laboratorio)} a laboratorio."
            )
            if preview.a_teorica:
                with st.expander(
                    f"Ver detalle 'A teórica' ({len(preview.a_teorica)})",
                    expanded=False,
                ):
                    st.dataframe(
                        [
                            {
                                "Materia": f"{it.materia_codigo} - {it.materia_nombre}",
                                "Comisión": it.comision_nombre,
                                "Día/Hora": f"{it.dia} {it.hora_inicio}-{it.hora_fin}",
                                "Razón": it.razon,
                            }
                            for it in preview.a_teorica
                        ],
                        hide_index=True,
                        use_container_width=True,
                    )
            if preview.a_laboratorio:
                with st.expander(
                    f"Ver detalle 'A laboratorio' ({len(preview.a_laboratorio)})",
                    expanded=False,
                ):
                    st.dataframe(
                        [
                            {
                                "Materia": f"{it.materia_codigo} - {it.materia_nombre}",
                                "Comisión": it.comision_nombre,
                                "Día/Hora": f"{it.dia} {it.hora_inicio}-{it.hora_fin}",
                                "Razón": it.razon,
                            }
                            for it in preview.a_laboratorio
                        ],
                        hide_index=True,
                        use_container_width=True,
                    )

            if st.button(
                f"✅ Aplicar auto-completado ({preview.total} cambios)",
                type="primary",
                key=f"{key_ns}_autotipos_apply",
            ):
                try:
                    with next(get_session()) as _as:
                        aplicado = aplicar_auto_completar_tipos(
                            _as, plan_id,
                        )
                    # Invalidar state del data_editor de horarios para que
                    # el próximo render lea la DB fresca y no muestre los
                    # tipos viejos cacheados.
                    for _k in list(st.session_state.keys()):
                        if "_de_horarios_" in _k:
                            st.session_state.pop(_k, None)
                    st.session_state[result_key] = (
                        "ok",
                        f"✅ Aplicado: {aplicado.total} horario(s) "
                        f"actualizado(s) "
                        f"({len(aplicado.a_teorica)} a teórica, "
                        f"{len(aplicado.a_laboratorio)} a laboratorio).",
                    )
                except Exception as _e:
                    import traceback
                    # Loggeamos el traceback completo a stderr para
                    # diagnóstico interno; al usuario le mostramos
                    # sólo el mensaje amigable + detalle colapsable.
                    traceback.print_exc()
                    st.session_state[result_key] = (
                        "error",
                        "❌ No se pudo aplicar el cambio. "
                        f"Detalle técnico: `{_e}`",
                    )
                st.rerun()



# =============================================================================
# Tab 1: Generar Plan (wizard simplificado de 2 pasos)
# =============================================================================
#
# Filosofia:
# - Paso 1: Seleccion (ciclo + cronograma validado + metadata) y crear el plan
#           inmediatamente.
# - Paso 2: Edicion del plan recien creado, embebiendo el editor del tab
#           "Detalle del Plan". El usuario hace los ajustes que quiera.
#           Cancelar = borra el plan en cascada. Confirmar = sale del modo
#           wizard y redirige al tab Detalle con el plan preseleccionado.
#
# Future work: hoy los datos de catalogo (horas_semanales, horas_teoria,
# horas_laboratorio) se muestran read-only en Detalle. Si quisieramos
# permitir overrides por plan sin tocar el catalogo, agregar una tabla
# `PlanMateriaConfigDB(plan_id, materia_codigo, horas_semanales,
# horas_teoria, horas_laboratorio)` consultada cuando el plan los necesita.


def _wizard_reset() -> None:
    """Limpia las keys del wizard."""
    for k in list(st.session_state.keys()):
        if isinstance(k, str) and k.startswith("wizard_"):
            del st.session_state[k]


with tab_planes:
    st.subheader("Planes del ciclo")
    st.caption(f"Ciclo activo: **{sel_ciclo}**")

    # =========================================================
    # Lista de planes existentes con métricas + edit inline
    # =========================================================
    with next(get_session()) as _lps:
        _planes_lista = list(_lps.exec(
            select(PlanificacionCursadaDB)
            .where(PlanificacionCursadaDB.ciclo_id == sel_ciclo)
        ).all())

    if not _planes_lista:
        st.info(
            "No hay planes cargados en este ciclo. Generá uno desde "
            "**➕ Generar plan nuevo** al final de la página."
        )
    else:
        from src.database.models import ScheduleDB as _SchedDB
        from src.services.forecast_service import (
            METODO_LABELS as _PLAN_METODO_LABELS,
            METODOS_DISPONIBLES as _PLAN_METODOS,
        )
        _sched_map: dict[str, str] = {}
        _sched_ids = {p.schedule_id for p in _planes_lista if p.schedule_id}
        if _sched_ids:
            with next(get_session()) as _tmp:
                for sid in _sched_ids:
                    _sch = _tmp.get(_SchedDB, sid)
                    if _sch:
                        _sched_map[sid] = _sch.nombre

        for _plan in _planes_lista:
            _is_active = (_plan.id == sel_plan)
            with st.container(border=True):
                col_info, col_metrics, col_actions = st.columns([3, 4, 2])

                with col_info:
                    _active_badge = " · ✅ Activo" if _is_active else ""
                    st.markdown(f"### {_plan.nombre}{_active_badge}")
                    st.caption(_plan.descripcion or "Sin descripción")
                    from src.services.schedule_service import (
                        etiqueta_cronograma_origen as _etiqueta_origen,
                    )
                    _sched_nombre = _etiqueta_origen(
                        _plan.schedule_id, _sched_map,
                    )
                    st.caption(f"Cronograma origen: {_sched_nombre}")

                with col_metrics:
                    with next(get_session()) as _ms:
                        _n_materias = _ms.exec(
                            select(func.count(func.distinct(
                                ComisionDB.materia_codigo
                            )))
                            .where(ComisionDB.plan_cursada_id == _plan.id)
                        ).one()
                        _n_comisiones = _ms.exec(
                            select(func.count(ComisionDB.id))
                            .where(ComisionDB.plan_cursada_id == _plan.id)
                        ).one()
                        _n_horarios = _ms.exec(
                            select(func.count(HorarioDB.id))
                            .join(
                                ComisionDB,
                                HorarioDB.comision_id == ComisionDB.id,  # type: ignore[arg-type]
                            )
                            .where(ComisionDB.plan_cursada_id == _plan.id)
                        ).one()
                    m1, m2, m3 = st.columns(3)
                    m1.metric("Materias", _n_materias)
                    m2.metric("Comisiones", _n_comisiones)
                    m3.metric("Horarios", _n_horarios)

                with col_actions:
                    if not _is_active:
                        if st.button(
                            "Seleccionar",
                            key=f"lp_select_{_plan.id}",
                            type="primary",
                            help=(
                                "Marca este plan como activo (aparece "
                                "también en el panel lateral)."
                            ),
                        ):
                            from src.ui.planes_sidebar import (
                                pedir_plan_activo as _pedir_plan,
                            )
                            # No se puede asignar la key del selector del
                            # sidebar ya dibujado: se pide y se aplica en
                            # la próxima corrida.
                            _pedir_plan(_plan.id)
                            st.rerun()
                    else:
                        st.caption(
                            "Este es el plan activo. Editá su "
                            "contenido desde **🔍 Detalle**, la "
                            "**📋 Horarios** o **🏛️ Aulas**."
                        )
                    if st.button(
                        "🗑️ Eliminar",
                        key=f"lp_delete_{_plan.id}",
                        help=(
                            "Borra el plan y todo su contenido (te pide "
                            "confirmar antes)."
                        ),
                    ):
                        st.session_state["plan_a_eliminar"] = _plan.id

                # Confirmación en dos pasos (R5-01): dice qué se borra.
                if st.session_state.get("plan_a_eliminar") == _plan.id:
                    from src.services.plan_generation_service import (
                        contar_dependientes_plan,
                        delete_plan_cascade,
                        texto_que_se_borra_del_plan,
                    )
                    with next(get_session()) as _cs:
                        _cuenta = contar_dependientes_plan(_cs, _plan.id)
                    st.warning(
                        texto_que_se_borra_del_plan(_plan.nombre, _cuenta),
                        icon="⚠️",
                    )
                    _cf_si, _cf_no, _ = st.columns([2, 1, 3])
                    with _cf_si:
                        _confirma = st.button(
                            f"Sí, eliminar {_plan.nombre}",
                            type="primary",
                            key=f"lp_delete_confirm_{_plan.id}",
                        )
                    with _cf_no:
                        _cancela = st.button(
                            "Cancelar", key=f"lp_delete_cancel_{_plan.id}",
                        )
                    if _cancela:
                        st.session_state.pop("plan_a_eliminar", None)
                        st.rerun()
                    if _confirma:
                        with next(get_session()) as _ds:
                            delete_plan_cascade(_ds, _plan.id)
                        st.session_state.pop("plan_a_eliminar", None)
                        # Si borré el activo, resetear session_state.
                        if _is_active:
                            from src.ui.planes_sidebar import (
                                pedir_plan_activo as _pedir_plan,
                            )
                            _pedir_plan(None)
                        st.success(
                            f"Plan '{_plan.nombre}' eliminado."
                        )
                        st.rerun()

                # Edit inline de metadata (expander propio).
                with st.expander(
                    "✏️ Editar metadata (nombre / descripción / método "
                    "de forecast)",
                    expanded=False,
                ):
                    with st.form(f"edit_meta_{_plan.id}"):
                        _nuevo_nombre = st.text_input(
                            "Nombre",
                            value=_plan.nombre,
                            key=f"lp_nombre_{_plan.id}",
                        )
                        _nueva_desc = st.text_area(
                            "Descripción",
                            value=_plan.descripcion or "",
                            key=f"lp_desc_{_plan.id}",
                        )
                        _curr_metodo = (
                            _plan.forecast_metodo_default or "media_movil"
                        )
                        _curr_idx = (
                            _PLAN_METODOS.index(_curr_metodo)
                            if _curr_metodo in _PLAN_METODOS else 0
                        )
                        _nuevo_metodo = st.selectbox(
                            "Método de forecast (default del plan)",
                            options=list(_PLAN_METODOS),
                            index=_curr_idx,
                            format_func=lambda m: (
                                _PLAN_METODO_LABELS.get(m, m)
                            ),
                            key=f"lp_metodo_{_plan.id}",
                            help=(
                                "Método aplicado por defecto a todas "
                                "las materias del plan al calcular "
                                "inscriptos esperados. Editable por "
                                "materia desde el Detalle."
                            ),
                        )
                        _save_meta = st.form_submit_button(
                            "Guardar", type="primary",
                        )
                    if _save_meta:
                        with next(get_session()) as _ms:
                            _db_plan = _ms.get(
                                PlanificacionCursadaDB, _plan.id,
                            )
                            if _db_plan:
                                _db_plan.nombre = _nuevo_nombre
                                _db_plan.descripcion = _nueva_desc
                                _db_plan.forecast_metodo_default = (
                                    _nuevo_metodo
                                )
                                _ms.add(_db_plan)
                                _ms.commit()
                        st.success("Metadata actualizada.")
                        st.rerun()

        st.caption(f"Total: {len(_planes_lista)} plan(es) en este ciclo.")

    st.divider()

    # =========================================================
    # Bloque "Generar plan nuevo" (wizard)
    # =========================================================
    _wizard_plan_id = st.session_state.get("wizard_plan_id")
    _wizard_expanded = _wizard_plan_id is not None or not _planes_lista

    with st.expander(
        "➕ Generar plan nuevo desde un cronograma",
        expanded=_wizard_expanded,
    ):

        # ----- Paso 1: Seleccion + crear borrador -----
        if _wizard_plan_id is None:
            st.markdown(
                "**Paso 1: Seleccionar cronograma y crear borrador**"
            )
            st.caption(
                "Se pueden usar cronogramas **validados y vigentes** (sin "
                "cambios desde la última validación). Si tienen problemas "
                "de contenido (faltantes, conflictos), podés generar el "
                "plan igual confirmando la lista de problemas. "
                "Al continuar, se crea un plan **borrador** (inactivo) "
                "con las comisiones y horarios derivados. En el paso "
                "siguiente lo podés editar libremente sin afectar al "
                "cronograma ni al catálogo."
            )

            sel_ciclo_w = sel_ciclo

            from src.services.cronograma_validation_service import (
                compute_validation_status,
            )
            from src.services.schedule_service import (
                get_schedules_for_ciclo,
            )

            with next(get_session()) as _ws:
                _w_scheds = get_schedules_for_ciclo(_ws, sel_ciclo_w)
                _w_sched_status: dict[str, dict] = {}
                for s in _w_scheds:
                    # Estado consolidado (Fase A): considera faltantes,
                    # particion, conflictos horarios, extras y staleness
                    # por hash de contenido. Antes el wizard aprobaba
                    # cualquier cronograma no-stale aunque tuviera
                    # problemas, inconsistente con la Lista de Cronogramas.
                    _st = compute_validation_status(_ws, s.id, sel_ciclo_w)
                    _w_sched_status[s.id] = {
                        "schedule": s,
                        "badge": _st.badge,
                        "ok": _st.listo_para_plan,
                        "estado": _st,
                    }

            if not _w_scheds:
                st.info(
                    "No hay cronogramas cargados para este ciclo. "
                    "Cargá uno desde **📅 Cronogramas**."
                )
            else:
                _w_ok_ids = [
                    sid for sid, s in _w_sched_status.items() if s["ok"]
                ]
                # R5-03: validados y al día pero con problemas de contenido
                # se pueden usar previa confirmación explícita.
                _w_aviso_ids = [
                    sid for sid, s in _w_sched_status.items()
                    if not s["ok"] and s["estado"].generable_con_advertencia
                ]
                _w_valid_ids = _w_ok_ids + _w_aviso_ids
                if not _w_valid_ids:
                    from src.services.cronograma_validation_service import (
                        explicar_cronogramas_no_listos,
                    )
                    st.warning(explicar_cronogramas_no_listos([
                        s["estado"] for s in _w_sched_status.values()
                    ]))
                    for sid, s in _w_sched_status.items():
                        st.markdown(
                            f"- {s['badge']} — "
                            f"**{s['schedule'].nombre}**"
                        )
                else:
                    _sel_sched_w = st.selectbox(
                        "Cronograma (validados y vigentes)",
                        options=_w_valid_ids,
                        format_func=lambda sid: (
                            f"{_w_sched_status[sid]['badge']} — "
                            f"{_w_sched_status[sid]['schedule'].nombre}"
                        ),
                        key="wizard_sel_sched",
                    )

                    _w_acepta_problemas = True
                    if _sel_sched_w in _w_aviso_ids:
                        from src.services.cronograma_validation_service import (
                            clave_aceptacion_problemas,
                            texto_advertencia_generar_plan,
                        )
                        _w_est = _w_sched_status[_sel_sched_w]
                        st.warning(
                            texto_advertencia_generar_plan(
                                _w_est["schedule"].nombre,
                                _w_est["estado"].problemas,
                            ),
                            icon="⚠️",
                        )
                        _w_acepta_problemas = st.checkbox(
                            "Entiendo los problemas y quiero generar el "
                            "plan igual",
                            key=clave_aceptacion_problemas(
                                _sel_sched_w, _w_est["estado"].problemas,
                            ),
                        )

                    _no_validos = [
                        (sid, s) for sid, s in _w_sched_status.items()
                        if sid not in _w_valid_ids
                    ]
                    if _no_validos:
                        with st.expander(
                            f"Cronogramas no disponibles "
                            f"({len(_no_validos)})",
                            expanded=False,
                        ):
                            for sid, s in _no_validos:
                                st.markdown(
                                    f"- {s['badge']} — "
                                    f"**{s['schedule'].nombre}**"
                                )

                    st.divider()
                    st.markdown("**Datos del plan**")
                    _w_nombre = st.text_input(
                        "Nombre del plan",
                        value=(
                            f"Plan {sel_ciclo_w} "
                            f"({_w_sched_status[_sel_sched_w]['schedule'].nombre})"
                        ),
                        key="wizard_nombre_input",
                    )
                    _w_descripcion = st.text_area(
                        "Descripción (opcional)",
                        value="",
                        key="wizard_descripcion_input",
                        height=80,
                    )

                    from src.services.forecast_service import (
                        METODOS_DISPONIBLES as _W_METODOS,
                        METODO_LABELS as _W_M_LABELS,
                    )
                    _w_metodo = st.selectbox(
                        "Método de forecast por defecto",
                        options=list(_W_METODOS),
                        index=0,
                        format_func=lambda m: _W_M_LABELS.get(m, m),
                        key="wizard_metodo_input",
                        help=(
                            "Se aplica a todas las materias del plan "
                            "al calcular inscriptos esperados. "
                            "Editable por materia después."
                        ),
                    )

                    if st.button(
                        "Crear borrador y continuar →",
                        type="primary",
                        key="wizard_create_draft",
                        disabled=(
                            not _w_nombre.strip()
                            or not _w_acepta_problemas
                        ),
                    ):
                        from src.services.plan_generation_service import (
                            preview_plan_from_schedule,
                            generate_plan_from_preview,
                        )
                        with next(get_session()) as _gs:
                            _gen_preview = preview_plan_from_schedule(
                                _gs, _sel_sched_w,
                            )
                            _result = generate_plan_from_preview(
                                _gs,
                                _sel_sched_w,
                                _w_nombre.strip(),
                                sel_ciclo_w,
                                _gen_preview.materias,
                                descripcion=_w_descripcion,
                                forecast_metodo_default=_w_metodo,
                            )
                        if _result.errors:
                            for err in _result.errors:
                                st.error(err)
                        else:
                            _new_id = (
                                _result.plan.id if _result.plan else None
                            )
                            if _new_id:
                                st.session_state["wizard_plan_id"] = (
                                    _new_id
                                )
                                st.toast(
                                    f"Borrador creado: "
                                    f"{_result.comisiones_created} "
                                    f"comision(es), "
                                    f"{_result.horarios_created} "
                                    f"horario(s)."
                                )
                                st.rerun()

        # ----- Paso 2: Edicion del plan recien creado -----
        else:
            with next(get_session()) as _es:
                _wizard_plan = _es.get(
                    PlanificacionCursadaDB, _wizard_plan_id,
                )
            if _wizard_plan is None:
                st.error(
                    "El plan borrador ya no existe. Empezá de nuevo."
                )
                _wizard_reset()
                if st.button(
                    "Volver al inicio", key="wizard_back_to_step1",
                ):
                    st.rerun()
            else:
                _bc1, _bc2, _bc3 = st.columns([2, 2, 4])
                with _bc1:
                    if st.button(
                        "🗑️ Cancelar (borra el plan)",
                        key="wizard_cancel",
                        help=(
                            "Borra el plan borrador y todas sus "
                            "comisiones, horarios y clases (te pide "
                            "confirmar antes)."
                        ),
                    ):
                        st.session_state["wizard_cancel_pendiente"] = True
                with _bc2:
                    if st.button(
                        "✅ Confirmar y salir del wizard",
                        type="primary",
                        key="wizard_confirm",
                        help=(
                            "Sale del modo wizard. El plan ya está "
                            "creado como borrador. Marcalo como "
                            "activo desde la lista de arriba."
                        ),
                    ):
                        # Setear el ciclo y plan activos en el sidebar
                        # para que el usuario pueda ir directo a Detalle.
                        from src.ui.planes_sidebar import pedir_plan_activo
                        pedir_plan_activo(
                            _wizard_plan_id, ciclo_id=_wizard_plan.ciclo_id,
                        )
                        _wizard_reset()
                        st.toast(
                            "Plan listo. Andá a 🔍 Detalle del Plan "
                            "para seguir editándolo."
                        )
                        st.rerun()
                with _bc3:
                    st.markdown(
                        f"### Editando: **{_wizard_plan.nombre}** "
                        f"<span style='color:#888;font-size:0.85em'>"
                        f"(borrador inactivo)</span>",
                        unsafe_allow_html=True,
                    )

                # Cancelar borra el plan: confirmación en dos pasos, igual
                # que "Eliminar" en la lista de planes (hallazgo 6, D-095).
                if st.session_state.get("wizard_cancel_pendiente"):
                    from src.services.plan_generation_service import (
                        contar_dependientes_plan,
                        delete_plan_cascade,
                        texto_que_se_borra_del_plan,
                    )
                    with next(get_session()) as _cs:
                        _cuenta_w = contar_dependientes_plan(
                            _cs, _wizard_plan_id,
                        )
                    st.warning(
                        texto_que_se_borra_del_plan(
                            _wizard_plan.nombre, _cuenta_w,
                        ),
                        icon="⚠️",
                    )
                    _wc_si, _wc_no, _ = st.columns([2, 2, 3])
                    with _wc_si:
                        _wc_confirma = st.button(
                            f"Sí, borrar {_wizard_plan.nombre}",
                            type="primary", key="wizard_cancel_confirm",
                        )
                    with _wc_no:
                        _wc_sigue = st.button(
                            "No, seguir editando", key="wizard_cancel_keep",
                        )
                    if _wc_sigue:
                        st.session_state.pop("wizard_cancel_pendiente", None)
                        st.rerun()
                    if _wc_confirma:
                        with next(get_session()) as _ds:
                            delete_plan_cascade(_ds, _wizard_plan_id)
                        _wizard_reset()
                        st.toast("Plan borrador eliminado.")
                        st.rerun()

                st.caption(
                    "💡 Editá comisiones, horarios, tipo de clase, "
                    "coeficientes y método de forecast. Los cambios "
                    "afectan solo a este plan, no al cronograma ni al "
                    "catálogo. Si cerrás esta pestaña sin Confirmar "
                    "ni Cancelar, el plan queda como borrador en la "
                    "lista de arriba."
                )
                st.divider()

                # Embeber el editor del plan in-place.
                _render_plan_editor(
                    _wizard_plan_id, [_wizard_plan], key_ns="wizard",
                )


# =============================================================================
# Tab 3: Detalle del Plan (editable)
# =============================================================================
if tab_detalle is not None:
    with tab_detalle:
        st.subheader("Detalle del Plan")
        st.caption(
            "Editá el contenido del plan activo: comisiones, "
            "horarios, tipo de clase, coeficientes y forecast. "
            "También podés correr las acciones automáticas y "
            "revisar el panel de validaciones."
        )

        with next(get_session()) as session:
            planes_detalle = session.exec(
                select(PlanificacionCursadaDB)
                .where(PlanificacionCursadaDB.ciclo_id == sel_ciclo)
            ).all()
        _render_plan_editor(sel_plan, planes_detalle)




# =============================================================================
# Tab 4: Grilla Horaria (visual read-only timetable)
# =============================================================================
if tab_grilla is not None:
    with tab_grilla:
        from src.ui.plan_grilla_editor import render_plan_grilla_editor
        render_plan_grilla_editor(sel_plan, key_ns="plan_grilla")


# =============================================================================
# Tab Aulas: panel de asignacion de aulas al plan activo
# =============================================================================
if tab_aulas is not None:
    with tab_aulas:
        st.subheader("Asignación de aulas")
        st.caption(
            "Corré la asignación automática de aulas al plan "
            "activo, revisá el resultado por comisión y ajustá "
            "manualmente las asignaciones si hace falta."
        )
        from src.ui.asignacion_panel import render_panel
        with next(get_session()) as session:
            render_panel(session, sel_plan, key_ns="asig")


# =============================================================================
# Tab 5: Configuración Horaria
# =============================================================================
with tab_config:
    st.subheader("Configuración horaria global")
    st.caption(
        "Definí la grilla base de horarios de la institución: qué "
        "días se dicta, entre qué horas y con qué granularidad. "
        "Estos parámetros son compartidos por todos los planes y "
        "afectan la asignación automática de aulas."
    )

    with next(get_session()) as session:
        config = get_or_create_config(session)

    with st.container(border=True):
        st.markdown("**⚙️ Parámetros de la grilla horaria**")
        with st.form("config_horaria_form"):
            col1, col2 = st.columns(2)

            with col1:
                granularidad = st.number_input(
                    "Granularidad (en minutos)",
                    min_value=5, max_value=60,
                    value=config.granularidad_minutos,
                    step=5,
                    help=(
                        "Cada cuántos minutos se divide la grilla "
                        "operativa. Por ejemplo, 30 min genera "
                        "franjas de 30 minutos (8:00-8:30, 8:30-9:00, "
                        "etc.). Achicá la granularidad si necesitás "
                        "modelar horarios que no son múltiplos de 30."
                    ),
                )
                step_td = timedelta(minutes=config.granularidad_minutos)
                hora_inicio = st.time_input(
                    "Hora de inicio del día operativo",
                    value=config.hora_inicio_operativo,
                    step=step_td,
                    help=(
                        "Primera hora del día en la que puede haber "
                        "una clase (por ejemplo, 8:00)."
                    ),
                )

            with col2:
                hora_fin = st.time_input(
                    "Hora de inicio de la última franja",
                    value=config.hora_fin_operativo,
                    step=step_td,
                    help=(
                        "Hora a la que arranca la última franja del "
                        "día. Por ejemplo, 23:00 cubre hasta las "
                        "00:00. Todo lo que empiece después no se "
                        "considera parte del día operativo."
                    ),
                )
                dias_actuales = [d.strip() for d in config.dias_operativos.split(",") if d.strip()]
                all_dias = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado"]
                dias_seleccionados = st.multiselect(
                    "Días operativos de la semana",
                    options=all_dias,
                    default=[d for d in dias_actuales if d in all_dias],
                    help=(
                        "Días en los que la institución dicta clases. "
                        "Los días que no seleccionés quedan vacíos "
                        "en la grilla."
                    ),
                )

            save_config = st.form_submit_button(
                "Guardar configuración",
                type="primary",
                width="stretch",
            )

            if save_config:
                if hora_fin < hora_inicio:
                    st.error(
                        "La última franja no puede empezar antes que "
                        "la hora de inicio del día."
                    )
                elif not dias_seleccionados:
                    st.error("Elegí al menos un día operativo.")
                else:
                    with next(get_session()) as session:
                        new_config = ConfiguracionHoraria(
                            id=1,
                            granularidad_minutos=granularidad,
                            hora_inicio_operativo=hora_inicio,
                            hora_fin_operativo=hora_fin,
                            dias_operativos=",".join(dias_seleccionados),
                        )
                        update_config(session, new_config)
                    st.success("Configuración guardada.")
                    st.rerun()

    st.divider()

    with st.container(border=True):
        st.markdown("**👁 Vista previa de las franjas generadas**")
        st.caption(
            "Franjas que quedan disponibles para cada día operativo "
            "con la configuración actual."
        )
        with next(get_session()) as session:
            config = get_or_create_config(session)
        slots = generate_time_slots(config)

        if slots:
            slot_data = [{
                "Franja": i + 1,
                "Inicio": s.strftime("%H:%M"),
                "Fin": e.strftime("%H:%M"),
            } for i, (s, e) in enumerate(slots)]
            st.dataframe(slot_data, width="stretch", hide_index=True)
            st.caption(
                f"{len(slots)} franjas de "
                f"{config.granularidad_minutos} minutos por día."
            )
        else:
            st.warning(
                "No se generaron franjas. Revisá que la hora de "
                "inicio sea menor que la de fin y que haya al "
                "menos un día operativo."
            )
