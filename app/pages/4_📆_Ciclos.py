"""Gestión de Ciclos Lectivos - Creación de ciclos y dictados."""

import streamlit as st
from datetime import date
from sqlmodel import select
from src.database.connection import get_session, init_db
from sqlmodel import Session
from src.database.models import (
    CicloDB, CicloPlanVersionDB, PlanCarreraVersionDB,
    PlanEstudioDB, CarreraDB, DictadoDB, DictadoCicloDB,
    ScheduleDB, ScheduleEntryDB, ScheduleIgnoredConflictDB, PlanificacionCursadaDB,
    ComisionDB, HorarioDB, ClaseDB, MateriaDB,
)
from src.database.crud import ciclo_crud
from src.services.plan_generation_service import delete_plan_cascade
from src.services.dictado_service import (
    borrar_dictado_de_ciclo,
    create_dictado_for_materia,
    create_dictados_for_ciclo,
    get_dictados_for_ciclo,
    get_drift_summary,
    get_skipped_materias_for_ciclo,
    swap_plan_version_for_ciclo,
    update_dictado,
)
from src.services.crud_services import carrera_service
from src.ui.divergencias_panel import (
    etiqueta_crear_faltantes,
    render_panel_divergencias,
)
from src.ui.dictado_etiquetas import (
    REC_OPCIONES,
    VIRT_OPCIONES,
    es_virtual,
    estado_resumen,
    resumen_expander,
    excepcion_modalidad,
    EXCEPCION_RECURSADO,
    etiqueta_excepciones,
    rec_label,
    rec_valor,
    virt_label,
    virt_valor,
)
from src.ui.carreras_visibles import (
    COMUNES,
    agregar_elegida,
    carreras_a_dibujar,
    carreras_con_pendientes,
)
from src.ui.estado_widget import reconciliar_widget

CLAVE_MOSTRAR = "dict_mostrar"

init_db()


def _contar_dependientes_ciclo(session: Session, ciclo_id: str) -> dict[str, int]:
    """Cuánto se lleva puesto borrar el ciclo (lo mismo que recorre
    ``_delete_ciclo_cascade``): planes de cursada, comisiones, horarios,
    clases y cronogramas."""
    from sqlalchemy import func

    plan_ids = list(session.exec(
        select(PlanificacionCursadaDB.id).where(PlanificacionCursadaDB.ciclo_id == ciclo_id)
    ).all())
    n_comisiones = n_horarios = n_clases = 0
    if plan_ids:
        n_comisiones = session.exec(
            select(func.count()).select_from(ComisionDB)
            .where(ComisionDB.plan_cursada_id.in_(plan_ids))  # type: ignore[attr-defined]
        ).one()
        n_horarios = session.exec(
            select(func.count()).select_from(HorarioDB)
            .join(ComisionDB, HorarioDB.comision_id == ComisionDB.id)
            .where(ComisionDB.plan_cursada_id.in_(plan_ids))  # type: ignore[attr-defined]
        ).one()
        n_clases = session.exec(
            select(func.count()).select_from(ClaseDB)
            .where(ClaseDB.plan_cursada_id.in_(plan_ids))  # type: ignore[attr-defined]
        ).one()
    n_cronogramas = session.exec(
        select(func.count()).select_from(ScheduleDB).where(ScheduleDB.ciclo_id == ciclo_id)
    ).one()
    return {
        "planes": len(plan_ids),
        "comisiones": n_comisiones,
        "horarios": n_horarios,
        "clases": n_clases,
        "cronogramas": n_cronogramas,
    }


def _texto_que_se_borra(ciclo_id: str, c: dict[str, int]) -> str:
    """Frase para la confirmación: qué se pierde al borrar el ciclo."""
    def n(cant: int, uno: str, varios: str) -> str:
        return f"{cant} {uno if cant == 1 else varios}"

    partes = [
        n(c["planes"], "plan de cursada", "planes de cursada"),
        n(c["comisiones"], "comisión", "comisiones"),
        n(c["horarios"], "horario", "horarios"),
    ]
    if c["clases"]:
        partes.append(n(c["clases"], "clase", "clases"))
    if c["cronogramas"]:
        partes.append(n(c["cronogramas"], "cronograma", "cronogramas"))
    return (
        f"Vas a eliminar el ciclo **{ciclo_id}** y con él: "
        + ", ".join(partes)
        + ". **No se puede deshacer.**"
    )


def _delete_ciclo_cascade(session: Session, ciclo_id: str) -> None:
    """Elimina un ciclo y todas sus entidades dependientes en orden."""
    # 1. Planificaciones: clases -> horarios -> comisiones -> planificacion
    plans = session.exec(
        select(PlanificacionCursadaDB).where(PlanificacionCursadaDB.ciclo_id == ciclo_id)
    ).all()
    for plan in plans:
        # Mismo borrado que en Cursada: clases, horarios, comisiones y lo que
        # sólo cuelga del plan (corridas del LP, conflictos ignorados, etc.).
        delete_plan_cascade(session, plan.id, commit=False)

    # 2. Schedules: entries -> schedule
    # Bugfix (2026-09-22, task #340): borrar primero los shadows del
    # importer masivo (Fase G del rediseño 2026-09-15) porque:
    #  - los shadows apuntan al destino via `shadow_target_schedule_id`
    #    → borrar el destino primero rompería la FK,
    #  - los shadows tienen `ComisionDB` propias (schedule_id=shadow.id)
    #    que quedaban huérfanas con el borrado ingenuo previo.
    schedules_todos = list(session.exec(
        select(ScheduleDB).where(ScheduleDB.ciclo_id == ciclo_id)
    ).all())
    # Las validaciones apuntan al ciclo y al cronograma: se borran primero,
    # si quedaran la base tendría claves foráneas rotas (hallazgo 7, D-095).
    from src.database.models import ScheduleValidationDB
    _ids_scheds = [s_.id for s_ in schedules_todos]
    for v in session.exec(
        select(ScheduleValidationDB).where(
            (ScheduleValidationDB.ciclo_id == ciclo_id)
            | (ScheduleValidationDB.schedule_id.in_(_ids_scheds))  # type: ignore[attr-defined]
        )
    ).all():
        session.delete(v)
    session.flush()
    shadows_del_ciclo = [s for s in schedules_todos if s.es_shadow_import]
    schedules_reales = [s for s in schedules_todos if not s.es_shadow_import]

    # 2.a) Shadows: entries + comisiones + ignorados propios (los shadows
    # de "Crear desde archivo" no tienen destino y guardan los suyos) +
    # schedule. Se reusa el helper del servicio para no duplicar qué es
    # "borrar un shadow" (fix revisión 2026-09-30).
    from src.services.cronograma_import_service import _borrar_shadow_datos
    for sh in shadows_del_ciclo:
        _borrar_shadow_datos(session, sh.id)
        session.delete(sh)
    session.flush()

    # 2.b) Además, capturar shadows huérfanos cuyo destino pertenece al
    # ciclo pero que quedaron con `ciclo_id` distinto (defensivo).
    if schedules_reales:
        _ids_reales = [s.id for s in schedules_reales]
        shadows_huerfanos = session.exec(
            select(ScheduleDB).where(
                ScheduleDB.es_shadow_import == True,  # noqa: E712
                ScheduleDB.shadow_target_schedule_id.in_(_ids_reales),  # type: ignore[attr-defined]
            )
        ).all()
        for sh in shadows_huerfanos:
            _borrar_shadow_datos(session, sh.id)
            session.delete(sh)
        session.flush()

    # 2.c) Schedules reales: entries + comisiones plantilla + conflictos
    # ignorados (mismo helper que los shadows) -> schedule.
    for sched in schedules_reales:
        _borrar_shadow_datos(session, sched.id)
        session.delete(sched)

    # 3. Dictado-ciclo links (no borra los dictados, solo el link)
    dc_links = session.exec(select(DictadoCicloDB).where(DictadoCicloDB.ciclo_id == ciclo_id)).all()
    for link in dc_links:
        session.delete(link)

    # 4. Ciclo-plan version links
    cpv_links = session.exec(select(CicloPlanVersionDB).where(CicloPlanVersionDB.ciclo_id == ciclo_id)).all()
    for link in cpv_links:
        session.delete(link)

    # 5. El ciclo
    ciclo = session.get(CicloDB, ciclo_id)
    if ciclo:
        session.delete(ciclo)

    session.commit()


st.set_page_config(page_title="Ciclos", page_icon="📆", layout="wide")
st.title("📆 Gestión de Ciclos Lectivos")

# =============================================================================
# Ciclo selector (shared across tabs)
# =============================================================================
with next(get_session()) as session:
    ciclos = ciclo_crud.get_all(session, limit=100)

ciclo_ids = [c.id for c in ciclos]
ciclos_map = {c.id: c for c in ciclos}

tab_ciclos, tab_dictados = st.tabs([
    "📋 Ciclos", "📚 Dictados"
])

