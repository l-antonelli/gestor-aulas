"""Editor de grupos de materias (Streamlit).

Cada grupo declara AMBAS configuraciones de sede (set DURO y lista
BLANDA) simultáneamente. La elección del modo por-grupo se hace en el
panel del asignador (LP), no acá. Este editor sólo maneja qué sedes
componen cada set y qué carreras están asociadas al grupo para el
chequeo de consistencia.

Estructura:

1. Lista de grupos (izquierda) con conteo de materias y warnings.
2. Editor del grupo activo (derecha) en contenedores diferenciados:
   nombre, carreras asociadas, sedes DURO (multiselect), sedes BLANDA
   (lista ordenada con ↑ / ↓ / ✕).
3. Botón "Chequear consistencia" que compara materias exclusivas de
   las carreras asociadas contra las que hay en el grupo.
4. Panel de reasignación con filtros robustos (ubicación curricular,
   atributos, búsqueda por código/nombre con normalización de acentos).
"""

from __future__ import annotations

import unicodedata

import streamlit as st
from sqlmodel import Session, select

from src.database.models import (
    CarreraDB,
    GrupoMateriaCarreraDB,
    GrupoMateriaDB,
    GrupoMateriaSedeDB,
    MateriaDB,
    SedeDB,
)
from src.services.grupo_materia_service import (
    asignar_materia_a_grupo,
    chequear_consistencia_grupo,
    contar_materias_por_grupo,
    create_grupo,
    delete_grupo,
    get_config_grupo,
    get_grupo,
    get_grupo_sin_clasificar,
    get_plan_activo,
    list_grupos,
    list_materias_por_grupo,
    list_materias_sin_clasificar,
    update_grupo,
)


# =============================================================================
# Punto de entrada público
# =============================================================================


def render_grupos_materias_tab(session: Session) -> None:
    """Renderiza el contenido completo de la pestaña Grupos de materias."""
    st.subheader("📦 Grupos de materias")
    st.caption(
        "Un **grupo** agrupa materias que comparten un mismo criterio "
        "de sedes admisibles. Cada materia pertenece a un único grupo. "
        "Cada grupo declara **dos configuraciones** al mismo tiempo: un "
        "**set duro** (sedes admisibles cuando el asignador corre en "
        "modo DURO) y una **lista ordenada blanda** (sedes preferidas "
        "cuando el asignador corre en modo BLANDO). La elección del "
        "modo por-grupo se hace en el panel del asignador."
    )

    sedes_db = list(session.exec(select(SedeDB)).all())
    if not sedes_db:
        st.warning(
            "No hay sedes cargadas. Primero creá al menos una en la "
            "página Aulas → Sedes."
        )
        return

    carreras_db = list(session.exec(select(CarreraDB)).all())
    grupos = list_grupos(session)
    counts = contar_materias_por_grupo(session)

    # Warning global si "Sin clasificar" tiene materias.
    try:
        sc = get_grupo_sin_clasificar(session)
        n_sc = counts.get(sc.id, 0)
        if n_sc > 0:
            st.warning(
                f"⚠️ Hay **{n_sc} materia(s)** en el grupo "
                f"**Sin clasificar**. Reasignalas al grupo correcto "
                "para que el asignador tenga la restricción de sede "
                "bien definida."
            )
    except ValueError:
        st.warning(
            "El grupo 'Sin clasificar' no existe. Reiniciá la app "
            "para que la migración inicial lo cree."
        )

    # Layout vertical: selector arriba (compacto), editor abajo
    # (full-width). Elimina la disparidad de alturas del layout de
    # dos columnas cuando hay muchos grupos y el editor es más corto.
    _render_selector_grupo(session, grupos, counts, sedes_db)
    _render_editor_grupo(session, sedes_db, carreras_db)

    st.divider()
    _render_reasignacion_materias(session, grupos, sedes_db)


# =============================================================================
# Selector de grupo (arriba, compacto)
# =============================================================================


