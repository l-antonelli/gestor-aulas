"""Gestion de Ciclos Lectivos - Creacion de ciclos y dictados."""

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
from src.services.dictado_service import (
    borrar_dictado_de_ciclo,
    create_dictado_for_materia,
    create_dictados_for_ciclo,
    get_dictados_for_ciclo,
    get_drift_summary,
    get_skipped_materias_for_ciclo,
    sync_dictados_para_ciclo,
    swap_plan_version_for_ciclo,
    update_dictado,
)
from src.services.crud_services import carrera_service
from src.ui.divergencias_panel import render_panel_divergencias
from src.ui.estado_widget import reconciliar_widget

init_db()


def _delete_ciclo_cascade(session: Session, ciclo_id: str) -> None:
    """Elimina un ciclo y todas sus entidades dependientes en orden."""
    # 1. Planificaciones: clases -> horarios -> comisiones -> planificacion
    plans = session.exec(
        select(PlanificacionCursadaDB).where(PlanificacionCursadaDB.ciclo_id == ciclo_id)
    ).all()
    for plan in plans:
        # Clases
        clases = session.exec(select(ClaseDB).where(ClaseDB.plan_cursada_id == plan.id)).all()
        for c in clases:
            session.delete(c)
        # Comisiones y sus horarios
        comisiones = session.exec(select(ComisionDB).where(ComisionDB.plan_cursada_id == plan.id)).all()
        for com in comisiones:
            horarios = session.exec(select(HorarioDB).where(HorarioDB.comision_id == com.id)).all()
            for h in horarios:
                session.delete(h)
            session.delete(com)
        session.delete(plan)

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

    # 2.c) Schedules reales: entries + conflictos ignorados -> schedule.
    for sched in schedules_reales:
        entries = session.exec(
            select(ScheduleEntryDB).where(ScheduleEntryDB.schedule_id == sched.id)
        ).all()
        for e in entries:
            session.delete(e)
        for f in session.exec(
            select(ScheduleIgnoredConflictDB)
            .where(ScheduleIgnoredConflictDB.schedule_id == sched.id)
        ).all():
            session.delete(f)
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
st.title("📆 Gestion de Ciclos Lectivos")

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
                "Anio": c.anio,
                "Cuatrimestre": f"{c.numero}C",
                "Inicio": c.fecha_inicio.strftime("%d/%m/%Y"),
                "Fin": c.fecha_fin.strftime("%d/%m/%Y"),
                "Descripcion": c.descripcion,
            })
        st.dataframe(ciclos_data, use_container_width=True, hide_index=True)
        st.caption(f"Total: {len(ciclos_data)} ciclos")

        st.divider()
        st.subheader("Eliminar Ciclo")
        col1, col2 = st.columns([3, 1])
        with col1:
            ciclo_delete = st.selectbox(
                "Seleccionar ciclo a eliminar",
                options=ciclo_ids,
                key="delete_ciclo"
            )
        with col2:
            st.write("")
            st.write("")
            if st.button("Eliminar", type="secondary", key="btn_delete_ciclo"):
                with next(get_session()) as session:
                    try:
                        _delete_ciclo_cascade(session, ciclo_delete)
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
            anio = st.number_input("Anio", min_value=2020, max_value=2100, value=date.today().year)
            numero = st.selectbox("Cuatrimestre", options=[1, 2], format_func=lambda x: f"{x}C")

        with col2:
            fecha_inicio = st.date_input("Fecha de inicio")
            fecha_fin = st.date_input("Fecha de fin")

        descripcion = st.text_input("Descripcion (opcional)", placeholder="Ej: Cursado regular")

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
            _cfg4.metric("Optativas", _cfg_n_optativas)
            _cfg5.metric(
                "Recursado configurado a mano",
                _cfg_n_override,
                help=(
                    "Cantidad de materias que tienen su regla de "
                    "recursado personalizada (distinta a la de la "
                    "carrera). Se configura desde la lista de abajo."
                ),
            )
            if _cfg_n_no_recursado:
                st.caption(
                    f"⚠️ {_cfg_n_no_recursado} carrera(s) tienen "
                    "'permite recursado' desactivado: las materias "
                    "específicas del cuatrimestre opuesto **no se "
                    "van a crear** cuando toques 'Crear dictados' "
                    "(la razón queda anotada). Podés forzar la "
                    "creación desde el panel de divergencias más "
                    "abajo."
                )
            if _cfg_n_inactive:
                st.caption(
                    f"ℹ️ {_cfg_n_inactive} materia(s) archivadas — "
                    "siguen apareciendo en planes y se crean "
                    "dictados igual."
                )
            st.caption(
                "Modificá la configuración de recursado (a nivel "
                "carrera y a nivel materia) y la versión del plan "
                "de estudio dentro de cada sección de carrera "
                "abajo. Después tocá **🔄 Sincronizar según "
                "reglas** para alinear los dictados con la "
                "configuración actualizada."
            )

            st.divider()

            # --- Create + Sync buttons ---
            st.caption(
                "**Crear Dictados** sólo agrega los que faltan, a partir "
                "del plan de estudio y las reglas de recursado; "
                "nunca borra. Podés apretarlo las veces que quieras: si "
                "ya existen, no los duplica.\n\n"
                "**Sincronizar según reglas** muestra una vista previa "
                "de lo que haría el botón masivo del panel de abajo "
                "(**⚡ Aplicar todo**): crear los que faltan **y borrar "
                "los huérfanos** (dictados de materias que ya no están "
                "en el plan, por ejemplo tras cambiar la versión del "
                "plan). Si hay huérfanos para borrar, pide confirmar."
            )
            # Drift summary: detecta divergencias (to_create, to_delete,
            # rule_says_skip_but_exists). Se muestra como un warning al
            # lado del botón Sincronizar para que el usuario sepa si hay
            # cambios pendientes después de tocar configuración.
            with next(get_session()) as _drift_sess:
                _drift = get_drift_summary(_drift_sess, sel_ciclo_dict)

            _bcol1, _bcol2, _bcol3 = st.columns([1, 1.4, 3])
            with _bcol1:
                _do_create = st.button(
                    "➕ Crear Dictados",
                    type="primary",
                    key="btn_create_dictados",
                )
            with _bcol2:
                _do_recompute = st.button(
                    "🔄 Sincronizar según reglas",
                    key="btn_recompute_dictados",
                    help=(
                        "Compara los dictados existentes contra las reglas "
                        "vigentes y muestra qué se crearía o borraría."
                    ),
                )
            with _bcol3:
                if _drift.is_clean:
                    st.success("✅ Dictados al día con la configuración.")
                else:
                    _drift_parts = []
                    if _drift.to_create:
                        _drift_parts.append(
                            f"➕ {len(_drift.to_create)} sin dictado"
                        )
                    if _drift.to_delete:
                        _drift_parts.append(
                            f"🗑️ {len(_drift.to_delete)} huérfano(s)"
                        )
                    if _drift.rule_says_skip_but_exists:
                        _drift_parts.append(
                            f"⚠️ {len(_drift.rule_says_skip_but_exists)} "
                            "existen pero la regla dice que no"
                        )
                    st.warning(
                        "⚠️ Divergencias: " + " · ".join(_drift_parts)
                        + " · Panel de gestión abajo ↓"
                    )

            # Panel de divergencias con acciones fila-a-fila (Fase 2).
            # Se muestra siempre — cuando no hay divergencias, un banner
            # verde confirma que el ciclo esta alineado.
            with st.container(border=True):
                render_panel_divergencias(sel_ciclo_dict, _drift)

            # Guard: si hay cambios pendientes en batch, bloquear las
            # operaciones globales (Crear Dictados, Sincronizar) que
            # pisarían los toggles. El usuario debe aplicar o descartar
            # primero. Leemos un flag persistido por el render anterior
            # porque en este punto del flujo todavía no se cargaron los
            # dictados (se cargan más abajo).
            _has_pending_for_guard = bool(
                st.session_state.get("dict_pending_count", 0) > 0
            )

            if _do_create:
                if _has_pending_for_guard:
                    st.error(
                        "Tenés cambios pendientes sin aplicar. Apretá "
                        "**💾 Aplicar cambios** abajo o **🚫 Descartar** "
                        "antes de crear/sincronizar dictados."
                    )
                    _do_create = False
            if _do_recompute and _has_pending_for_guard:
                st.error(
                    "Tenés cambios pendientes sin aplicar. Apretá "
                    "**💾 Aplicar cambios** abajo o **🚫 Descartar** "
                    "antes de crear/sincronizar dictados."
                )
                _do_recompute = False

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
                            f"{result.skipped_recursado} omitidos por recursado"
                        )
                    st.success(f"Dictados: {', '.join(msg_parts)}")
                    st.session_state["dict_resync_pending"] = True
                    st.rerun()

            if _do_recompute:
                with next(get_session()) as session:
                    sync = sync_dictados_para_ciclo(
                        session, sel_ciclo_dict, apply=False,
                    )
                st.session_state["dict_sync_preview"] = {
                    "ciclo": sel_ciclo_dict,
                    "to_create": sync.to_create,
                    "to_delete": sync.to_delete,
                    "rule_says_skip_but_exists": sync.rule_says_skip_but_exists,
                }

            # --- Sync preview UI ---
            _sprev = st.session_state.get("dict_sync_preview")
            if _sprev and _sprev.get("ciclo") == sel_ciclo_dict:
                _to_create = _sprev["to_create"]
                _to_delete = _sprev["to_delete"]
                _keep_skip = _sprev.get("rule_says_skip_but_exists", [])
                _n_changes = len(_to_create) + len(_to_delete)
                if _n_changes == 0 and not _keep_skip:
                    st.info("Los dictados del ciclo ya están alineados.")
                    st.session_state.pop("dict_sync_preview", None)
                else:
                    with st.container(border=True):
                        st.markdown(
                            f"**Vista previa de sincronización** — "
                            f"{len(_to_create)} a crear, "
                            f"{len(_to_delete)} a borrar."
                        )
                        if _to_create:
                            with st.expander(
                                f"➕ Materias sin dictado ({len(_to_create)})",
                                expanded=True,
                            ):
                                for it in _to_create:
                                    st.write(
                                        f"- **{it['materia_codigo']}** — "
                                        f"{it['materia_nombre']}"
                                    )
                        if _to_delete:
                            with st.expander(
                                f"🗑️ Dictados huérfanos ({len(_to_delete)})",
                                expanded=True,
                            ):
                                for it in _to_delete:
                                    st.write(
                                        f"- `{it['dictado_codigo']}` "
                                        f"({it['materia_codigo']})"
                                    )
                        if _keep_skip:
                            with st.expander(
                                f"⚠️ Existen pero la regla dice que no "
                                f"({len(_keep_skip)})",
                                expanded=False,
                            ):
                                st.caption(
                                    "Los dejamos como están. Borralos "
                                    "manualmente desde la grilla si "
                                    "querés."
                                )
                                for it in _keep_skip:
                                    st.write(
                                        f"- **{it['materia_codigo']}** — "
                                        f"{it['materia_nombre']}  \n"
                                        f"  _{it['razon']}_"
                                    )
                        _ac1, _ac2, _ = st.columns([1, 1, 3])
                        with _ac1:
                            if st.button(
                                "Aplicar sincronización",
                                type="primary",
                                key="btn_apply_sync",
                                disabled=(_n_changes == 0),
                            ):
                                with next(get_session()) as session:
                                    res = sync_dictados_para_ciclo(
                                        session, sel_ciclo_dict, apply=True,
                                    )
                                st.success(
                                    f"{res.n_changes} cambio(s) aplicado(s)."
                                )
                                st.session_state.pop(
                                    "dict_sync_preview", None,
                                )
                                st.session_state.pop(
                                    "dict_pending_count", None,
                                )
                                st.session_state["dict_resync_pending"] = True
                                st.rerun()
                        with _ac2:
                            if st.button(
                                "Cancelar", key="btn_cancel_sync",
                            ):
                                st.session_state.pop(
                                    "dict_sync_preview", None,
                                )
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
            # Conciliar los controles con la base (valores viejos)
            # =========================================================
            #
            # Un selector con `key` conserva su valor en session_state
            # aunque la base cambie por otro camino (otra sesión, una
            # acción masiva, otra página): Streamlit ignora `index=` si la
            # clave ya existe. Antes eso mostraba el valor viejo y "Aplicar
            # cambios" lo escribía de vuelta pisando el cambio ajeno.
            #
            # Ahora, para cada selector que ya existe, `reconciliar_widget`
            # compara tres valores: el actual del control, el de la base y
            # el de la base que la persona vio (`_ciclos_base`):
            #   - no lo tocó y la base cambió -> se refresca al valor nuevo;
            #   - lo editó y la base no cambió -> pendiente normal;
            #   - lo editó y la base cambió debajo -> conflicto: no se pisa.
            # Tiene que correr ANTES de crear los selectores y de calcular
            # los pendientes. Reemplaza al viejo flag `dict_resync_pending`,
            # que sólo cubría las acciones masivas de esta sesión.
            st.session_state.pop("dict_resync_pending", None)
            _ciclos_base: dict = st.session_state.setdefault("_ciclos_base", {})
            _conflictos: dict[str, tuple] = {}
            _dictado_id_to_db = {d.id: d for d in dictados}
            _materia_to_db = {m.codigo: m for m in mats}
            for _k in list(st.session_state.keys()):
                if not isinstance(_k, str):
                    continue
                if _k.startswith("virtual_"):
                    _d = _dictado_id_to_db.get(_k.rsplit("_", 1)[-1])
                    if _d is None:
                        continue
                    _db_lbl = (
                        "Heredar" if _d.virtual is None
                        else ("Virtual" if _d.virtual else "Presencial")
                    )
                elif _k.startswith("rec_mat_"):
                    # rec_mat_{ns}_{carrera}_{materia_codigo}
                    _parts = _k.split("_", 4)
                    _m = (
                        _materia_to_db.get(_parts[4])
                        if len(_parts) >= 5 else None
                    )
                    if _m is None:
                        continue
                    _db_lbl = (
                        "Según Carrera" if _m.dicta_recursado is None
                        else ("Sí" if _m.dicta_recursado else "No")
                    )
                else:
                    continue
                _visto = _ciclos_base.get(_k)
                if reconciliar_widget(
                    st.session_state, _ciclos_base, _k, _db_lbl,
                ) == "conflicto":
                    _conflictos[_k] = (_visto, _db_lbl)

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
            # `d.virtual` es Optional[bool]; contamos solo overrides
            # explicitos hacia virtual (True). Los que estan en None
            # heredan de la materia y no cuentan como override.
            _n_virtuales_override = sum(
                1 for d in dictados if d.virtual is True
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

            _ms1, _ms2, _ms3 = st.columns(3)
            _ms1.metric("Dictados existentes", _n_dictados)
            _ms2.metric(
                "Marcados como virtuales",
                _n_virtuales_override,
                help=(
                    "Dictados a los que se les marcó "
                    "'virtual = Sí' explícitamente para este "
                    "ciclo. Los que dicen 'Por defecto' heredan "
                    "de la materia y no cuentan acá."
                ),
            )
            _ms3.metric("Optativas", len(_opt_codigos))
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
                    "**Divergencias entre plan y regla** se muestran en "
                    "el panel de arriba con acciones fila-a-fila:\n\n"
                    "- **➕ Materias del plan sin dictado**: la regla "
                    "actual permite crearlas — apretá `[✅ Crear]` (una) "
                    "o el botón masivo del panel (todas) para que "
                    "aparezcan.\n"
                    "- **🗑️ Dictados huérfanos**: existen pero la materia "
                    "ya no está en el plan del ciclo.\n"
                    "- **⚠️ Existen pero la regla dice que no**: "
                    "dictados que se crearon a mano (o antes de un "
                    "cambio de política). `[🗑️ Borrar]` para sacarlos "
                    "o `[⬆️ Promover a regla]` para actualizar la "
                    "política.\n\n"
                    "**En la grilla por carrera** cada fila tiene:\n\n"
                    "- 📚 Selector **Recursado (materia)** (Según Carrera "
                    "/ Sí / No): es un atributo de la **materia**, vale "
                    "para **todos los ciclos**, no sólo para éste. "
                    "Cambiarlo no crea ni borra dictados de este ciclo: "
                    "para alinearlos usá **🔄 Sincronizar según reglas**.\n"
                    "- Botón **🗑️ Borrar** para eliminar el dictado del "
                    "ciclo.\n"
                    "- 📆 Selector **Virtual (este ciclo)** de 3 estados "
                    "(Heredar / Virtual / Presencial): es un atributo "
                    "del **dictado**, vale **sólo para este ciclo**. Los "
                    "horarios individuales pueden también ser marcados "
                    "como virtuales desde la grilla del plan.\n\n"
                    "**Tu cambio se guarda distinto según el control:** "
                    "los selectores de Recursado y Virtual quedan como "
                    "*cambios pendientes* hasta que apretes **💾 Aplicar**; "
                    "los botones del panel y el interruptor de la carrera "
                    "se guardan al instante."
                )

            st.caption(
                "📚 **Recursado (materia)** es un atributo de la materia: "
                "vale para **todos los ciclos**. 📆 **Virtual (este "
                "ciclo)** es del dictado: vale **sólo para este ciclo**."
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

            # Botones para abrir / cerrar todas las secciones.
            _bc1, _bc2, _bc3 = st.columns([1, 1, 4])
            with _bc1:
                if st.button(
                    "📖 Abrir todas", key="dict_open_all",
                ):
                    st.session_state["dict_force_open"] = True
                    st.rerun()
            with _bc2:
                if st.button(
                    "📕 Cerrar todas", key="dict_close_all",
                ):
                    st.session_state["dict_force_open"] = False
                    st.rerun()
            _force_state = st.session_state.get("dict_force_open")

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
            # "Cambios pendientes" + botón único de aplicación.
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
                        _curr_lbl = (
                            "Heredar" if _dd.virtual is None
                            else ("Virtual" if _dd.virtual else "Presencial")
                        )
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
                                "conflicto": _k in _conflictos,
                            })
                    elif _k.startswith("rec_mat_") and len(parts) >= 5:
                        _mc = "_".join(parts[4:])
                        _m = mat_map.get(_mc)
                        if _m is None:
                            continue
                        _curr_lbl = (
                            "Según Carrera" if _m.dicta_recursado is None
                            else ("Sí" if _m.dicta_recursado else "No")
                        )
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
                                "conflicto": _k in _conflictos,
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
            # Persistir conteo para guard del próximo render (Recalcular
            # / Crear Dictados leen este flag al inicio del flujo).
            st.session_state["dict_pending_count"] = len(_pendientes)
            if _pendientes:
                with st.container(border=True):
                    st.markdown(
                        f"### ⏳ Cambios pendientes ({len(_pendientes)})"
                    )
                    st.caption(
                        "Los selectores de **Recursado (materia, todos los "
                        "ciclos)** y **Virtual (sólo este ciclo)** **no se "
                        "aplican al instante**: "
                        "se acumulan acá hasta que apretes "
                        "**💾 Aplicar cambios**. Esto evita que Streamlit "
                        "pierda cambios cuando hacés clicks rápidos "
                        "consecutivos (cada cambio dispararía un rerun "
                        "que interrumpe el commit anterior)."
                    )
                    _rows_pend = []
                    for p in _pendientes:
                        if p["tipo"] == "recursado":
                            _attr_lbl = "Recursado (materia, todos los ciclos)"
                            _act = str(p["actual"])
                            _new = str(p["nuevo"])
                        else:
                            _attr_lbl = "Virtual (sólo este ciclo)"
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
                            "Estado": (
                                "⚠️ cambió en la base: no se aplica"
                                if p.get("conflicto") else "Pendiente"
                            ),
                        })
                    _n_conf = sum(1 for p in _pendientes if p.get("conflicto"))
                    if _n_conf:
                        st.warning(
                            f"⚠️ {_n_conf} cambio(s) tuyo(s) chocan con algo "
                            "que cambió en la base desde que abriste la "
                            "página (otra sesión u otra pantalla). No se "
                            "van a aplicar, para no pisar ese cambio: al "
                            "apretar el botón el selector vuelve al valor "
                            "actual de la base. Si todavía lo querés, "
                            "elegilo de nuevo y aplicá."
                        )
                    st.dataframe(
                        _rows_pend,
                        use_container_width=True,
                        hide_index=True,
                    )

                    _ap1, _ap2, _ap3 = st.columns([1.4, 1.4, 4])
                    with _ap1:
                        if st.button(
                            f"💾 Aplicar {len(_pendientes)} cambio(s)",
                            type="primary",
                            key="btn_apply_batch_pending",
                        ):
                            _ok = 0
                            _fail: list[str] = []
                            _chocan: list[dict] = []
                            with next(get_session()) as _ds:
                                for p in _pendientes:
                                    # Choque con otra sesión: no se pisa.
                                    if p.get("conflicto"):
                                        _chocan.append(p)
                                        continue
                                    try:
                                        if p["tipo"] == "virtual":
                                            # `nuevo` es label del
                                            # selectbox: 3 estados →
                                            # Optional[bool].
                                            _new_v = (
                                                None if p["nuevo"] == "Heredar"
                                                else (
                                                    True if p["nuevo"] == "Virtual"
                                                    else False
                                                )
                                            )
                                            # Re-lectura justo antes de
                                            # escribir: si cambió desde
                                            # que se armó la lista, no se
                                            # pisa.
                                            _dd_now = _ds.get(
                                                DictadoDB, p["dictado_id"],
                                            )
                                            _lbl_now = (
                                                "Heredar" if _dd_now is None
                                                or _dd_now.virtual is None
                                                else (
                                                    "Virtual"
                                                    if _dd_now.virtual
                                                    else "Presencial"
                                                )
                                            )
                                            if _lbl_now != p["actual"]:
                                                _chocan.append(p)
                                                continue
                                            update_dictado(
                                                _ds, p["dictado_id"],
                                                virtual=_new_v,
                                            )
                                        elif p["tipo"] == "recursado":
                                            _new_val = (
                                                None if p["nuevo"] == "Según Carrera"
                                                else (
                                                    True if p["nuevo"] == "Sí"
                                                    else False
                                                )
                                            )
                                            _m_db = _ds.get(
                                                MateriaDB,
                                                p["materia_codigo"],
                                            )
                                            if _m_db is not None:
                                                _lbl_now = (
                                                    "Según Carrera"
                                                    if _m_db.dicta_recursado is None
                                                    else (
                                                        "Sí"
                                                        if _m_db.dicta_recursado
                                                        else "No"
                                                    )
                                                )
                                                if _lbl_now != p["actual"]:
                                                    _chocan.append(p)
                                                    continue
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
                            if _chocan:
                                st.toast(
                                    f"⚠️ {len(_chocan)} cambio(s) no se "
                                    "aplicaron: otra sesión los cambió en la "
                                    "base. Se muestra el valor actual.",
                                )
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
                            "🚫 Descartar cambios",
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

                col_info, col_meta, col_rec, col_activo, col_virtual = st.columns(
                    [4, 1.6, 1.4, 1, 1]
                )

                # Detectar diff session_state vs DB para mostrar
                # marca de "pendiente" en el badge. Los toggles son
                # batch: NO commitean al instante; sólo escriben a
                # session_state. Streamlit interrumpe reruns cuando el
                # usuario hace clicks rápidos en sucesión, lo que puede
                # cancelar commits intermedios y hacer "perder" cambios.
                # El batch evita eso porque hay una única transacción al
                # apretar "Aplicar cambios" abajo.
                _virtual_key = (
                    f"virtual_{key_ns}_{carrera_cod}_{d.id}"
                    if d is not None else ""
                )
                _rec_key = f"rec_mat_{key_ns}_{carrera_cod}_{mat.codigo}"
                # Registrar con qué valor de la base nace cada control (si
                # ya existía, la pre-pasada de arriba lo concilió).
                reconciliar_widget(
                    st.session_state, _ciclos_base, _rec_key,
                    "Según Carrera" if mat.dicta_recursado is None
                    else ("Sí" if mat.dicta_recursado else "No"),
                )
                if d is not None:
                    reconciliar_widget(
                        st.session_state, _ciclos_base, _virtual_key,
                        "Heredar" if d.virtual is None
                        else ("Virtual" if d.virtual else "Presencial"),
                    )
                _has_pending = False
                if d is not None and _virtual_key in st.session_state:
                    _curr_v_lbl = (
                        "Heredar" if d.virtual is None
                        else ("Virtual" if d.virtual else "Presencial")
                    )
                    if st.session_state[_virtual_key] != _curr_v_lbl:
                        _has_pending = True
                if _rec_key in st.session_state:
                    _curr_lbl = (
                        "Según Carrera" if mat.dicta_recursado is None
                        else ("Sí" if mat.dicta_recursado else "No")
                    )
                    if st.session_state[_rec_key] != _curr_lbl:
                        _has_pending = True

                with col_info:
                    # Estado tag
                    if d is None:
                        _badge = "🔘 Sin dictado"
                    else:
                        _badge = "🟢 Con dictado"
                    # Modalidad efectiva a nivel dictado (resuelve
                    # override si lo hay, si no hereda de la materia).
                    if d is not None:
                        _dict_virtual = (
                            d.virtual if d.virtual is not None
                            else mat.virtual
                        )
                    else:
                        _dict_virtual = mat.virtual
                    _virt = " · 🌐 virtual" if _dict_virtual else ""
                    _opt = " · 📘 optativa" if pe.optativa else ""
                    _anu = " · 📅 anual" if mat.periodo == "anual" else ""
                    _pend_marker = (
                        " · <span style='color:#f0ad4e'>⏳ pendiente</span>"
                        if _has_pending else ""
                    )
                    st.markdown(
                        f"**{mat.codigo}** — {mat.nombre}  \n"
                        f"<span style='color:#888;font-size:0.85em'>"
                        f"{_badge}{_virt}{_opt}{_anu}{_pend_marker}"
                        f"</span>",
                        unsafe_allow_html=True,
                    )
                    if carreras_label:
                        # Caso comunes: muestro las carreras donde aparece.
                        st.caption(f"🎓 {carreras_label}")
                    else:
                        # Caso exclusivas: la materia no se comparte; las
                        # comunes ya quedan filtradas a su propio expander.
                        if d is None:
                            _sm_razon = skipped_razones.get(mat.codigo, "")
                            if _sm_razon:
                                st.caption(_sm_razon)

                with col_meta:
                    _anio = f"{pe.anio_plan}°" if pe.anio_plan else "—"
                    _cuatri = pe.cuatrimestre_plan or "—"
                    st.caption(
                        f"Año: **{_anio}** · Cuatri: **{_cuatri}**  \n"
                        f"h/sem: {mat.horas_semanales or '—'}"
                    )

                # Override de dicta_recursado por materia (3 estados).
                # Sin commit aquí: el valor queda en session_state[_rec_key]
                # y se aplica desde el botón "Aplicar cambios" abajo.
                with col_rec:
                    _rec_options = ["Según Carrera", "Sí", "No"]
                    _curr_idx = (
                        0 if mat.dicta_recursado is None
                        else (1 if mat.dicta_recursado else 2)
                    )
                    st.selectbox(
                        "📚 Recursado (materia)",
                        options=_rec_options,
                        index=_curr_idx,
                        key=_rec_key,
                        label_visibility="visible",
                        help=(
                            "Atributo de la MATERIA: vale para todos los "
                            "ciclos, no sólo para éste. Según Carrera: usa "
                            "la regla de la carrera. Sí / No: la fuerza "
                            "para esta materia. Se guarda con 💾 Aplicar "
                            "cambios y no crea ni borra dictados de este "
                            "ciclo."
                        ),
                    )

                if d is not None:
                    # `col_activo` se re-usa como accion "🗑️ Borrar
                    # dictado". Semantica nueva: el dictado existe → se
                    # dicta. Para desactivar hay que borrarlo (queda como
                    # divergencia si la regla dice que deberia existir).
                    with col_activo:
                        # Spacer del alto de la label de los selectboxes
                        # vecinos para que el botón quede alineado con
                        # el input (no con la label).
                        st.markdown(
                            "<div style='height:1.75em'></div>",
                            unsafe_allow_html=True,
                        )
                        if st.button(
                            "🗑️ Borrar",
                            key=(
                                f"btn_borrar_{key_ns}_{carrera_cod}_{d.id}"
                            ),
                            help=(
                                "Borra el dictado del ciclo. Si la regla "
                                "dice que la materia debería dictarse "
                                "quedará como divergencia (aparecerá en "
                                "el panel arriba)."
                            ),
                            use_container_width=True,
                        ):
                            with next(get_session()) as _bs:
                                borrar_dictado_de_ciclo(
                                    _bs, sel_ciclo_dict, d.id,
                                )
                            st.session_state["dict_resync_pending"] = True
                            st.toast(f"🗑️ Dictado borrado: {mat.codigo}")
                            st.rerun()
                    # Toggle Virtual: 3 estados (heredar / si / no) porque
                    # ahora `DictadoDB.virtual` es Optional[bool].
                    with col_virtual:
                        _vir_options = ["Heredar", "Virtual", "Presencial"]
                        _curr_v_idx = (
                            0 if d.virtual is None
                            else (1 if d.virtual else 2)
                        )
                        st.selectbox(
                            "📆 Virtual (este ciclo)",
                            options=_vir_options,
                            index=_curr_v_idx,
                            key=_virtual_key,
                            label_visibility="visible",
                            help=(
                                "Atributo del DICTADO: vale sólo para este "
                                "ciclo. "
                                "Heredar: usa el flag de la materia. "
                                "Virtual: fuerza a virtual sólo en este "
                                "ciclo. Presencial: fuerza a presencial "
                                "aunque la materia sea virtual."
                            ),
                        )
                else:
                    # Materia del plan sin dictado. Puede ser porque:
                    # - la regla la autoriza pero todavía no se creó
                    #   (aparece en panel de divergencias → to_create), o
                    # - la regla dice omitirla (no aparece en
                    #   divergencias). En ese caso ofrecemos crear
                    #   excepcionalmente desde acá; el dictado creado
                    #   aparecerá en `rule_says_skip_but_exists` del
                    #   panel para que quede trazado como excepción.
                    with col_activo:
                        # Spacer para alinear el botón con el selectbox
                        # de `col_rec` (que tiene label visible).
                        st.markdown(
                            "<div style='height:1.75em'></div>",
                            unsafe_allow_html=True,
                        )
                        if st.button(
                            "✅ Crear",
                            key=(
                                f"btn_crear_excep_{key_ns}_{carrera_cod}"
                                f"_{mat.codigo}"
                            ),
                            help=(
                                "Crear dictado excepcional en el ciclo. "
                                "Si la regla actual dice omitirla, "
                                "aparecerá en el panel de divergencias "
                                "como 'existe pero la regla dice que no'."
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
                                        f"Crear dictado excepcional "
                                        f"({mat.codigo}) desde grilla "
                                        f"del ciclo {sel_ciclo_dict}"
                                    ),
                                ):
                                    _created = create_dictado_for_materia(
                                        _cs, sel_ciclo_dict, mat.codigo,
                                    )
                            if _created is not None:
                                st.session_state["dict_resync_pending"] = True
                                st.toast(
                                    f"✅ Dictado creado: {mat.codigo}"
                                )
                                st.rerun()
                            else:
                                st.error(
                                    "No se pudo crear el dictado. "
                                    "Verificá que la materia esté en el "
                                    "plan asignado al ciclo."
                                )
                    with col_virtual:
                        st.caption("—")

            for carrera_cod in sorted(items_by_carrera.keys()):
                carrera_nombre = carrera_nombres.get(carrera_cod, carrera_cod)
                items = items_by_carrera[carrera_cod]
                # filter
                items_filt = [it for it in items if _matches(it)]
                # Header stats: con dictado vs sin dictado.
                n_con = sum(1 for it in items_filt if it["dictado"] is not None)
                n_sd = sum(1 for it in items_filt if it["dictado"] is None)
                _hdr = (
                    f"🎓 {carrera_cod} · {carrera_nombre} — "
                    f"{len(items_filt)} materia(s) "
                    f"(🟢 {n_con} con dictado · 🔘 {n_sd} sin dictado)"
                )

                if _force_state is True:
                    _expanded = True
                elif _force_state is False:
                    _expanded = False
                else:
                    _expanded = True
                with st.expander(_hdr, expanded=_expanded):
                    # =================================================
                    # Configuración de la carrera (editable inline)
                    # =================================================
                    _carr = carrera_objs.get(carrera_cod)
                    if _carr is not None:
                        with st.container(border=True):
                            st.markdown("**⚙️ Configuración**")
                            _cc1, _cc2 = st.columns(2)
                            with _cc1:
                                # Valor viejo en pantalla: este control
                                # escribe al instante cuando difiere de la
                                # base, así que un valor viejo revertiría un
                                # cambio ajeno sin que nadie lo toque.
                                _tk = f"cfg_carr_rec_{carrera_cod}"
                                if reconciliar_widget(
                                    st.session_state, _ciclos_base, _tk,
                                    _carr.dicta_recursado,
                                ) == "conflicto":
                                    st.session_state[_tk] = _carr.dicta_recursado
                                    _ciclos_base[_tk] = _carr.dicta_recursado
                                    st.toast(
                                        f"⚠️ {carrera_cod}: otra sesión cambió "
                                        "'dicta recursado' en la base; se "
                                        "muestra el valor actual."
                                    )
                                _new_rec = st.toggle(
                                    "🎓 Carrera dicta recursado (todos los ciclos)",
                                    value=_carr.dicta_recursado,
                                    key=f"cfg_carr_rec_{carrera_cod}",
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
                                        f"{carrera_cod}: dicta_recursado = "
                                        f"{'Sí' if _new_rec else 'No'}. "
                                        "Vale para todos los ciclos. Apretá "
                                        "🔄 Sincronizar según reglas arriba "
                                        "para alinear dictados existentes."
                                    )
                                    st.rerun()
                            with _cc2:
                                _avail = _available_pvs_by_carrera.get(carrera_cod, [])
                                _curr_pv_id = _current_pv_by_carrera.get(carrera_cod)
                                if len(_avail) > 1:
                                    _pv_options = {pv.id: pv.nombre for pv in _avail}
                                    _pv_idx = (
                                        list(_pv_options.keys()).index(_curr_pv_id)
                                        if _curr_pv_id in _pv_options else 0
                                    )
                                    # Igual que el interruptor: un valor
                                    # viejo dispararía un cambio de plan
                                    # (con borrado de huérfanos) sin que
                                    # nadie lo pida.
                                    _pk = f"cfg_carr_pv_{carrera_cod}"
                                    if reconciliar_widget(
                                        st.session_state, _ciclos_base, _pk,
                                        _curr_pv_id,
                                    ) == "conflicto":
                                        st.session_state[_pk] = _curr_pv_id
                                        _ciclos_base[_pk] = _curr_pv_id
                                        st.toast(
                                            f"⚠️ {carrera_cod}: otra sesión "
                                            "cambió el plan asignado; se "
                                            "muestra el valor actual."
                                        )
                                    _new_pv = st.selectbox(
                                        "Plan asignado al ciclo",
                                        options=list(_pv_options.keys()),
                                        index=_pv_idx,
                                        format_func=lambda x: _pv_options[x],
                                        key=f"cfg_carr_pv_{carrera_cod}",
                                        help=(
                                            "Cambiar la versión del plan asignada "
                                            "a esta carrera en este ciclo. Las "
                                            "materias del plan nuevo pueden diferir; "
                                            "tocá 🔄 Sincronizar según reglas después para alinear."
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
                                                "Apretá 🔄 Sincronizar según reglas arriba."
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

                # Aplicamos los filtros generales + el de carrera específico.
                _items_comunes_filt = [
                    it for it in _items_comunes
                    if _matches(it)
                    and (set(it["carreras"]) & _carr_filt_set)
                ]

                # Stats del header del expander
                _n_obl = sum(
                    1 for it in _items_comunes_filt if not it["pe"].optativa
                )
                _n_opt = sum(
                    1 for it in _items_comunes_filt if it["pe"].optativa
                )
                _n_con = sum(
                    1 for it in _items_comunes_filt
                    if it["dictado"] is not None
                )
                _n_sd = sum(
                    1 for it in _items_comunes_filt
                    if it["dictado"] is None
                )
                _hdr_com = (
                    f"🔗 Comunes — {len(_items_comunes_filt)} materia(s) "
                    f"(🟢 {_n_con} con dictado · 🔘 {_n_sd} sin dictado)"
                )
                if _force_state is True:
                    _expanded_com = True
                elif _force_state is False:
                    _expanded_com = False
                else:
                    _expanded_com = True

                with st.expander(_hdr_com, expanded=_expanded_com):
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
            # un override manual que sobrevive a "Recalcular según
            # reglas" (salvo que se active "Pisar overrides").