# =============================================================================
# Tab 1: Ciclos - List + Create + Delete
# =============================================================================
with tab_ciclos:
    st.subheader("Ciclos Registrados")

    if not ciclos:
        st.info("No hay ciclos registrados. Crea uno abajo.")
    else:
        ciclos_data = []
        for c in ciclos:
            ciclos_data.append({
                "ID": c.id,
                "Año": c.anio,
                "Cuatrimestre": f"{c.numero}C",
                "Inicio": c.fecha_inicio.strftime("%d/%m/%Y"),
                "Fin": c.fecha_fin.strftime("%d/%m/%Y"),
                "Descripción": c.descripcion,
            })
        st.dataframe(ciclos_data, use_container_width=True, hide_index=True)
        st.caption(f"Total: {len(ciclos_data)} ciclos")

        st.divider()
        st.subheader("Eliminar Ciclo")
        # Sin ciclo preseleccionado y en dos pasos: borrar un ciclo se lleva
        # su plan de cursada completo y no tiene "deshacer".
        col1, col2 = st.columns([3, 1])
        with col1:
            ciclo_delete = st.selectbox(
                "Seleccionar ciclo a eliminar",
                options=ciclo_ids,
                index=None,
                placeholder="Elegí el ciclo que querés eliminar",
                key="delete_ciclo"
            )
        with col2:
            st.write("")
            st.write("")
            if st.button(
                "Eliminar", type="secondary", key="btn_delete_ciclo",
                disabled=ciclo_delete is None,
            ):
                st.session_state["ciclo_a_confirmar"] = ciclo_delete

        # Si cambió la selección después del primer paso, se vuelve a empezar.
        if st.session_state.get("ciclo_a_confirmar") != ciclo_delete:
            st.session_state.pop("ciclo_a_confirmar", None)

        if ciclo_delete is not None and st.session_state.get("ciclo_a_confirmar") == ciclo_delete:
            with next(get_session()) as session:
                cuenta = _contar_dependientes_ciclo(session, ciclo_delete)
            st.warning(_texto_que_se_borra(ciclo_delete, cuenta), icon="⚠️")
            col_si, col_no, _ = st.columns([2, 1, 3])
            with col_si:
                confirmar = st.button(
                    f"Sí, eliminar {ciclo_delete}", type="primary",
                    key="btn_confirm_delete_ciclo",
                )
            with col_no:
                cancelar = st.button("Cancelar", key="btn_cancel_delete_ciclo")
            if cancelar:
                st.session_state.pop("ciclo_a_confirmar", None)
                st.rerun()
            if confirmar:
                with next(get_session()) as session:
                    try:
                        _delete_ciclo_cascade(session, ciclo_delete)
                        st.session_state.pop("ciclo_a_confirmar", None)
                        st.session_state.pop("delete_ciclo", None)
                        st.success(f"Ciclo {ciclo_delete} eliminado")
                        st.rerun()
                    except Exception as e:
                        st.error(f"Error al eliminar: {e}")

    st.divider()
    st.subheader("Nuevo Ciclo")

    # Get all plan versions for the multi-select (outside form for dynamic content)
    with next(get_session()) as session:
        all_carreras = carrera_service.get_all(session)
        all_versions = []
        for c in all_carreras:
            versions = carrera_service.get_plan_versions(session, c.codigo)
            for v in versions:
                all_versions.append(v)

    version_options = {v.id: f"{v.carrera_codigo} - {v.nombre}" for v in all_versions}
    # Default: versión **activa** de cada carrera. Si la carrera no
    # tiene versión marcada como activa, cae en la versión más reciente
    # (fallback histórico). Los ciclos ya creados conservan las
    # versiones con las que se armaron aunque después se marque otra
    # como activa — esto sólo afecta la preselección de un ciclo nuevo.
    active_by_carrera: dict[str, str] = {}
    latest_by_carrera: dict[str, str] = {}
    for v in all_versions:
        if v.active:
            active_by_carrera[v.carrera_codigo] = v.id
        # Latest fallback.
        if v.carrera_codigo not in latest_by_carrera:
            latest_by_carrera[v.carrera_codigo] = v.id
        else:
            existing = next(
                vv for vv in all_versions
                if vv.id == latest_by_carrera[v.carrera_codigo]
            )
            if v.fecha_creacion >= existing.fecha_creacion:
                latest_by_carrera[v.carrera_codigo] = v.id
    default_version_ids: list[str] = []
    for c in all_carreras:
        if c.codigo in active_by_carrera:
            default_version_ids.append(active_by_carrera[c.codigo])
        elif c.codigo in latest_by_carrera:
            default_version_ids.append(latest_by_carrera[c.codigo])

    with st.form("create_ciclo"):
        col1, col2 = st.columns(2)

        with col1:
            anio = st.number_input("Año", min_value=2020, max_value=2100, value=date.today().year)
            numero = st.selectbox("Cuatrimestre", options=[1, 2], format_func=lambda x: f"{x}C")

        with col2:
            fecha_inicio = st.date_input("Fecha de inicio")
            fecha_fin = st.date_input("Fecha de fin")

        descripcion = st.text_input("Descripción (opcional)", placeholder="Ej: Cursado regular")

        # Plan version selection
        if version_options:
            selected_versions = st.multiselect(
                "Versiones de plan a asignar",
                options=list(version_options.keys()),
                default=default_version_ids,
                format_func=lambda x: version_options[x],
                help="Seleccione las versiones de plan de estudio que aplican a este ciclo. "
                     "Los dictados se crearan para las materias de estas versiones.",
            )
        else:
            selected_versions = []
            st.warning("No hay versiones de plan disponibles. Cree planes de estudio primero.")

        submitted = st.form_submit_button("Guardar", type="primary")

        if submitted:
            ciclo_id = f"{anio}-{numero}C"

            if fecha_fin <= fecha_inicio:
                st.error("La fecha de fin debe ser posterior a la de inicio")
            elif not selected_versions:
                st.error("Debe seleccionar al menos una version de plan")
            else:
                ciclo = CicloDB(
                    id=ciclo_id,
                    anio=anio,
                    numero=numero,
                    fecha_inicio=fecha_inicio,
                    fecha_fin=fecha_fin,
                    descripcion=descripcion or "",
                )
                try:
                    with next(get_session()) as session:
                        ciclo_crud.create(session, ciclo)
                        # Create CicloPlanVersion links
                        for vid in selected_versions:
                            link = CicloPlanVersionDB(ciclo_id=ciclo_id, plan_version_id=vid)
                            session.add(link)
                        session.commit()
                    st.success(f"Ciclo '{ciclo_id}' creado con {len(selected_versions)} version(es) de plan")
                    st.rerun()
                except Exception as e:
                    st.error(f"Error al crear ciclo: {e}")