def _render_selector_grupo(
    session: Session,
    grupos: list[GrupoMateriaDB],
    counts: dict[str, int],
    sedes_db: list[SedeDB],
) -> None:
    """Panel superior compacto: dropdown para elegir grupo activo + botón
    para crear uno nuevo. Reemplaza la vista de lista lateral para no
    generar disparidad de alturas contra el editor."""
    with st.container(border=True):
        # Sin clasificar primero, resto alfabético.
        def _sort_key(g: GrupoMateriaDB) -> tuple[int, str]:
            return (0 if g.es_sin_clasificar else 1, g.nombre.lower())

        grupos_ord = sorted(grupos, key=_sort_key)
        if not grupos_ord:
            st.info(
                "No hay grupos cargados. Creá uno con el botón de abajo."
            )
        else:
            labels = []
            for g in grupos_ord:
                prefix = "⚠️ " if g.es_sin_clasificar else "📦 "
                n = counts.get(g.id, 0)
                labels.append(f"{prefix}{g.nombre} · {n} materia(s)")

            seleccionado = st.session_state.get(
                "grupo_materia_seleccionado",
            )
            default_idx = 0
            if seleccionado:
                for i, g in enumerate(grupos_ord):
                    if g.id == seleccionado:
                        default_idx = i
                        break

            col_select, col_new = st.columns([5, 1])
            with col_select:
                elegido = st.selectbox(
                    "Grupo activo",
                    options=list(range(len(labels))),
                    format_func=lambda i: labels[i],
                    index=default_idx,
                    key="grupo_materia_selector",
                    label_visibility="collapsed",
                )
                nuevo_grupo_id = grupos_ord[elegido].id
                # Si el usuario cambió de grupo, limpiamos el estado
                # UI del grupo anterior. Esto evita que ediciones
                # intermedias (blandas reordenadas, sedes agregadas o
                # quitadas sin guardar) queden vivas en session_state
                # y pisen la DB cuando el usuario vuelva al grupo
                # anterior y apriete Guardar sin darse cuenta de que
                # tiene cambios pendientes.
                anterior = st.session_state.get(
                    "grupo_materia_seleccionado",
                )
                if anterior and anterior != nuevo_grupo_id:
                    for _k in (
                        f"grupo_blandas_orden_{anterior}",
                        f"grupo_blandas_orden_{anterior}_source",
                    ):
                        st.session_state.pop(_k, None)
                st.session_state["grupo_materia_seleccionado"] = (
                    nuevo_grupo_id
                )
            with col_new:
                if st.button(
                    "➕ Nuevo",
                    key="btn_crear_grupo_toggle",
                    use_container_width=True,
                ):
                    st.session_state["mostrar_crear_grupo"] = (
                        not st.session_state.get(
                            "mostrar_crear_grupo", False,
                        )
                    )
                    st.rerun()

        if st.session_state.get("mostrar_crear_grupo"):
            st.divider()
            with st.form(key="crear_grupo_form", clear_on_submit=True):
                st.markdown("**Crear grupo nuevo**")
                nuevo_nombre = st.text_input(
                    "Nombre del grupo",
                    placeholder="Ej: Optativas de Sistemas",
                )
                nueva_descripcion = st.text_area(
                    "Descripción",
                    placeholder=(
                        "Explicá brevemente qué materias agrupa y "
                        "con qué criterio agregarle o sacarle "
                        "materias. Opcional."
                    ),
                    height=80,
                )
                sede_names = [s.nombre for s in sedes_db]
                sede_ids_map = {s.nombre: s.id for s in sedes_db}
                c1, c2 = st.columns(2)
                with c1:
                    nuevas_duras = st.multiselect(
                        "Sedes admisibles (modo DURO)",
                        options=sede_names,
                        help=(
                            "Cuando el asignador corre en modo DURO para "
                            "este grupo, sólo se admiten aulas de estas "
                            "sedes. Podés dejarlo vacío y llenarlo después."
                        ),
                    )
                with c2:
                    nuevas_blandas = st.multiselect(
                        "Sedes preferidas (modo BLANDO)",
                        options=sede_names,
                        help=(
                            "Cuando el asignador corre en modo BLANDO, la "
                            "primera sede es la preferida y las siguientes "
                            "son alternativas con costo. Podés reordenar "
                            "después."
                        ),
                    )
                col_ok, col_cancel = st.columns(2)
                with col_ok:
                    submitted = st.form_submit_button(
                        "Crear grupo", type="primary",
                        use_container_width=True,
                    )
                with col_cancel:
                    cancel = st.form_submit_button(
                        "Cancelar", use_container_width=True,
                    )
                if cancel:
                    st.session_state.pop("mostrar_crear_grupo", None)
                    st.rerun()
                if submitted:
                    if not nuevo_nombre.strip():
                        st.error("El nombre no puede quedar vacío.")
                    else:
                        try:
                            create_grupo(
                                session,
                                nuevo_nombre.strip(),
                                descripcion=(
                                    (nueva_descripcion or "").strip()
                                ),
                                sedes_duras=[
                                    sede_ids_map[n] for n in nuevas_duras
                                ],
                                sedes_blandas_ordenadas=[
                                    sede_ids_map[n] for n in nuevas_blandas
                                ],
                            )
                            st.success(f"Grupo '{nuevo_nombre}' creado.")
                            st.session_state.pop(
                                "mostrar_crear_grupo", None,
                            )
                            st.rerun()
                        except ValueError as e:
                            st.error(str(e))


# =============================================================================
# Editor del grupo activo (derecha)
# =============================================================================


def _descartar_cambios_del_grupo(
    grupo_id: str, modo_guardado: str, blandas_order_key: str, blandas_source_key: str,
) -> None:
    """Callback de "↺ Descartar": vuelve la lista blanda y el radio de modo a lo
    que hay en la base."""
    st.session_state.pop(blandas_order_key, None)
    st.session_state.pop(blandas_source_key, None)
    st.session_state[f"grupo_modo_{grupo_id}"] = (
        modo_guardado if modo_guardado in ("DURO", "BLANDO") else "DURO"
    )


def _render_editor_grupo(
    session: Session,
    sedes_db: list[SedeDB],
    carreras_db: list[CarreraDB],
) -> None:
    grupo_id = st.session_state.get("grupo_materia_seleccionado")
    if not grupo_id:
        with st.container(border=True):
            st.info("Seleccioná un grupo de la lista para editarlo.")
        return

    try:
        grupo = get_grupo(session, grupo_id)
    except ValueError:
        with st.container(border=True):
            st.error("El grupo ya no existe.")
        st.session_state.pop("grupo_materia_seleccionado", None)
        return

    cfg = get_config_grupo(session, grupo.id)
    sede_nombre_by_id = {s.id: s.nombre for s in sedes_db}
    sede_id_by_nombre = {s.nombre: s.id for s in sedes_db}
    carrera_nombre_by_codigo = {c.codigo: c.nombre for c in carreras_db}
    carrera_codigo_by_nombre = {c.nombre: c.codigo for c in carreras_db}

    # -------------------------------------------------------------
    # Editor unificado en un solo contenedor con divisores internos.
    # Metadata / DURO / BLANDO conviven en un mismo bloque para no
    # dispersar visualmente. Acciones al pie sin container extra.
    # El chequeo de consistencia queda debajo, en su propio bloque.
    # -------------------------------------------------------------
    with st.container(border=True):
        st.markdown(f"### Editar grupo: **{grupo.nombre}**")
        # -- Metadata --
        nombre_edit = st.text_input(
            "Nombre",
            value=grupo.nombre,
            disabled=grupo.es_sin_clasificar,
            key=f"grupo_nombre_{grupo.id}",
            help=(
                "El grupo 'Sin clasificar' no puede renombrarse."
                if grupo.es_sin_clasificar else None
            ),
        )
        descripcion_edit = st.text_area(
            "Descripción",
            value=grupo.descripcion or "",
            key=f"grupo_desc_{grupo.id}",
            placeholder=(
                "Explicá brevemente qué materias agrupa, por qué "
                "existe el grupo, y con qué criterio agregarle o "
                "sacarle materias. Ej.: 'Ciclo básico común a "
                "todas las ingenierías; se dicta en Pellegrini.'"
            ),
            help=(
                "Texto libre para documentar el criterio del grupo. "
                "Aparece como caption cuando alguien lo consulta "
                "sin entrar a editar."
            ),
            height=100,
        )
        st.divider()
        # -- Asociaciones y chequeos (agrupados) --
        st.markdown("#### 🎯 Asociaciones y chequeos")
        st.caption(
            "Las carreras asociadas definen contra qué planes se "
            "compara el grupo. Los chequeos, al lado, determinan "
            "**qué inconsistencias** se detectan: podés apagar cada "
            "eje selectivamente si tu criterio de agrupación no lo "
            "necesita."
        )
        col_carreras, col_chequeos = st.columns([2, 1])
        with col_carreras:
            carrera_names_actuales = [
                carrera_nombre_by_codigo.get(c, c)
                for c in cfg.carreras_asociadas
            ]
            carreras_seleccionadas_names = st.multiselect(
                "Carreras asociadas",
                options=[c.nombre for c in carreras_db],
                default=carrera_names_actuales,
                key=f"grupo_carreras_{grupo.id}",
                help=(
                    "Carreras a las que 'pertenece' este grupo. No "
                    "dispara sync automático — se usa como referencia "
                    "para el chequeo de consistencia."
                ),
            )
            carreras_seleccionadas = [
                carrera_codigo_by_nombre[n]
                for n in carreras_seleccionadas_names
            ]

        with col_chequeos:
            st.markdown("**Chequeos activos**")
            check_pert = st.toggle(
                "Pertenencia a las asociadas",
                value=grupo.chequear_pertenencia_asociadas,
                key=f"chk_pert_{grupo.id}",
                help=(
                    "Si está ON, se marca como *ajena* toda materia "
                    "del grupo que no aparezca en el plan vigente de "
                    "alguna carrera asociada. En grupos transversales "
                    "(≥ 2 asociadas) el umbral es aparecer en al "
                    "menos 2 asociadas — apagalo si te alcanza con "
                    "que aparezca en 1."
                ),
            )
            check_excl = st.toggle(
                "Exclusividad frente a no asociadas",
                value=grupo.chequear_exclusividad_no_asociadas,
                key=f"chk_excl_{grupo.id}",
                help=(
                    "Si está ON, se marca como *ajena* toda materia "
                    "del grupo que aparezca **además** en el plan "
                    "vigente de alguna carrera **no** asociada. "
                    "Apagalo cuando el grupo tolera materias que "
                    "también aparecen en otras carreras."
                ),
            )
            check_compl = st.toggle(
                "Completitud (detectar faltantes)",
                value=grupo.chequear_completitud,
                key=f"chk_compl_{grupo.id}",
                help=(
                    "Si está ON, el chequeo busca materias que "
                    "corresponden al grupo pero están en otro grupo "
                    "(o sin grupo). Apagalo para ignorar las "
                    "faltantes y validar sólo las ajenas."
                ),
            )

        st.divider()
        # -- Modo con el que el asignador trata al grupo --
        st.markdown("#### 🧭 Modo al asignar")
        modo_edit = st.radio(
            "Modo al asignar",
            options=["DURO", "BLANDO"],
            index=0 if grupo.modo_asignacion != "BLANDO" else 1,
            horizontal=True,
            key=f"grupo_modo_{grupo.id}",
            label_visibility="collapsed",
            help=(
                "El modo que el panel del asignador propone para este grupo. "
                "**DURO**: sólo se admiten las sedes del set duro. "
                "**BLANDO**: no filtra por sede y prefiere la primera de la "
                "lista blanda. En cada corrida se puede cambiar para esa "
                "corrida sola."
            ),
        )

        st.divider()
        # -- Sedes admisibles (modo DURO) --
        st.markdown("#### 🔒 Sedes admisibles (modo DURO)")
        st.caption(
            "Cuando el asignador corre este grupo en modo DURO, sólo "
            "se admiten aulas en estas sedes. El orden no tiene "
            "semántica. Lista vacía = fallback permisivo (todas "
            "admisibles)."
        )
        duras_actuales_names = [
            sede_nombre_by_id.get(s, s) for s in cfg.sedes_duras
        ]
        duras_edit_names = st.multiselect(
            "Sedes en el set DURO",
            options=[s.nombre for s in sedes_db],
            default=duras_actuales_names,
            key=f"grupo_duras_{grupo.id}",
            label_visibility="collapsed",
        )
        duras_edit_ids = [
            sede_id_by_nombre[n] for n in duras_edit_names
        ]

        st.divider()
        # -- Sedes preferidas (modo BLANDO) — lista ordenada --
        st.markdown("#### 🎯 Sedes preferidas (modo BLANDO)")
        st.caption(
            "Cuando el asignador corre este grupo en modo BLANDO, la "
            "**primera** sede es la preferida (cost 0), las **siguientes** "
            "son alternativas con costo `λ_sede_pref` por horario "
            "desplazado. Reordenalas con ↑ / ↓."
        )
        # Re-hidratación: como fingerprint usamos la tupla ordenada de
        # sede_ids que hay HOY en DB. Si esa tupla cambia entre renders
        # (por otro path que tocó la DB, o al abrir el grupo por
        # primera vez), rehidratamos el session_state desde DB. Usar
        # `grupo.id` como fingerprint era un bug: nunca cambiaba
        # después del primer render → si el usuario tocaba las
        # blandas sin guardar y volvía después, el session_state
        # quedaba desincronizado con la DB y el próximo Guardar
        # pisaba lo que estaba persistido.
        blandas_order_key = f"grupo_blandas_orden_{grupo.id}"
        blandas_source_key = f"{blandas_order_key}_source"
        db_fingerprint = tuple(cfg.sedes_blandas_ordenadas)
        if (
            blandas_order_key not in st.session_state
            or st.session_state.get(blandas_source_key) != db_fingerprint
        ):
            st.session_state[blandas_order_key] = list(
                cfg.sedes_blandas_ordenadas
            )
            st.session_state[blandas_source_key] = db_fingerprint
        blandas_local: list[str] = list(
            st.session_state[blandas_order_key]
        )
        blandas_local = [
            s for s in blandas_local if s in sede_nombre_by_id
        ]

        if not blandas_local:
            st.caption(
                "_(Lista vacía — el modo BLANDO no aplica R10 para este "
                "grupo.)_"
            )

        for i, sede_id in enumerate(blandas_local):
            row_cols = st.columns([5, 1, 1, 1])
            etiqueta_pref = " · 🎯 preferida" if i == 0 else ""
            row_cols[0].markdown(
                f"**{i + 1}. {sede_nombre_by_id.get(sede_id, sede_id)}**"
                f"{etiqueta_pref}"
            )
            if row_cols[1].button(
                "↑", key=f"blup_{grupo.id}_{sede_id}",
                disabled=(i == 0),
                help="Mover hacia arriba",
            ):
                blandas_local[i - 1], blandas_local[i] = (
                    blandas_local[i], blandas_local[i - 1]
                )
                st.session_state[blandas_order_key] = blandas_local
                st.rerun()
            if row_cols[2].button(
                "↓", key=f"bldn_{grupo.id}_{sede_id}",
                disabled=(i == len(blandas_local) - 1),
                help="Mover hacia abajo",
            ):
                blandas_local[i], blandas_local[i + 1] = (
                    blandas_local[i + 1], blandas_local[i]
                )
                st.session_state[blandas_order_key] = blandas_local
                st.rerun()
            if row_cols[3].button(
                "✕", key=f"blrm_{grupo.id}_{sede_id}",
                help="Quitar de la lista blanda",
            ):
                blandas_local.remove(sede_id)
                st.session_state[blandas_order_key] = blandas_local
                st.rerun()

        # Agregar sede blanda.
        sedes_no_incluidas = [
            s for s in sedes_db if s.id not in blandas_local
        ]
        if sedes_no_incluidas:
            add_col1, add_col2 = st.columns([3, 1])
            with add_col1:
                add_choice = st.selectbox(
                    "Agregar sede a la lista blanda",
                    options=[s.nombre for s in sedes_no_incluidas],
                    key=f"blad_{grupo.id}",
                    label_visibility="collapsed",
                )
            with add_col2:
                if st.button(
                    "Agregar",
                    key=f"blad_btn_{grupo.id}",
                    use_container_width=True,
                ):
                    blandas_local.append(
                        sede_id_by_nombre[add_choice]
                    )
                    st.session_state[blandas_order_key] = blandas_local
                    st.rerun()
        else:
            st.caption("Todas las sedes ya están en la lista.")

        st.divider()
        # -- Acciones al pie --
        col_save, col_reset, col_delete = st.columns([2, 1, 1])
        with col_save:
            if st.button(
                "💾 Guardar cambios",
                type="primary",
                key=f"save_{grupo.id}",
                use_container_width=True,
            ):
                try:
                    nombre_final = (
                        (nombre_edit or grupo.nombre).strip()
                        or grupo.nombre
                    )
                    update_grupo(
                        session,
                        grupo.id,
                        nombre=nombre_final,
                        descripcion=(descripcion_edit or "").strip(),
                        sedes_duras=duras_edit_ids,
                        sedes_blandas_ordenadas=blandas_local,
                        carreras_asociadas=carreras_seleccionadas,
                        chequear_pertenencia_asociadas=check_pert,
                        chequear_exclusividad_no_asociadas=check_excl,
                        chequear_completitud=check_compl,
                        modo_asignacion=modo_edit,
                    )
                    st.success("Cambios guardados.")
                    st.session_state.pop(blandas_order_key, None)
                    st.session_state.pop(blandas_source_key, None)
                    st.rerun()
                except ValueError as e:
                    st.error(str(e))
        with col_reset:
            # Callback (no `pop` + `st.rerun()`): el navegador reenvía el valor
            # del radio y pisa el borrado de la clave; asignar el valor de la
            # base en el callback sí lo revierte (Streamlit 1.52).
            st.button(
                "↺ Descartar",
                key=f"reset_{grupo.id}",
                use_container_width=True,
                on_click=_descartar_cambios_del_grupo,
                args=(grupo.id, grupo.modo_asignacion, blandas_order_key, blandas_source_key),
            )
        with col_delete:
            tiene_materias = _grupo_tiene_materias(session, grupo.id)
            disabled = grupo.es_sin_clasificar or tiene_materias
            delete_help = (
                "El grupo 'Sin clasificar' no se puede borrar."
                if grupo.es_sin_clasificar else (
                    "Tiene materias asignadas — reasignalas primero."
                    if tiene_materias else "Borrar este grupo."
                )
            )
            if st.button(
                "🗑️ Borrar",
                disabled=disabled,
                help=delete_help,
                key=f"del_{grupo.id}",
                use_container_width=True,
            ):
                try:
                    delete_grupo(session, grupo.id)
                    st.success(f"Grupo '{grupo.nombre}' borrado.")
                    st.session_state.pop(
                        "grupo_materia_seleccionado", None,
                    )
                    st.rerun()
                except ValueError as e:
                    st.error(str(e))

    # -------------------------------------------------------------
    # Chequeo de consistencia (fuera del editor unificado)
    # -------------------------------------------------------------
    _render_chequeo_consistencia(session, grupo, carreras_db)