# =============================================================================
# Tab 2: Dictados - Create, view grouped by carrera, edit virtual
# =============================================================================
with tab_dictados:
    st.subheader("Dictados por Ciclo")
    st.caption(
        "Los **dictados del ciclo** son las materias que la "
        "prevalidación de cronogramas espera. Si una materia del plan "
        "**no se va a dictar** este cuatrimestre, **borrá su "
        "dictado** (la regla es simple: si existe la fila, se dicta). "
        "La marca **Virtual** hereda de la materia por defecto y se "
        "puede sobrescribir caso por caso (Heredar / Virtual / "
        "Presencial)."
    )

    if not ciclo_ids:
        st.info("Crea un ciclo primero en la pestana 'Ciclos'.")
    else:
        sel_ciclo_dict = st.selectbox(
            "Seleccionar Ciclo", options=ciclo_ids, key="sel_ciclo_dictados"
        )

        if sel_ciclo_dict:
            # =========================================================
            # Panel de configuracion (carreras + planes + materias)
            # =========================================================
            with next(get_session()) as session:
                _cfg_versions = list(session.exec(
                    select(PlanCarreraVersionDB)
                    .join(
                        CicloPlanVersionDB,
                        PlanCarreraVersionDB.id == CicloPlanVersionDB.plan_version_id,
                    )
                    .where(CicloPlanVersionDB.ciclo_id == sel_ciclo_dict)
                ).all())
                _cfg_carrera_codes = sorted({v.carrera_codigo for v in _cfg_versions})
                _cfg_carreras = {
                    c.codigo: c for c in (
                        session.get(CarreraDB, cc) for cc in _cfg_carrera_codes
                    ) if c
                }
                _cfg_plan_ids = [v.id for v in _cfg_versions]
                _cfg_pe = list(session.exec(
                    select(PlanEstudioDB).where(
                        PlanEstudioDB.plan_version_id.in_(_cfg_plan_ids)
                    )
                ).all()) if _cfg_plan_ids else []
                _cfg_mat_codes = sorted({pe.materia_codigo for pe in _cfg_pe})
                _cfg_mats = list(session.exec(
                    select(MateriaDB).where(MateriaDB.codigo.in_(_cfg_mat_codes))
                ).all()) if _cfg_mat_codes else []

            if not _cfg_versions:
                st.warning(
                    "Este ciclo no tiene versiones de plan asignadas. "
                    "Los dictados no se pueden crear sin versiones asignadas."
                )
                st.stop()

            # Stats agregadas
            _cfg_n_carreras = len(_cfg_carreras)
            _cfg_n_no_recursado = sum(
                1 for c in _cfg_carreras.values() if not c.dicta_recursado
            )
            _cfg_n_planes = len(_cfg_versions)
            _cfg_n_mats = len(_cfg_mats)
            _cfg_n_optativas = sum(1 for m in _cfg_mats if m.optativa)
            _cfg_n_virtuales = sum(1 for m in _cfg_mats if m.virtual)
            _cfg_n_anuales = sum(1 for m in _cfg_mats if m.periodo == "anual")
            _cfg_n_inactive = sum(1 for m in _cfg_mats if not m.active)
            _cfg_n_override = sum(
                1 for m in _cfg_mats if m.dicta_recursado is not None
            )

            # Resumen compacto de configuración (ediciones por carrera abajo)
            _cfg1, _cfg2, _cfg3, _cfg4, _cfg5 = st.columns(5)
            _cfg1.metric("Carreras", _cfg_n_carreras)
            _cfg2.metric("Planes", _cfg_n_planes)
            _cfg3.metric("Materias", _cfg_n_mats)
            _cfg4.metric(
                "Optativas en el catálogo",
                _cfg_n_optativas,
                help=(
                    "Materias que figuran como optativas en el catálogo, "
                    "estén o no dictadas en este ciclo. Los dictados "
                    "optativos de este ciclo se cuentan más abajo."
                ),
            )
            _cfg5.metric(
                "Recursado propio (Sí/No)",
                _cfg_n_override,
                help=(
                    "Cantidad de materias a las que se les puso Recursado "
                    "= Sí o No en el catálogo (en vez de 'Como la "
                    "carrera'). Se cambia desde la lista de abajo."
                ),
            )
            if _cfg_n_no_recursado:
                st.caption(
                    f"ℹ️ {_cfg_n_no_recursado} carrera(s) tienen la opción "
                    "'La carrera dicta recursado' apagada: sus materias "
                    "del otro cuatrimestre no se crean con el botón "
                    "'Crear dictados' (se pueden crear de a una, y quedan "
                    "marcadas como 🔶 excepción)."
                )
            if _cfg_n_inactive:
                st.caption(
                    f"ℹ️ {_cfg_n_inactive} materia(s) archivadas — "
                    "siguen apareciendo en planes y se crean "
                    "dictados igual."
                )

            st.divider()

            # --- Crear los dictados que faltan ---
            # Un botón, un efecto: este sólo CREA (nunca borra). Borrar los
            # dictados que sobran es el botón del panel de abajo.
            with next(get_session()) as _drift_sess:
                _drift = get_drift_summary(_drift_sess, sel_ciclo_dict)

            _bcol1, _ = st.columns([2, 3])
            with _bcol1:
                _do_create = st.button(
                    etiqueta_crear_faltantes(len(_drift.to_create)),
                    type="primary",
                    key="btn_create_dictados",
                    disabled=not _drift.to_create,
                    help=(
                        "Crea el dictado de cada materia del plan que "
                        "todavía no lo tiene. No borra nada."
                    ),
                )
            # El resumen "coincide / no coincide con el plan" lo da el panel de
            # abajo (R1-08: aparecía dos veces seguidas).

            # Panel con acciones fila-a-fila. Se muestra siempre: cuando
            # todo coincide, un banner verde lo confirma.
            with st.container(border=True):
                render_panel_divergencias(sel_ciclo_dict, _drift)

            # Guard: si hay cambios sin guardar en los selectores, bloquear
            # "Crear dictados", que pisaría esos selectores. La persona debe
            # guardar o descartar primero. Leemos un flag persistido por el
            # render anterior porque en este punto del flujo todavía no se
            # cargaron los dictados (se cargan más abajo).
            _has_pending_for_guard = bool(
                st.session_state.get("dict_pending_count", 0) > 0
            )

            if _do_create and _has_pending_for_guard:
                st.error(
                    "Tenés cambios sin guardar. Apretá **💾 Guardar** abajo "
                    "o **↩️ Descartar** antes de crear dictados."
                )
                _do_create = False

            if _do_create:
                with next(get_session()) as session:
                    result = create_dictados_for_ciclo(session, sel_ciclo_dict)
                if result.errors:
                    for err in result.errors:
                        st.error(err)
                else:
                    msg_parts = []
                    if result.created:
                        msg_parts.append(f"{result.created} creados")
                    if result.linked:
                        msg_parts.append(f"{result.linked} vinculados (anuales)")
                    if result.skipped:
                        msg_parts.append(f"{result.skipped} ya existentes")
                    if result.skipped_recursado:
                        msg_parts.append(
                            f"{result.skipped_recursado} omitidos porque "
                            "Recursado dice que no"
                        )
                    st.success(f"Dictados: {', '.join(msg_parts)}")
                    st.rerun()

            st.divider()

            # --- Build unified per-carrera/per-materia view ---
            with next(get_session()) as session:
                dictados = get_dictados_for_ciclo(session, sel_ciclo_dict)
                plan_version_ids = list(session.exec(
                    select(CicloPlanVersionDB.plan_version_id)
                    .where(CicloPlanVersionDB.ciclo_id == sel_ciclo_dict)
                ).all())

                if not plan_version_ids:
                    st.info("Asigne versiones de plan al ciclo para gestionar dictados.")
                    st.stop()

                # Index dictados por materia
                dict_by_mat: dict[str, DictadoDB] = {d.materia_codigo: d for d in dictados}

                # Plan entries (todas las materias del plan, con anio/cuatri/optativa)
                pe_rows = list(session.exec(
                    select(PlanEstudioDB)
                    .where(PlanEstudioDB.plan_version_id.in_(plan_version_ids))
                ).all())

                # Materias data
                mat_codigos = list({pe.materia_codigo for pe in pe_rows})
                mats = list(session.exec(
                    select(MateriaDB).where(MateriaDB.codigo.in_(mat_codigos))
                ).all()) if mat_codigos else []
                mat_map: dict[str, MateriaDB] = {m.codigo: m for m in mats}

                # Carrera names + objects (necesitamos dicta_recursado tambien)
                carrera_codigos = sorted({pe.carrera_codigo for pe in pe_rows})
                carrera_nombres = {}
                carrera_objs: dict[str, CarreraDB] = {}
                for cc in carrera_codigos:
                    carrera_db = session.get(CarreraDB, cc)
                    if carrera_db:
                        carrera_nombres[cc] = carrera_db.nombre
                        carrera_objs[cc] = carrera_db
                    else:
                        carrera_nombres[cc] = cc

                # Plan versions: cual está asignada (current) y cuales hay
                # disponibles por carrera (para el swap).
                _current_pv_by_carrera: dict[str, str] = {}
                for pv_id in plan_version_ids:
                    _pv = session.get(PlanCarreraVersionDB, pv_id)
                    if _pv:
                        _current_pv_by_carrera[_pv.carrera_codigo] = pv_id
                _available_pvs_by_carrera: dict[str, list[PlanCarreraVersionDB]] = {}
                for cc in carrera_codigos:
                    _avail = list(session.exec(
                        select(PlanCarreraVersionDB)
                        .where(PlanCarreraVersionDB.carrera_codigo == cc)
                        .order_by(PlanCarreraVersionDB.fecha_creacion.desc())
                    ).all())
                    _available_pvs_by_carrera[cc] = _avail

                # Per-carrera index: codigo_carrera -> { materia_codigo -> {pe, dictado, materia, otras_carreras} }
                # otras_carreras indica si la materia aparece en otros planes del ciclo (compartida).
                materia_carreras: dict[str, set[str]] = {}
                for pe in pe_rows:
                    materia_carreras.setdefault(pe.materia_codigo, set()).add(pe.carrera_codigo)

                # Separamos items en dos buckets:
                # - items_by_carrera: SOLO materias exclusivas a la carrera
                #   (las que aparecen en una única carrera del ciclo).
                # - items_comunes_by_mat: materias compartidas (en >=2 carreras),
                #   indexadas por materia_codigo. Una sola entrada por materia
                #   (no por carrera donde aparece). Esto evita duplicar
                #   widgets para el mismo dictado, lo que antes causaba race
                #   conditions con auto-save.
                items_by_carrera: dict[str, list[dict]] = {}
                items_comunes_by_mat: dict[str, dict] = {}
                for pe in pe_rows:
                    mat = mat_map.get(pe.materia_codigo)
                    if not mat:
                        continue
                    d = dict_by_mat.get(pe.materia_codigo)
                    _carreras_de_mat = materia_carreras[pe.materia_codigo]
                    if len(_carreras_de_mat) >= 2:
                        # Compartida: una sola entrada por materia.
                        # Si ya está, mantenemos la primera vista de pe
                        # (solo cambia anio_plan/cuatrimestre_plan
                        # potencialmente — debería ser igual entre carreras
                        # o documentar que tomamos la primera por orden
                        # alfabético de carrera). En la práctica las
                        # comunes tienen mismo anio/cuatri en todos los
                        # planes; si difieren, mostramos la representativa.
                        if pe.materia_codigo not in items_comunes_by_mat:
                            items_comunes_by_mat[pe.materia_codigo] = {
                                "materia": mat,
                                "pe": pe,
                                "dictado": d,
                                "carreras": sorted(_carreras_de_mat),
                            }
                    else:
                        # Exclusiva.
                        items_by_carrera.setdefault(
                            pe.carrera_codigo, [],
                        ).append({
                            "materia": mat,
                            "pe": pe,
                            "dictado": d,
                            "otras": [],
                        })

                # Skipped materias (para razones)
                skipped_list = get_skipped_materias_for_ciclo(session, sel_ciclo_dict)
                skipped_razones = {sm.materia_codigo: sm.razon for sm in skipped_list}

            # =========================================================
            # Que los controles muestren lo que hay en la base
            # =========================================================
            #
            # Un selector con `key` tiene una copia del valor en el servidor
            # (session_state) y otra en el navegador. Tras una acción que
            # cambió la base (Recursado de la materia, Guardar, Descartar,
            # Crear dictados...) el selector se vuelve a crear, pero si no se
            # le asigna el valor explícitamente el navegador sigue mostrando
            # el viejo hasta navegar a otra página. `reconciliar_widget`
            # (src/ui/estado_widget.py) se lo asigna: la base siempre gana,
            # salvo un cambio pendiente de la persona (selector tocado y sin
            # aplicar). Tiene que correr ANTES de crear los selectores y de
            # calcular los pendientes.
            _ciclos_base: dict = st.session_state.setdefault("_ciclos_base", {})
            _dictado_id_to_db = {d.id: d for d in dictados}
            _materia_to_db = {m.codigo: m for m in mats}
            for _k in list(st.session_state.keys()):
                if not isinstance(_k, str):
                    continue
                if _k.startswith("virtual_"):
                    _d = _dictado_id_to_db.get(_k.rsplit("_", 1)[-1])
                    if _d is None:
                        continue
                    _db_lbl = virt_label(_d.virtual)
                elif _k.startswith("rec_mat_"):
                    # rec_mat_{ns}_{carrera}_{materia_codigo}
                    _parts = _k.split("_", 4)
                    _m = (
                        _materia_to_db.get(_parts[4])
                        if len(_parts) >= 5 else None
                    )
                    if _m is None:
                        continue
                    _db_lbl = rec_label(_m.dicta_recursado)
                else:
                    continue
                reconciliar_widget(
                    st.session_state, _ciclos_base, _k, _db_lbl,
                )

            if not items_by_carrera and not items_comunes_by_mat:
                st.info(
                    "Las versiones de plan asignadas a este ciclo no tienen "
                    "materias cargadas. Cargá los planes de estudio primero."
                )
                st.stop()

            # =========================================================
            # Top stats
            # =========================================================
            _n_dictados = len(dictados)
            # Virtuales = modalidad EFECTIVA en el ciclo (la del dictado o,
            # si hereda, la de la materia): es la misma cuenta de los 🌐 de
            # los títulos de los expanders.
            _n_virtuales = sum(
                1 for d in dictados
                if d.materia_codigo in mat_map
                and es_virtual(d.virtual, mat_map[d.materia_codigo].virtual)
            )
            _n_sin_dict = sum(
                1 for items in items_by_carrera.values()
                for it in items if it["dictado"] is None
            )
            # Optativas (a nivel materia, contando una vez)
            _opt_codigos = {
                it["pe"].materia_codigo
                for items in items_by_carrera.values()
                for it in items if it["pe"].optativa
            }

            # Excepciones 🔶: dictados que Recursado no esperaba (el
            # diagnóstico ya los calcula) y dictados con una modalidad
            # distinta a la de su materia.
            _exc_rec_codes = {
                it["materia_codigo"] for it in _drift.rule_says_skip_but_exists
            }
            _to_create_codes = {it["materia_codigo"] for it in _drift.to_create}
            _n_exc = _drift.n_excepciones  # Recursado + modalidad, una vez cada dictado

            _ms1, _ms2, _ms3, _ms4 = st.columns(4)
            _ms1.metric("Dictados existentes", _n_dictados)
            _ms2.metric(
                "🌐 Dictados virtuales",
                _n_virtuales,
                help=(
                    "Dictados que se dan en modalidad virtual en este "
                    "ciclo: la del dictado o, si dice 'Como la materia', "
                    "la de la materia. Es la suma de los 🌐 de los "
                    "títulos de abajo."
                ),
            )
            _ms3.metric(
                "Dictados optativos",
                len(_opt_codigos),
                help=(
                    "Optativas que tienen dictado en este ciclo (no es la "
                    "cantidad de optativas del catálogo, que se ve arriba)."
                ),
            )
            _ms4.metric(
                "🔶 Excepciones",
                _n_exc,
                help=(
                    "Dictados de este ciclo que se apartan del catálogo: "
                    "existen aunque Recursado dice que la materia no se "
                    "dicta en este cuatrimestre, o tienen una modalidad "
                    "(virtual/presencial) distinta a la de la materia."
                ),
            )
            st.caption(
                "Un **dictado** representa 'esta materia se dicta "
                "en este ciclo'. Si una materia del plan de la "
                "carrera no aparece como dictado, es porque la "
                "regla de recursado de la carrera (o de la "
                "materia) no lo permite en este cuatrimestre."
            )

            with st.expander(
                "ℹ️ Cómo funciona esta página", expanded=False,
            ):
                st.markdown(
                    "**Un dictado** es 'esta materia se dicta en este "
                    "ciclo'. Si existe la fila, se dicta; para que no se "
                    "dicte, se borra.\n\n"
                    "**Recursado** es: *¿la materia se dicta también en el "
                    "otro cuatrimestre* (el que no le corresponde según el "
                    "plan)? Se define por carrera ('La carrera dicta "
                    "recursado') y se puede cambiar materia por materia "
                    "(Como la carrera / Sí / No). **Son datos del "
                    "catálogo: valen para todos los ciclos.**\n\n"
                    "**Un botón, un efecto:**\n\n"
                    "- **➕ Crear los dictados que faltan** sólo crea; "
                    "nunca borra.\n"
                    "- **🗑️ Borrar los dictados cuya materia ya no está en "
                    "el plan** sólo borra (pide confirmar).\n"
                    "- **🚫 / ✔️ Recursado de la materia** guarda el valor "
                    "en el catálogo; el dictado de este ciclo no cambia.\n\n"
                    "**🔶 Excepción** es un dictado que existe aunque "
                    "Recursado dice que la materia no se dicta en este "
                    "cuatrimestre, o una modalidad (virtual/presencial) "
                    "distinta a la de la materia. Se marca para que se vea; "
                    "no se borra solo.\n\n"
                    "**Cómo se guarda cada cosa:** los selectores de "
                    "Recursado de la materia y Modalidad en este ciclo "
                    "quedan como *cambios sin guardar* hasta que apretes "
                    "**💾 Guardar**; los botones del panel y el interruptor "
                    "de la carrera se guardan al instante."
                )

            st.caption(
                "📚 **Catálogo de la materia** (incluye Recursado) vale para "
                "**todos los ciclos**. 📆 **En este ciclo** (incluye "
                "Modalidad) vale **sólo para este ciclo**. 🔶 marca lo del "
                "ciclo que se aparta del catálogo."
            )

            st.divider()

            # =========================================================
            # Filters
            # =========================================================
            _all_anios = sorted({
                it["pe"].anio_plan
                for items in items_by_carrera.values()
                for it in items if it["pe"].anio_plan is not None
            })
            _all_cuatris = sorted({
                it["pe"].cuatrimestre_plan or "—"
                for items in items_by_carrera.values()
                for it in items
            })

            with st.container(border=True):
                st.markdown("**🔎 Filtros de la lista**")
                st.caption(
                    "Ajustá qué materias querés ver en la lista de "
                    "abajo. Los filtros se combinan (materia tiene "
                    "que cumplir todos)."
                )
                _fc1, _fc2 = st.columns([3, 2])
                with _fc1:
                    _q = st.text_input(
                        "Buscar por código o nombre",
                        key="dict_search",
                        placeholder="Ej: MAT, Cálculo, FB1",
                    )
                with _fc2:
                    _estado = st.multiselect(
                        "Estado",
                        options=["Con dictado", "Sin dictado"],
                        default=["Con dictado", "Sin dictado"],
                        key="dict_estado",
                        help=(
                            "**Con dictado**: la materia ya está "
                            "creada como dictado en este ciclo.\n"
                            "**Sin dictado**: la materia está en el "
                            "plan de la carrera pero todavía no se "
                            "creó su dictado — aparece como "
                            "divergencia arriba."
                        ),
                    )

                _fc3, _fc4, _fc5, _fc6 = st.columns([2, 2, 2, 2])
                with _fc3:
                    # Drift task #347 (2026-09-22): unificamos label a
                    # "Virtual" (consistente con export y plantilla).
                    _modal = st.multiselect(
                        "Virtual",
                        options=["Presencial", "Virtual"],
                        default=["Presencial", "Virtual"],
                        key="dict_modal",
                    )
                with _fc4:
                    _anios_sel = st.multiselect(
                        "Año del plan",
                        options=_all_anios,
                        default=_all_anios,
                        format_func=lambda a: f"{a}°",
                        key="dict_anio",
                    )
                with _fc5:
                    _cuatris_sel = st.multiselect(
                        "Cuatrimestre del plan",
                        options=_all_cuatris,
                        default=_all_cuatris,
                        key="dict_cuatri",
                    )
                with _fc6:
                    _opt_filt = st.selectbox(
                        "Optativas",
                        options=["Incluir", "Solo", "Excluir"],
                        index=0,
                        key="dict_opt",
                        help=(
                            "**Incluir**: se muestran obligatorias "
                            "y optativas juntas.\n"
                            "**Solo**: sólo las optativas.\n"
                            "**Excluir**: sólo las obligatorias."
                        ),
                    )

            # =========================================================
            # Qué carreras se dibujan (R5-06, D-094)
            # =========================================================
            #
            # Streamlit dibuja el contenido de un expander aunque esté
            # cerrado: con todas las carreras eran ≈940 selectores en cada
            # cambio de ciclo. El cuerpo de una carrera sólo se dibuja si
            # está en este selector (por defecto ninguna) o si tiene
            # cambios sin guardar. Las demás son una fila con su resumen y
            # un botón "Abrir".
            _opciones_mostrar = [
                *sorted(items_by_carrera.keys()),
                *([COMUNES] if items_comunes_by_mat else []),
            ]
            # Una acción que termina en `st.rerun()` antes de dibujar el
            # selector hace que Streamlit descarte su valor: la elección se
            # guarda también en una clave que no es de un widget.
            if st.session_state.get("_dict_mostrar_ciclo") != sel_ciclo_dict:
                st.session_state["_dict_mostrar_ciclo"] = sel_ciclo_dict
                st.session_state[CLAVE_MOSTRAR] = []
            elif CLAVE_MOSTRAR not in st.session_state:
                st.session_state[CLAVE_MOSTRAR] = list(
                    st.session_state.get("_dict_mostrar_valor", []),
                )
            st.session_state[CLAVE_MOSTRAR] = [
                c for c in st.session_state[CLAVE_MOSTRAR]
                if c in _opciones_mostrar
            ]

            def _abrir_una(codigo: str) -> None:
                st.session_state[CLAVE_MOSTRAR] = agregar_elegida(
                    st.session_state.get(CLAVE_MOSTRAR, []), codigo,
                )

            def _abrir_todas() -> None:
                st.session_state[CLAVE_MOSTRAR] = list(_opciones_mostrar)

            def _cerrar_todas() -> None:
                st.session_state[CLAVE_MOSTRAR] = []

            _bc1, _bc2, _bc3 = st.columns([1, 1, 4])
            with _bc1:
                st.button(
                    "📖 Abrir todas", key="dict_open_all",
                    on_click=_abrir_todas,
                )
            with _bc2:
                st.button(
                    "📕 Cerrar todas", key="dict_close_all",
                    on_click=_cerrar_todas,
                )
            with _bc3:
                _elegidas = st.multiselect(
                    "Carreras a mostrar",
                    options=_opciones_mostrar,
                    format_func=lambda c: (
                        "🔗 Comunes" if c == COMUNES
                        else f"🎓 {c} · {carrera_nombres.get(c, c)}"
                    ),
                    key=CLAVE_MOSTRAR,
                    placeholder="Elegí las carreras que querés ver",
                    help=(
                        "Sólo se dibujan las carreras elegidas: así la "
                        "pantalla carga rápido. Las demás quedan como una "
                        "fila con su resumen. Una carrera con cambios sin "
                        "guardar se queda a la vista."
                    ),
                )
            st.session_state["_dict_mostrar_valor"] = list(_elegidas)

            # =========================================================
            # Detección de cambios pendientes (batch)
            # =========================================================
            #
            # Los toggles Activo/Virtual y el selector Recursado NO
            # commitean al instante. Ese diseño se eligió porque
            # Streamlit interrumpe los reruns en curso cuando el usuario
            # hace clicks rápidos en sucesión, lo que cancelaba commits
            # intermedios y hacía "perder" cambios. Acá detectamos diff
            # entre `session_state` y DB para mostrar un panel de
            # "Cambios sin guardar" + botón único para guardarlos.
            #
            # Set de prefijos de keys que monitoreamos.
            _BATCH_PREFIXES = ("virtual_", "rec_mat_")

            def _detectar_pendientes() -> list[dict]:
                """Inspecciona session_state y devuelve la lista de
                cambios pendientes vs DB.

                Cada item:
                  {tipo: 'virtual'|'recursado',
                   dictado_id: str | None (recursado no tiene dictado),
                   materia_codigo: str,
                   nombre: str,
                   actual: str,
                   nuevo: str,
                   key: str}
                """
                pendientes: list[dict] = []
                for _k in list(st.session_state.keys()):
                    if not isinstance(_k, str):
                        continue
                    if not _k.startswith(_BATCH_PREFIXES):
                        continue
                    # Parseo de la key.
                    # virtual_{ns}_{carrera}_{dictado_id}
                    # rec_mat_{ns}_{carrera}_{materia_codigo}
                    parts = _k.split("_")
                    if _k.startswith("virtual_") and len(parts) >= 4:
                        _did = "_".join(parts[3:])
                        _dd = next(
                            (d for d in dictados if d.id == _did), None,
                        )
                        if _dd is None:
                            continue
                        _new_lbl = st.session_state[_k]
                        _curr_lbl = virt_label(_dd.virtual)
                        if _new_lbl != _curr_lbl:
                            pendientes.append({
                                "tipo": "virtual",
                                "dictado_id": _did,
                                "materia_codigo": _dd.materia_codigo,
                                "nombre": (
                                    mat_map[_dd.materia_codigo].nombre
                                    if _dd.materia_codigo in mat_map else ""
                                ),
                                "actual": _curr_lbl,
                                "nuevo": _new_lbl,
                                "key": _k,
                            })
                    elif _k.startswith("rec_mat_") and len(parts) >= 5:
                        _mc = "_".join(parts[4:])
                        _m = mat_map.get(_mc)
                        if _m is None:
                            continue
                        _curr_lbl = rec_label(_m.dicta_recursado)
                        _new_lbl = st.session_state[_k]
                        if _new_lbl != _curr_lbl:
                            pendientes.append({
                                "tipo": "recursado",
                                "dictado_id": None,
                                "materia_codigo": _mc,
                                "nombre": _m.nombre,
                                "actual": _curr_lbl,
                                "nuevo": _new_lbl,
                                "key": _k,
                            })
                # Deduplicar por (tipo, dictado_id|materia_codigo) — cuando
                # una misma materia se renderea en múltiples expanders
                # (ej. modo legacy) o en varios scopes (key_ns), nos
                # quedamos con uno solo. La key es la dimensión que
                # discrimina; deduplicamos por (tipo, target_id).
                _seen: set[tuple] = set()
                _dedup: list[dict] = []
                for p in pendientes:
                    _target = p["dictado_id"] or p["materia_codigo"]
                    _id = (p["tipo"], _target)
                    if _id in _seen:
                        continue
                    _seen.add(_id)
                    _dedup.append(p)
                return _dedup

            _pendientes = _detectar_pendientes()
            # Persistir conteo para guard del próximo render ("Crear
            # dictados" lee este flag al inicio del flujo).
            st.session_state["dict_pending_count"] = len(_pendientes)
            if _pendientes:
                with st.container(border=True):
                    st.markdown(
                        f"### ⏳ Cambios sin guardar ({len(_pendientes)})"
                    )
                    st.caption(
                        "Los selectores de **Recursado de la materia (todos "
                        "los ciclos)** y **Modalidad en este ciclo** **no se "
                        "guardan al instante**: "
                        "se acumulan acá hasta que apretes "
                        "**💾 Guardar**. Esto evita que Streamlit "
                        "pierda cambios cuando hacés clicks rápidos "
                        "consecutivos (cada cambio dispararía un rerun "
                        "que interrumpe el commit anterior)."
                    )
                    _rows_pend = []
                    for p in _pendientes:
                        if p["tipo"] == "recursado":
                            _attr_lbl = "Recursado de la materia (todos los ciclos)"
                            _act = str(p["actual"])
                            _new = str(p["nuevo"])
                        else:
                            _attr_lbl = "Modalidad en este ciclo"
                            # `actual` y `nuevo` son labels del selectbox
                            # de 3 estados (Heredar / Virtual / Presencial).
                            _act = str(p["actual"])
                            _new = str(p["nuevo"])
                        _rows_pend.append({
                            "Materia": (
                                f"{p['materia_codigo']} — {p['nombre']}"
                            ),
                            "Atributo": _attr_lbl,
                            "Actual": _act,
                            "Nuevo": _new,
                        })
                    st.dataframe(
                        _rows_pend,
                        use_container_width=True,
                        hide_index=True,
                    )

                    _ap1, _ap2, _ap3 = st.columns([1.4, 1.4, 4])
                    with _ap1:
                        if st.button(
                            f"💾 Guardar {len(_pendientes)} cambio(s)",
                            type="primary",
                            key="btn_apply_batch_pending",
                        ):
                            _ok = 0
                            _fail: list[str] = []
                            with next(get_session()) as _ds:
                                for p in _pendientes:
                                    try:
                                        if p["tipo"] == "virtual":
                                            # `nuevo` es label del
                                            # selectbox: 3 estados →
                                            # Optional[bool].
                                            _new_v = virt_valor(p["nuevo"])
                                            update_dictado(
                                                _ds, p["dictado_id"],
                                                virtual=_new_v,
                                            )
                                        elif p["tipo"] == "recursado":
                                            _new_val = rec_valor(p["nuevo"])
                                            _m_db = _ds.get(
                                                MateriaDB,
                                                p["materia_codigo"],
                                            )
                                            if _m_db is not None:
                                                _m_db.dicta_recursado = _new_val
                                                _ds.add(_m_db)
                                                _ds.commit()
                                        _ok += 1
                                    except Exception as _e:
                                        _fail.append(
                                            f"{p['materia_codigo']} "
                                            f"({p['tipo']}): {_e}"
                                        )
                            # Limpiar las keys aplicadas + marcar resync
                            # para que el próximo render alinee el resto
                            # del session_state (por las dudas) con DB.
                            for p in _pendientes:
                                st.session_state.pop(p["key"], None)
                                _ciclos_base.pop(p["key"], None)
                            if _fail:
                                st.error(
                                    f"{_ok} aplicados, {len(_fail)} con "
                                    "error:\n" + "\n".join(_fail)
                                )
                            else:
                                st.toast(
                                    f"✅ {_ok} cambio(s) aplicados."
                                )
                            st.rerun()
                    with _ap2:
                        if st.button(
                            "↩️ Descartar",
                            key="btn_discard_batch_pending",
                            help=(
                                "Limpia el session_state de los widgets "
                                "modificados, así vuelven a mostrar el "
                                "valor actual de DB."
                            ),
                        ):
                            for p in _pendientes:
                                st.session_state.pop(p["key"], None)
                                _ciclos_base.pop(p["key"], None)
                            st.toast("Cambios descartados.")
                            st.rerun()

            def _resumen_titulo(items: list[dict]) -> str:
                """Resumen del título de un expander: dictados, sin dictado,
                🌐 virtuales y 🔶 excepciones (un dictado con las dos clases
                de excepción cuenta una vez)."""
                _con = [it for it in items if it["dictado"] is not None]
                return resumen_expander(
                    len(_con),
                    len(items) - len(_con),
                    sum(
                        1 for it in _con
                        if es_virtual(it["dictado"].virtual, it["materia"].virtual)
                    ),
                    sum(
                        1 for it in _con
                        if it["materia"].codigo in _drift.codigos_con_excepcion
                    ),
                )

            def _matches(item: dict) -> bool:
                pe = item["pe"]
                mat = item["materia"]
                d = item["dictado"]
                # search
                if _q:
                    qn = _q.strip().lower()
                    if qn not in mat.codigo.lower() and qn not in mat.nombre.lower():
                        return False
                # estado (con/sin dictado). Semántica nueva:
                # existencia = activación.
                if d is not None and "Con dictado" not in _estado:
                    return False
                if d is None and "Sin dictado" not in _estado:
                    return False
                # modalidad: resuelve la jerarquía horario→dictado→materia
                # a nivel materia (sin horarios especificos acá).
                if d is not None:
                    _is_virtual = (
                        d.virtual if d.virtual is not None else mat.virtual
                    )
                else:
                    _is_virtual = mat.virtual
                if _is_virtual and "Virtual" not in _modal:
                    return False
                if not _is_virtual and "Presencial" not in _modal:
                    return False
                # anio
                if pe.anio_plan is not None and pe.anio_plan not in _anios_sel:
                    return False
                # cuatri
                _ck = pe.cuatrimestre_plan or "—"
                if _ck not in _cuatris_sel:
                    return False
                # optativas
                if _opt_filt == "Solo" and not pe.optativa:
                    return False
                if _opt_filt == "Excluir" and pe.optativa:
                    return False
                return True

            # =========================================================
            # Per-carrera expanders
            # =========================================================
            # Auto-save por widget: cada toggle dispara commit + rerun
            # cuando su valor difiere del valor en DB. Funciona porque
            # cada `dictado_id` se renderea **una sola vez** en el run
            # (las exclusivas dentro del expander de su carrera; las
            # comunes en un expander aparte). Eso garantiza que NO hay
            # widgets duplicados leyendo/escribiendo el mismo dictado
            # en el mismo render — lo que antes provocaba race
            # conditions con materias compartidas.

            def _render_item(
                item: dict, carrera_cod: str, *,
                key_ns: str = "exc",
                carreras_label: str | None = None,
            ) -> None:
                """Render one materia row.

                Args:
                    item: dict con materia/pe/dictado/otras.
                    carrera_cod: código de la carrera del expander que
                        está renderando (para keys; para exclusivas es
                        la única carrera; para comunes una representativa).
                    key_ns: namespace de keys de widget. Por default
                        ``"exc"`` (expander por carrera). El expander
                        de comunes pasa ``"com"`` para tener su propio
                        scope.
                    carreras_label: si se pasa, se incluye en la línea
                        de info ("🎓 IA, IM, IS"). Se usa en el expander
                        de comunes; en los expanders por carrera no
                        hace falta porque está implícito.
                """
                mat = item["materia"]
                pe = item["pe"]
                d = item["dictado"]
                # `otras` queda como atributo legacy de items exclusivos
                # (vacío). En items de comunes no existe; usamos
                # `carreras_label` para mostrar las carreras.
                otras = item.get("otras", [])

                # Detectar diff session_state vs DB para mostrar
                # marca de "sin guardar" en el estado. Los selectores son
                # batch: NO guardan al instante; sólo escriben a
                # session_state. Streamlit interrumpe reruns cuando el
                # usuario hace clicks rápidos en sucesión, lo que puede
                # cancelar commits intermedios y hacer "perder" cambios.
                # El batch evita eso porque hay una única transacción al
                # apretar "Guardar" abajo.
                _virtual_key = (
                    f"virtual_{key_ns}_{carrera_cod}_{d.id}"
                    if d is not None else ""
                )
                _rec_key = f"rec_mat_{key_ns}_{carrera_cod}_{mat.codigo}"
                # Dejar cada control con el valor de la base ANTES de
                # crearlo (si ya existía, la pre-pasada de arriba lo
                # concilió). Sin `index=`: el valor sale de session_state.
                reconciliar_widget(
                    st.session_state, _ciclos_base, _rec_key,
                    rec_label(mat.dicta_recursado),
                )
                if d is not None:
                    reconciliar_widget(
                        st.session_state, _ciclos_base, _virtual_key,
                        virt_label(d.virtual),
                    )
                _has_pending = False
                if d is not None and _virtual_key in st.session_state:
                    if st.session_state[_virtual_key] != virt_label(d.virtual):
                        _has_pending = True
                if _rec_key in st.session_state:
                    if st.session_state[_rec_key] != rec_label(mat.dicta_recursado):
                        _has_pending = True

                # Excepciones 🔶: lo del ciclo que se aparta del catálogo.
                _exc_rec = d is not None and mat.codigo in _exc_rec_codes
                _exc_mod = (
                    excepcion_modalidad(d.virtual, mat.virtual)
                    if d is not None else None
                )
                _estado = estado_resumen(
                    d is not None,
                    exc_recursado=_exc_rec, exc_modalidad=bool(_exc_mod),
                    virtual=d is not None and es_virtual(d.virtual, mat.virtual),
                )
                if _has_pending:
                    _estado += " · ⏳ sin guardar"

                _opt = " · 📘 optativa" if pe.optativa else ""
                _anu = " · 📅 anual" if mat.periodo == "anual" else ""
                _anio = f"{pe.anio_plan}°" if pe.anio_plan else "—"
                _cuatri = pe.cuatrimestre_plan or "—"
                _mod_mat = "🌐 virtual" if mat.virtual else "presencial"
                _gris = "color:#888;font-size:0.8em"

                with st.container(border=True):
                    _h1, _h2 = st.columns([5, 3])
                    with _h1:
                        st.markdown(
                            f"**{mat.codigo}** — {mat.nombre}"
                            f"<span style='color:#888'>{_opt}{_anu}</span>",
                            unsafe_allow_html=True,
                        )
                    with _h2:
                        st.markdown(
                            f"<div style='text-align:right'>{_estado}</div>",
                            unsafe_allow_html=True,
                        )
                    _cat, _cic = st.columns([1, 1.25])

                    # ---- 📚 Catálogo de la materia (vale para todos los ciclos)
                    with _cat:
                        with st.container(border=True):
                            st.markdown(
                                f"<span style='{_gris}'>📚 CATÁLOGO DE LA "
                                "MATERIA · todos los ciclos</span>",
                                unsafe_allow_html=True,
                            )
                            _linea = (
                                f"Año <b>{_anio}</b> · <b>{_cuatri}</b> · "
                                f"<b>{mat.horas_semanales or '—'}</b> h/sem · "
                                f"{_mod_mat}"
                            )
                            if carreras_label:
                                _linea += f" · 🎓 {carreras_label}"
                            st.markdown(
                                f"<span style='font-size:0.9em'>{_linea}</span>",
                                unsafe_allow_html=True,
                            )
                            # Recursado de la materia (3 estados). Sin guardar
                            # acá: el valor queda en session_state[_rec_key]
                            # y se guarda desde el botón "Guardar" abajo.
                            st.selectbox(
                                "Recursado",
                                options=REC_OPCIONES,
                                key=_rec_key,
                                help=(
                                    "¿Se dicta también en el cuatrimestre que "
                                    "no le corresponde? Dato de la MATERIA: "
                                    "vale para todos los ciclos. Como la "
                                    "carrera: lo decide la carrera. Sí / No: "
                                    "lo fuerza para esta materia. Se guarda "
                                    "con 💾 Guardar y no crea ni borra "
                                    "dictados de este ciclo."
                                ),
                            )

                    # ---- 📆 En este ciclo (vale sólo para este ciclo)
                    with _cic:
                        with st.container(border=True):
                            st.markdown(
                                f"<span style='{_gris}'>📆 EN ESTE CICLO · "
                                f"{sel_ciclo_dict}</span>",
                                unsafe_allow_html=True,
                            )
                            _bandas = []
                            if _exc_rec:
                                _bandas.append(EXCEPCION_RECURSADO)
                            if _exc_mod:
                                _bandas.append(_exc_mod)
                            for _b in _bandas:
                                st.markdown(
                                    "<div style='background:#fff4e5;"
                                    "border-left:4px solid #f0a030;"
                                    "padding:3px 8px;border-radius:4px;"
                                    "color:#7a4a00;font-size:0.85em;"
                                    "margin-bottom:4px'>🔶 <b>Excepción:</b> "
                                    f"{_b}</div>",
                                    unsafe_allow_html=True,
                                )

                            if d is not None:
                                if not _bandas:
                                    st.markdown(
                                        "<span style='font-size:0.9em'>Se "
                                        "dicta en este ciclo.</span>",
                                        unsafe_allow_html=True,
                                    )
                                _m1, _m2 = st.columns([1.2, 1])
                                with _m1:
                                    st.selectbox(
                                        "Modalidad",
                                        options=VIRT_OPCIONES,
                                        key=_virtual_key,
                                        help=(
                                            "Dato de ESTE CICLO. Como la "
                                            "materia: usa la modalidad de la "
                                            "materia. Virtual / Presencial: la "
                                            "fuerza sólo en este ciclo (queda "
                                            "marcado como 🔶 excepción). Se "
                                            "guarda con 💾 Guardar."
                                        ),
                                    )
                                with _m2:
                                    # Spacer del alto de la label del selector
                                    # vecino para alinear el botón.
                                    st.markdown(
                                        "<div style='height:1.7em'></div>",
                                        unsafe_allow_html=True,
                                    )
                                    if st.button(
                                        "🗑️ Borrar dictado",
                                        key=(
                                            f"btn_borrar_{key_ns}_"
                                            f"{carrera_cod}_{d.id}"
                                        ),
                                        help=(
                                            "Borra el dictado de este ciclo. "
                                            "Si la materia debería dictarse, "
                                            "vuelve a aparecer como faltante "
                                            "en el panel de arriba."
                                        ),
                                        use_container_width=True,
                                    ):
                                        with next(get_session()) as _bs:
                                            borrar_dictado_de_ciclo(
                                                _bs, sel_ciclo_dict, d.id,
                                            )
                                        st.toast(f"🗑️ Dictado borrado: {mat.codigo}")
                                        st.rerun()
                            else:
                                # Materia del plan sin dictado. Puede ser
                                # que Recursado diga que se dicta (falta
                                # crearlo) o que diga que no (crearlo es una
                                # excepción, y queda marcada 🔶).
                                _corresponde = mat.codigo in _to_create_codes
                                _sm_razon = skipped_razones.get(mat.codigo, "")
                                st.markdown(
                                    "<span style='font-size:0.9em'>"
                                    + (
                                        "Todavía no existe el dictado."
                                        if _corresponde else
                                        "Según Recursado no se dicta en este "
                                        "cuatrimestre."
                                    ) + "</span>",
                                    unsafe_allow_html=True,
                                )
                                if _sm_razon and not carreras_label:
                                    st.caption(_sm_razon)
                                if st.button(
                                    "✅ Crear dictado" if _corresponde
                                    else "🔶 Crear como excepción",
                                    key=(
                                        f"btn_crear_excep_{key_ns}_"
                                        f"{carrera_cod}_{mat.codigo}"
                                    ),
                                    type="primary" if _corresponde else "secondary",
                                    help=(
                                        f"Crea el dictado de esta materia en "
                                        f"{sel_ciclo_dict}." if _corresponde else
                                        "Crea el dictado aunque Recursado diga "
                                        "que no se dicta en este cuatrimestre: "
                                        "queda marcado como 🔶 excepción."
                                    ),
                                    use_container_width=True,
                                ):
                                    from src.services.change_log_service import (
                                        change_context,
                                    )
                                    with next(get_session()) as _cs:
                                        with change_context(
                                            origin="ui:ciclos",
                                            reason=(
                                                f"Crear dictado "
                                                f"{'' if _corresponde else 'como excepción '}"
                                                f"({mat.codigo}) desde la "
                                                f"grilla del ciclo "
                                                f"{sel_ciclo_dict}"
                                            ),
                                        ):
                                            _created = create_dictado_for_materia(
                                                _cs, sel_ciclo_dict, mat.codigo,
                                            )
                                    if _created is not None:
                                        st.toast(
                                            f"✅ Dictado creado: {mat.codigo}"
                                            if _corresponde else
                                            f"🔶 {mat.codigo}: creado como "
                                            "excepción (Recursado dice que no "
                                            "se dicta en este cuatrimestre)."
                                        )
                                        st.rerun()
                                    else:
                                        st.error(
                                            "No se pudo crear el dictado. "
                                            "Verificá que la materia esté en "
                                            "el plan asignado al ciclo."
                                        )

            def _titulo_carrera(carrera_cod: str) -> str:
                _filt = [it for it in items_by_carrera[carrera_cod] if _matches(it)]
                return (
                    f"🎓 {carrera_cod} · {carrera_nombres.get(carrera_cod, carrera_cod)}"
                    f" — {_resumen_titulo(_filt)}"
                )

            def _titulo_comunes(carreras_sel: set) -> str:
                _filt = [
                    it for it in items_comunes_by_mat.values()
                    if _matches(it) and (set(it["carreras"]) & carreras_sel)
                ]
                return f"🔗 Comunes — {_resumen_titulo(_filt)}"

            # Carreras que se dibujan: las elegidas y las que tienen
            # cambios sin guardar (si no se dibujaran, Streamlit tiraría
            # el valor de sus selectores y el cambio se perdería).
            _dibujar = carreras_a_dibujar(
                _elegidas,
                carreras_con_pendientes(p["key"] for p in _pendientes),
            )

            def _fila_cerrada(titulo: str, codigo: str) -> None:
                """Una carrera sin dibujar: su resumen y un botón Abrir."""
                with st.container(border=True):
                    _fc_t, _fc_b = st.columns([5, 1], vertical_alignment="center")
                    _fc_t.markdown(f"**{titulo}**")
                    _fc_b.button(
                        "📂 Abrir", key=f"dict_abrir_{codigo}",
                        on_click=_abrir_una, args=(codigo,),
                        use_container_width=True,
                    )

            for carrera_cod in sorted(items_by_carrera.keys()):
                carrera_nombre = carrera_nombres.get(carrera_cod, carrera_cod)
                items = items_by_carrera[carrera_cod]
                # filter
                items_filt = [it for it in items if _matches(it)]
                _hdr = _titulo_carrera(carrera_cod)

                if carrera_cod not in _dibujar:
                    _fila_cerrada(_hdr, carrera_cod)
                    continue
                with st.expander(_hdr, expanded=True):
                    # =================================================
                    # Configuración de la carrera (editable inline)
                    # =================================================
                    _carr = carrera_objs.get(carrera_cod)
                    if _carr is not None:
                        with st.container(border=True):
                            st.markdown("**⚙️ Configuración**")
                            _cc1, _cc2 = st.columns(2)
                            with _cc1:
                                # Este control escribe al instante cuando
                                # difiere de la base: se concilia antes de
                                # crearlo para que muestre la base y un
                                # valor viejo no la pise.
                                _tk = f"cfg_carr_rec_{carrera_cod}"
                                reconciliar_widget(
                                    st.session_state, _ciclos_base, _tk,
                                    _carr.dicta_recursado,
                                )
                                _new_rec = st.toggle(
                                    "🎓 La carrera dicta recursado",
                                    key=_tk,
                                    help=(
                                        "Atributo de la CARRERA: vale para "
                                        "todos los ciclos y se guarda al "
                                        "instante. Si está activo, se crean "
                                        "los dictados de todas sus materias "
                                        "(también las del cuatri opuesto). Si "
                                        "está apagado, las del cuatri opuesto "
                                        "al del ciclo no se crean (salvo las "
                                        "compartidas con otras carreras, o "
                                        "las que tengan marcado un recursado "
                                        "propio, que prevalece)."
                                    ),
                                )
                                if _new_rec != _carr.dicta_recursado:
                                    with next(get_session()) as _ds:
                                        _c_db = _ds.get(CarreraDB, carrera_cod)
                                        if _c_db:
                                            _c_db.dicta_recursado = _new_rec
                                            _ds.add(_c_db)
                                            _ds.commit()
                                    st.toast(
                                        f"{carrera_cod}: La carrera dicta "
                                        f"recursado = {'Sí' if _new_rec else 'No'} "
                                        "(todos los ciclos). Mirá el panel de "
                                        "arriba: ahí se ve qué dictados "
                                        "faltan o son excepciones."
                                    )
                                    st.rerun()
                            with _cc2:
                                _avail = _available_pvs_by_carrera.get(carrera_cod, [])
                                _curr_pv_id = _current_pv_by_carrera.get(carrera_cod)
                                if len(_avail) > 1:
                                    _pv_options = {pv.id: pv.nombre for pv in _avail}
                                    # Igual que el interruptor: se concilia
                                    # antes de crearlo (un valor viejo
                                    # dispararía un cambio de plan, con
                                    # borrado de huérfanos).
                                    _pk = f"cfg_carr_pv_{carrera_cod}"
                                    if _curr_pv_id in _pv_options:
                                        reconciliar_widget(
                                            st.session_state, _ciclos_base,
                                            _pk, _curr_pv_id,
                                        )
                                    _new_pv = st.selectbox(
                                        "Plan asignado al ciclo",
                                        options=list(_pv_options.keys()),
                                        format_func=lambda x: _pv_options[x],
                                        key=_pk,
                                        help=(
                                            "Cambiar la versión del plan asignada "
                                            "a esta carrera en este ciclo. Las "
                                            "materias del plan nuevo pueden diferir; "
                                            "el panel de arriba muestra qué dictados "
                                            "faltan o sobran."
                                        ),
                                    )
                                    if _curr_pv_id and _new_pv != _curr_pv_id:
                                        with next(get_session()) as _ds:
                                            _ok = swap_plan_version_for_ciclo(
                                                _ds, sel_ciclo_dict,
                                                carrera_cod, _new_pv,
                                            )
                                        if _ok:
                                            st.toast(
                                                f"Plan de {carrera_cod} cambiado. "
                                                "El panel de arriba muestra qué dictados "
                                                "faltan o sobran."
                                            )
                                            st.rerun()
                                elif _avail:
                                    st.caption(
                                        f"Plan: **{_avail[0].nombre}** "
                                        "(única versión disponible)"
                                    )
                                else:
                                    st.caption("Sin versiones de plan.")

                    if not items_filt:
                        st.caption("No hay materias que cumplan los filtros.")
                        continue

                    # Split obligatorias / optativas
                    obligatorias = [
                        it for it in items_filt if not it["pe"].optativa
                    ]
                    optativas = [it for it in items_filt if it["pe"].optativa]

                    # Agrupamos obligatorias y optativas en
                    # expanders separados para reducir el largo de
                    # la pantalla y que el usuario pueda enfocarse
                    # en un grupo por vez. Ambos abiertos por
                    # default si hay contenido; sólo se colapsan
                    # cuando el otro está vacío para no dejar
                    # espacio muerto.
                    if obligatorias:
                        obligatorias.sort(key=lambda it: (
                            it["pe"].anio_plan or 99,
                            it["pe"].cuatrimestre_plan or "",
                            it["materia"].codigo,
                        ))
                        with st.expander(
                            f"📘 Obligatorias ({len(obligatorias)})",
                            expanded=True,
                        ):
                            for it in obligatorias:
                                _render_item(it, carrera_cod)

                    if optativas:
                        optativas.sort(key=lambda it: (
                            it["pe"].anio_plan or 99,
                            it["materia"].codigo,
                        ))
                        with st.expander(
                            f"📗 Optativas ({len(optativas)})",
                            expanded=not obligatorias,
                        ):
                            for it in optativas:
                                _render_item(it, carrera_cod)

            # =========================================================
            # Expander de Comunes (materias compartidas entre 2+ carreras)
            # =========================================================
            #
            # Las comunes se renderean una vez sola, con su propio set
            # de filtros (incluye un filtro extra por carrera: si elegís
            # "Industrial" + "Mecánica", se muestran las comunes que
            # pertenecen a *cualquiera* de las dos — lógica OR).
            #
            # Diseño: una sola entrada por materia (no por carrera),
            # garantizando que cada `dictado_id` se renderea una sola
            # vez por run. Esto elimina las race conditions entre
            # widgets duplicados que existían cuando renderábamos la
            # misma materia compartida en cada carrera donde aparecía.
            if items_comunes_by_mat:
                _items_comunes = list(items_comunes_by_mat.values())
                # Filtros base (los del top) + filtro por carrera
                # exclusivo del expander de Comunes.
                _all_carreras_de_comunes = sorted({
                    cc for it in _items_comunes
                    for cc in it["carreras"]
                })
                if COMUNES in _dibujar:
                    _carreras_de_comunes_filt = st.multiselect(
                        "Filtrar comunes por carrera (lógica O — pertenece a "
                        "cualquiera de las elegidas)",
                        options=_all_carreras_de_comunes,
                        default=_all_carreras_de_comunes,
                        format_func=lambda cc: (
                            f"{cc} — {carrera_nombres.get(cc, cc)}"
                        ),
                        key="dict_com_carreras_filt",
                        help=(
                            "Sólo muestra materias comunes que pertenecen "
                            "al menos a una de las carreras seleccionadas. "
                            "Combinable con los demás filtros de arriba."
                        ),
                    )
                    _carr_filt_set = set(_carreras_de_comunes_filt)
                else:
                    _carr_filt_set = set(_all_carreras_de_comunes)

                # Aplicamos los filtros generales + el de carrera específico.
                _items_comunes_filt = [
                    it for it in _items_comunes
                    if _matches(it)
                    and (set(it["carreras"]) & _carr_filt_set)
                ]

                _n_obl = sum(
                    1 for it in _items_comunes_filt if not it["pe"].optativa
                )
                _n_opt = sum(
                    1 for it in _items_comunes_filt if it["pe"].optativa
                )
                _hdr_com = _titulo_comunes(_carr_filt_set)
                if COMUNES not in _dibujar:
                    _fila_cerrada(_hdr_com, COMUNES)
                else:
                    with st.expander(_hdr_com, expanded=True):
                        st.caption(
                            "Materias compartidas entre dos o más carreras "
                            "del ciclo. Al ser un único `DictadoDB` por "
                            "materia, los toggles aquí afectan a todas las "
                            "carreras donde la materia aparece. "
                            f"Total sin filtrar: {len(_items_comunes)} "
                            f"materia(s) · obligatorias: {_n_obl} · "
                            f"optativas: {_n_opt}."
                        )

                        if not _items_comunes_filt:
                            st.caption(
                                "No hay materias comunes que cumplan los filtros."
                            )
                        else:
                            # Split obligatorias / optativas
                            _obl = [
                                it for it in _items_comunes_filt
                                if not it["pe"].optativa
                            ]
                            _opt = [
                                it for it in _items_comunes_filt
                                if it["pe"].optativa
                            ]

                            if _obl:
                                _obl.sort(key=lambda it: (
                                    it["pe"].anio_plan or 99,
                                    it["pe"].cuatrimestre_plan or "",
                                    it["materia"].codigo,
                                ))
                                with st.expander(
                                    f"📘 Obligatorias ({len(_obl)})",
                                    expanded=True,
                                ):
                                    for it in _obl:
                                        _render_item(
                                            it,
                                            carrera_cod=it["carreras"][0],
                                            key_ns="com",
                                            carreras_label=(
                                                ", ".join(it["carreras"])
                                            ),
                                        )

                            if _opt:
                                _opt.sort(key=lambda it: (
                                    it["pe"].anio_plan or 99,
                                    it["materia"].codigo,
                                ))
                                with st.expander(
                                    f"📗 Optativas ({len(_opt)})",
                                    expanded=not _obl,
                                ):
                                    for it in _opt:
                                        _render_item(
                                            it,
                                            carrera_cod=it["carreras"][0],
                                            key_ns="com",
                                            carreras_label=(
                                                ", ".join(it["carreras"])
                                            ),
                                        )

            # Nota: ya no hay batch save. Los toggles Activo/Virtual
            # se persisten on-change. El toggle Activo además registra
            # un override manual que sobrevive a "Crear dictados según
            # reglas" (salvo que se active "Pisar overrides").