def _render_chequeo_consistencia(
    session: Session,
    grupo: GrupoMateriaDB,
    carreras_db: list[CarreraDB],  # noqa: ARG001 (reservado para futuros contextos)
) -> None:
    """Panel que muestra dos secciones tras correr el chequeo:

    - **Faltantes**: materias exclusivas de las carreras asociadas
      que todavía no están en el grupo. Botón ➕ para agregarlas.
    - **Ajenas**: materias del grupo que aparecen en el plan
      vigente de una carrera NO asociada y no en las asociadas.
      Botón ➡️ que sugiere mover al grupo asociado a esa carrera
      cuando la sugerencia es unívoca.
    """
    with st.container(border=True):
        st.markdown("#### 🔍 Chequeo de consistencia")
        # Resumen textual de qué ejes están activos para este grupo.
        _ejes: list[str] = []
        if grupo.chequear_pertenencia_asociadas:
            _ejes.append("**pertenencia**")
        if grupo.chequear_exclusividad_no_asociadas:
            _ejes.append("**exclusividad**")
        if grupo.chequear_completitud:
            _ejes.append("**completitud**")
        if _ejes:
            _ejes_txt = ", ".join(_ejes)
            st.caption(
                f"Ejes activos: {_ejes_txt}. Compara las materias del "
                "grupo con los **planes vigentes** de las carreras "
                "asociadas. Podés activar o desactivar cada eje desde "
                "el contenedor **Asociaciones y chequeos** de arriba."
            )
        else:
            st.caption(
                "Todos los ejes están desactivados — el chequeo no va "
                "a reportar faltantes ni ajenas. Activá al menos uno "
                "desde el contenedor **Asociaciones y chequeos** de "
                "arriba para poder validar la consistencia."
            )

        run_key = f"consist_run_{grupo.id}"
        result_key = f"consist_result_{grupo.id}"
        if st.button(
            "🔍 Chequear consistencia",
            key=run_key,
            disabled=False,
        ):
            faltantes, ajenas, warnings = chequear_consistencia_grupo(
                session, grupo.id,
            )
            st.session_state[result_key] = {
                "faltantes": [
                    {
                        "codigo": f.codigo,
                        "nombre": f.nombre,
                        "ubicaciones": [
                            {
                                "carrera": u.carrera_codigo,
                                "anio": u.anio,
                                "cuatri": u.cuatri,
                            }
                            for u in f.ubicaciones
                        ],
                        "grupo_actual_id": f.grupo_actual_id,
                        "grupo_actual_nombre": f.grupo_actual_nombre,
                    }
                    for f in faltantes
                ],
                "ajenas": [
                    {
                        "codigo": a.codigo,
                        "nombre": a.nombre,
                        "carreras_donde_aparece": (
                            a.carreras_donde_aparece
                        ),
                        "sugerencia_grupo_id": a.sugerencia_grupo_id,
                        "sugerencia_grupo_nombre": (
                            a.sugerencia_grupo_nombre
                        ),
                    }
                    for a in ajenas
                ],
                "warnings": warnings,
            }
            st.rerun()

        result = st.session_state.get(result_key)
        if result is None:
            st.caption(
                "_Corré el chequeo para revisar la consistencia del "
                "grupo con los planes vigentes de las carreras "
                "asociadas._"
            )
            return

        for w in result["warnings"]:
            st.info(w)

        faltantes_list = result["faltantes"]
        ajenas_list = result.get("ajenas", [])

        if not faltantes_list and not ajenas_list:
            st.success(
                "El grupo está consistente: todas las materias "
                "exclusivas de las carreras asociadas están acá y "
                "no hay materias ajenas. 🎉"
            )
            return

        # --- Sección: Faltantes ------------------------------------
        if faltantes_list:
            # Explicación adaptada a los ejes activos.
            _base = (
                f"➕ **{len(faltantes_list)} materia(s) faltante(s)**: "
                "corresponderían a este grupo pero están en otro."
            )
            _detalle: list[str] = []
            if grupo.chequear_pertenencia_asociadas:
                _detalle.append(
                    "aparecen en el plan de las asociadas"
                )
            if grupo.chequear_exclusividad_no_asociadas:
                _detalle.append(
                    "no aparecen en carreras no asociadas"
                )
            if _detalle:
                _base += " Criterio: " + " y ".join(_detalle) + "."
            st.warning(_base)
            for i, item in enumerate(faltantes_list):
                row = st.container()
                cols = row.columns([1, 3, 3, 2, 1])
                cols[0].markdown(f"`{item['codigo']}`")
                cols[1].write(item["nombre"])
                # Ubicaciones: una línea por (carrera, año, cuatri).
                _ubis = item.get("ubicaciones", [])
                if _ubis:
                    _lineas = []
                    for u in _ubis:
                        _a = u.get("anio")
                        _c = u.get("cuatri") or "—"
                        if _a is not None:
                            _lineas.append(
                                f"**{u['carrera']}** · {_a}° {_c}"
                            )
                        else:
                            _lineas.append(f"**{u['carrera']}**")
                    cols[2].caption(
                        "Aparece en: " + " · ".join(_lineas)
                    )
                else:
                    cols[2].caption("_Sin ubicaciones_")
                cols[3].caption(
                    f"Ahora en: **{item['grupo_actual_nombre']}**"
                    if item["grupo_actual_nombre"] else
                    "_Sin grupo actual_"
                )
                if cols[4].button(
                    "➕",
                    key=(
                        f"add_faltante_{grupo.id}_{item['codigo']}_{i}"
                    ),
                    help=(
                        f"Agregar {item['codigo']} a este grupo "
                        f"({grupo.nombre})"
                    ),
                ):
                    try:
                        asignar_materia_a_grupo(
                            session, item["codigo"], grupo.id,
                        )
                        st.toast(
                            f"{item['codigo']} agregada a "
                            f"{grupo.nombre}."
                        )
                        st.session_state[result_key]["faltantes"] = [
                            f for f in faltantes_list
                            if f["codigo"] != item["codigo"]
                        ]
                        st.rerun()
                    except ValueError as e:
                        st.error(str(e))

        # --- Sección: Ajenas ---------------------------------------
        if ajenas_list:
            if faltantes_list:
                st.divider()
            _motivos: list[str] = []
            if grupo.chequear_pertenencia_asociadas:
                _motivos.append(
                    "no cumplen la **pertenencia** a las asociadas"
                )
            if grupo.chequear_exclusividad_no_asociadas:
                _motivos.append(
                    "aparecen en el plan de carreras "
                    "**no asociadas**"
                )
            _motivo_txt = (
                " o ".join(_motivos)
                if _motivos else
                "violan los ejes activos del chequeo"
            )
            st.warning(
                f"⚠️ **{len(ajenas_list)} materia(s) ajena(s)**: "
                f"están en este grupo pero {_motivo_txt}. "
                "Verificá si corresponden a este grupo o conviene "
                "moverlas."
            )
            for i, item in enumerate(ajenas_list):
                row = st.container()
                cols = row.columns([1, 3, 3, 2])
                cols[0].markdown(f"`{item['codigo']}`")
                cols[1].write(item["nombre"])
                _carr_txt = ", ".join(item["carreras_donde_aparece"])
                cols[2].caption(
                    f"Aparece en plan de: **{_carr_txt}**"
                )
                # Si hay sugerencia unívoca, botón directo para mover.
                sug_id = item.get("sugerencia_grupo_id")
                sug_nom = item.get("sugerencia_grupo_nombre")
                if sug_id and sug_nom:
                    if cols[3].button(
                        f"➡️ Mover a {sug_nom[:16]}"
                        f"{'…' if len(sug_nom) > 16 else ''}",
                        key=(
                            f"move_ajena_{grupo.id}_"
                            f"{item['codigo']}_{i}"
                        ),
                        help=(
                            f"Mover {item['codigo']} al grupo "
                            f"'{sug_nom}' (asociado a la carrera "
                            f"donde aparece)."
                        ),
                    ):
                        try:
                            asignar_materia_a_grupo(
                                session, item["codigo"], sug_id,
                            )
                            st.toast(
                                f"{item['codigo']} → {sug_nom}."
                            )
                            st.session_state[result_key]["ajenas"] = [
                                a for a in ajenas_list
                                if a["codigo"] != item["codigo"]
                            ]
                            st.rerun()
                        except ValueError as e:
                            st.error(str(e))
                else:
                    cols[3].caption(
                        "_Sin sugerencia unívoca_"
                    )


# =============================================================================
# Reasignación de materias con filtros robustos
# =============================================================================


def _normalizar(texto: str) -> str:
    """Normaliza (lower + saca acentos) para búsqueda tolerante."""
    nfkd = unicodedata.normalize("NFKD", texto)
    return "".join(
        c for c in nfkd if not unicodedata.combining(c)
    ).lower()


def _render_reasignacion_materias(
    session: Session,
    grupos: list[GrupoMateriaDB],
    sedes_db: list[SedeDB],  # noqa: ARG001
) -> None:
    with st.container(border=True):
        st.markdown("### Reasignar materias")
        st.caption(
            "Filtrá el conjunto de materias con los controles de abajo. "
            "Después podés reasignar **todas las que coinciden** desde "
            "el bloque **Acciones**, o **una por una** con el botón "
            "'Reasignar' de cada fila."
        )

        from src.ui.materia_filters import (
            aplicar_materia_filtros,
            render_materia_filtros,
        )

        filtros = render_materia_filtros(
            session,
            key_ns="reasignar",
            incluir_vigencia=False,
            incluir_lab=True,
            incluir_grupo_scope=True,
            ubicacion_default_expanded=True,
        )

        all_materias = list(session.exec(
            select(MateriaDB).order_by(MateriaDB.codigo)  # type: ignore[arg-type]
        ).all())
        materias_filtradas = aplicar_materia_filtros(
            session, all_materias, filtros,
        )

        if not materias_filtradas:
            st.info(
                "Ninguna materia coincide con los filtros. Ajustá los "
                "criterios."
            )
            return

        st.caption(
            f"**{len(materias_filtradas)} materia(s)** que coinciden."
        )

        # Acciones masivas + tabla con Reasignar por fila.
        _render_acciones_masivas(session, materias_filtradas, grupos)
        _render_tabla_reasignacion(session, materias_filtradas, grupos)


def _render_acciones_masivas(
    session: Session,
    materias_filtradas: list[MateriaDB],
    grupos: list[GrupoMateriaDB],
) -> None:
    """Sección 'Acciones' para reasignar en batch todas las materias
    filtradas a un grupo destino. Flujo de dos pasos: primer click
    muestra un aviso de confirmación; segundo click aplica."""
    with st.container(border=True):
        st.markdown("**⚡ Acciones**")
        st.caption(
            "Aplicá el mismo grupo destino a **todas las materias "
            "que coinciden con los filtros** en un solo click."
        )
        grupos_ord = sorted(
            grupos,
            key=lambda g: (
                0 if g.es_sin_clasificar else 1, g.nombre.lower(),
            ),
        )
        grupo_labels_by_id = {
            g.id: (
                f"⚠️ {g.nombre}"
                if g.es_sin_clasificar
                else f"📦 {g.nombre}"
            )
            for g in grupos_ord
        }

        col_dest, col_btn = st.columns([3, 2])
        with col_dest:
            destino_id = st.selectbox(
                "Grupo destino",
                options=[g.id for g in grupos_ord],
                format_func=lambda gid: (
                    grupo_labels_by_id.get(gid) or str(gid)
                ),
                key="acciones_masivas_destino",
                label_visibility="collapsed",
            )

        confirm_key = "acciones_masivas_confirmando"
        confirmando = st.session_state.get(confirm_key, False)

        with col_btn:
            label = (
                f"⚠️ Confirmar ({len(materias_filtradas)})"
                if confirmando else
                f"🚀 Reasignar {len(materias_filtradas)} materia(s)"
            )
            btn_type = "primary" if confirmando else "secondary"
            if st.button(
                label,
                type=btn_type,
                key="acciones_masivas_btn",
                use_container_width=True,
                disabled=not destino_id or not materias_filtradas,
            ):
                if not confirmando:
                    st.session_state[confirm_key] = True
                    st.rerun()
                else:
                    _aplicar_reasignacion_masiva(
                        session, materias_filtradas, destino_id,
                    )
                    st.session_state.pop(confirm_key, None)
                    st.rerun()

        if confirmando:
            destino = next(
                (g for g in grupos_ord if g.id == destino_id), None,
            )
            destino_nombre = destino.nombre if destino else "?"
            st.warning(
                f"Vas a mover **{len(materias_filtradas)} materia(s)** "
                f"al grupo **{destino_nombre}**. "
                "Presioná de nuevo el botón para confirmar."
            )
            if st.button(
                "↺ Cancelar",
                key="acciones_masivas_cancel",
            ):
                st.session_state.pop(confirm_key, None)
                st.rerun()


def _aplicar_reasignacion_masiva(
    session: Session,
    materias: list[MateriaDB],
    destino_grupo_id: str,
) -> None:
    """Aplica reasignación masiva y muestra toast con el resultado."""
    n_ok = 0
    n_skip = 0
    errores: list[str] = []
    for m in materias:
        if m.grupo_id == destino_grupo_id:
            n_skip += 1
            continue
        try:
            asignar_materia_a_grupo(session, m.codigo, destino_grupo_id)
            n_ok += 1
        except ValueError as e:
            errores.append(f"{m.codigo}: {e}")
    if errores:
        st.error(
            f"{len(errores)} error(es): " + "; ".join(errores[:5])
        )
    if n_ok:
        msg = f"{n_ok} materia(s) reasignada(s)."
        if n_skip:
            msg += f" ({n_skip} ya estaban en el destino.)"
        st.toast(msg)
    elif n_skip and not errores:
        st.toast(
            f"Todas las {n_skip} materia(s) ya estaban en el destino."
        )


@st.dialog("Reasignar materia a otro grupo")
def _dialog_reasignar_materia(
    materia_codigo: str,
    materia_nombre: str,
    grupo_actual_nombre: str | None,
    grupos: list[GrupoMateriaDB],
) -> None:
    """Dialog puntual para reasignar una materia individual."""
    st.markdown(f"**`{materia_codigo}`** — {materia_nombre}")
    st.caption(
        f"Grupo actual: **{grupo_actual_nombre or '—'}**. "
        "Elegí el grupo destino:"
    )
    grupos_ord = sorted(
        grupos,
        key=lambda g: (
            0 if g.es_sin_clasificar else 1, g.nombre.lower(),
        ),
    )
    labels = [
        (
            f"⚠️ {g.nombre}"
            if g.es_sin_clasificar else f"📦 {g.nombre}"
        )
        for g in grupos_ord
    ]
    destino_idx = st.selectbox(
        "Grupo destino",
        options=list(range(len(labels))),
        format_func=lambda i: labels[i],
        key=f"dialog_reasign_dest_{materia_codigo}",
    )
    destino_grupo = grupos_ord[destino_idx] if grupos_ord else None
    c_ok, c_cancel = st.columns(2)
    with c_ok:
        if st.button(
            "💾 Confirmar",
            type="primary",
            key=f"dialog_reasign_ok_{materia_codigo}",
            use_container_width=True,
            disabled=not destino_grupo,
        ):
            from src.database.connection import get_session
            with next(get_session()) as _sess:
                try:
                    asignar_materia_a_grupo(
                        _sess, materia_codigo, destino_grupo.id,  # type: ignore[union-attr]
                    )
                    st.toast(
                        f"{materia_codigo} → "
                        f"{destino_grupo.nombre}."  # type: ignore[union-attr]
                    )
                except ValueError as e:
                    st.error(str(e))
                    return
            st.rerun()
    with c_cancel:
        if st.button(
            "↺ Cancelar",
            key=f"dialog_reasign_cancel_{materia_codigo}",
            use_container_width=True,
        ):
            st.rerun()


def _render_tabla_reasignacion(
    session: Session,  # noqa: ARG001 (los botones abren un dialog con su propia session)
    materias: list[MateriaDB],
    grupos: list[GrupoMateriaDB],
) -> None:
    """Tabla de materias filtradas con un botón 'Reasignar' por fila
    que abre un dialog para elegir el grupo destino puntual."""
    grupo_id_to_grupo = {g.id: g for g in grupos}

    CAP_MOSTRAR = 200
    if len(materias) > CAP_MOSTRAR:
        st.caption(
            f"Mostrando las primeras {CAP_MOSTRAR} de {len(materias)}. "
            "Aplicá más filtros para acotar."
        )
    a_mostrar = materias[:CAP_MOSTRAR]

    with st.container(border=True):
        h1, h2, h3, h4 = st.columns([1, 3, 2, 1])
        h1.markdown("**Código**")
        h2.markdown("**Nombre**")
        h3.markdown("**Grupo actual**")
        h4.markdown("**Acciones**")

        for m in a_mostrar:
            c1, c2, c3, c4 = st.columns([1, 3, 2, 1])
            c1.markdown(f"`{m.codigo}`")
            c2.write(m.nombre)
            gactual = (
                grupo_id_to_grupo.get(m.grupo_id) if m.grupo_id else None
            )
            c3.write(gactual.nombre if gactual else "—")
            if c4.button(
                "🔀 Reasignar",
                key=f"reasign_btn_{m.codigo}",
                use_container_width=True,
            ):
                _dialog_reasignar_materia(
                    materia_codigo=m.codigo,
                    materia_nombre=m.nombre,
                    grupo_actual_nombre=(
                        gactual.nombre if gactual else None
                    ),
                    grupos=grupos,
                )


# =============================================================================
# Helpers privados
# =============================================================================


def _grupo_tiene_materias(session: Session, grupo_id: str) -> bool:
    row = session.exec(
        select(MateriaDB).where(MateriaDB.grupo_id == grupo_id).limit(1)
    ).first()
    return row is not None


# Referencia explícita para que el linter no marque el import como
# no usado (usamos GrupoMateriaSedeDB / GrupoMateriaCarreraDB sólo
# indirectamente vía el servicio).
_ = (GrupoMateriaSedeDB, GrupoMateriaCarreraDB)


# NOTE: list_materias_por_grupo y list_materias_sin_clasificar se
# importan para dejarlos disponibles a call sites externos y evitar
# regressions si alguien los usaba desde otro módulo. También se
# consultan indirectamente vía chequear_consistencia_grupo del servicio.
_ = (list_materias_por_grupo, list_materias_sin_clasificar)
