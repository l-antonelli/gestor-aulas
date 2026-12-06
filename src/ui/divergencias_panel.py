"""Panel de lo que no coincide entre los dictados de un ciclo y el plan.

Componente reutilizable para la pagina de Ciclos (`4_📆_Ciclos.py`).
Muestra en tres secciones (una por categoria) las materias/dictados
afectados, con acciones fila-a-fila. Un boton, un efecto:

- **Faltan** (materia del plan sin dictado, y Recursado dice que si):
  - `✅ Crear dictado`: crea el dictado.
  - `🚫 Recursado de la materia: No`: guarda Recursado = No en la materia
    (vale para todos los ciclos; este ciclo no cambia).

- **Sobran** (dictado huerfano: la materia ya no esta en el plan):
  - `🗑️ Borrar dictado` (fila) o `🗑️ Borrar los N dictados...` (masivo,
    con confirmacion): borra el dictado y deja sus clases sin dictado.

- **🔶 Excepciones** (el dictado existe aunque Recursado dice que la
  materia no se dicta en este cuatrimestre):
  - `🗑️ Borrar dictado`.
  - `✔️ Recursado de la materia: Sí`: guarda Recursado = Sí en la materia
    (vale para todos los ciclos) y deja de ser una excepcion.

Crear los que faltan es el boton de la parte superior de la pagina
(`etiqueta_crear_faltantes`); este panel ya no mezcla crear y borrar.
"""

from __future__ import annotations

import streamlit as st

from src.database.connection import get_session
from src.services.change_log_service import change_context
from src.services.dictado_service import (
    borrar_dictado_de_ciclo,
    create_dictado_for_materia,
    promover_a_regla,
)


def _fmt_ubicacion(item: dict) -> str:
    """`3° · 1C` / `5° · Anual` / `—` segun anio/cuatri."""
    a = item.get("anio_plan")
    c = item.get("cuatrimestre_plan")
    if a and c:
        return f"{a}° · {c}"
    if a:
        return f"{a}°"
    if c:
        return c
    return "—"


def etiqueta_crear_faltantes(n: int) -> str:
    """Texto del boton superior: dice cuantos dictados crea (sólo crea)."""
    if n == 0:
        return "➕ Crear dictados (ya están todos)"
    if n == 1:
        return "➕ Crear el dictado que falta"
    return f"➕ Crear los {n} dictados que faltan"


def etiqueta_borrar_huerfanos(n: int) -> str:
    """Texto del boton masivo del panel: dice cuantos dictados borra."""
    if n == 1:
        return "🗑️ Borrar el dictado cuya materia ya no está en el plan"
    return f"🗑️ Borrar los {n} dictados cuya materia ya no está en el plan"


def _materias(n: int) -> str:
    return "1 materia" if n == 1 else f"{n} materias"


def _borrar_huerfanos(
    ciclo_id: str, items: list[dict], on_change_key: str,
) -> None:
    """Borra los dictados huerfanos (sólo borra; no crea nada)."""
    n = 0
    with next(get_session()) as _s:
        with change_context(
            origin="ui:ciclos",
            reason=(
                f"Borrar {len(items)} dictado(s) cuya materia ya no está "
                f"en el plan del ciclo {ciclo_id} (desde el panel)"
            ),
        ):
            for it in items:
                if it.get("dictado_id") and borrar_dictado_de_ciclo(
                    _s, ciclo_id, it["dictado_id"],
                ):
                    n += 1
    st.session_state[on_change_key] = True
    st.toast(f"🗑️ {n} dictado(s) borrado(s).")
    st.rerun()


def render_panel_divergencias(
    ciclo_id: str,
    drift,
    *,
    on_change_key: str = "dict_resync_pending",
) -> None:
    """Renderiza el panel de lo que no coincide entre el ciclo y el plan.

    Args:
        ciclo_id: ciclo a revisar.
        drift: `DriftSummary` computado previamente (evita re-consultar).
        on_change_key: session_state key que se setea a True cuando el
            usuario aplica cualquier cambio (para que la pagina llamante
            re-sincronice sus caches).
    """
    if drift.is_clean:
        st.success(
            "✅ El ciclo coincide con el plan: no faltan ni sobran "
            "dictados y no hay excepciones."
        )
        return

    n_create = len(drift.to_create)
    n_delete = len(drift.to_delete)
    n_keep_skip = len(drift.rule_says_skip_but_exists)

    st.markdown(
        f"### ⚠️ El ciclo no coincide con el plan: faltan {n_create} "
        f"dictados · sobran {n_delete} · 🔶 {n_keep_skip} excepciones"
    )

    # ----- Boton masivo: sólo borra los huerfanos -----
    _confirm_key = f"dict_confirming_apply_all_{ciclo_id}"
    if n_delete > 0:
        if st.session_state.get(_confirm_key, False):
            st.warning(
                f"⚠️ Vas a **borrar {n_delete} dictado(s)** de este ciclo: "
                "sus materias ya no están en el plan. Las clases asociadas "
                "quedan sin dictado (no se borran). No se puede deshacer "
                "desde acá."
            )
            _k1, _k2, _k_rest = st.columns([2, 1.5, 5])
            with _k1:
                if st.button(
                    f"✅ Confirmar: borrar {n_delete} dictado(s)",
                    type="primary",
                    key=f"btn_borrar_huerfanos_confirm_{ciclo_id}",
                ):
                    st.session_state[_confirm_key] = False
                    _borrar_huerfanos(ciclo_id, drift.to_delete, on_change_key)
            with _k2:
                if st.button(
                    "↩️ Cancelar",
                    key=f"btn_borrar_huerfanos_cancel_{ciclo_id}",
                ):
                    st.session_state[_confirm_key] = False
                    st.rerun()
        else:
            if st.button(
                etiqueta_borrar_huerfanos(n_delete),
                type="primary",
                key=f"btn_borrar_huerfanos_{ciclo_id}",
                help=(
                    "Borra los dictados de las materias que ya no están en "
                    "el plan del ciclo. No crea nada y no toca las "
                    "excepciones. Te pide confirmar antes."
                ),
            ):
                st.session_state[_confirm_key] = True
                st.rerun()

    st.divider()

    # ----- Seccion to_create -----
    if n_create > 0:
        with st.expander(
            f"➕ Faltan estos dictados ({n_create})",
            expanded=True,
        ):
            st.caption(
                "La materia está en el plan del ciclo y Recursado dice que "
                "se dicta, pero el dictado todavía no existe. Se crean con "
                "el botón de arriba o de a uno."
            )
            _omitibles = [
                it for it in drift.to_create
                if not it.get("omitir_sin_efecto")
            ]
            _n_sin_efecto = n_create - len(_omitibles)
            if _n_sin_efecto:
                st.caption(
                    f"{_materias(_n_sin_efecto)} de esta lista son anuales "
                    "o compartidas por varias carreras: cambiarles el "
                    "Recursado no cambia nada, así que no entran en el "
                    "botón masivo."
                )
            _render_bulk_promover(
                ciclo_id, _omitibles, on_change_key,
                accion="omitir-en-regla",
                confirm_prefix=f"omitir_{ciclo_id}",
            )
            for it in drift.to_create:
                _render_row_to_create(ciclo_id, it, on_change_key)

    # ----- Seccion to_delete -----
    if n_delete > 0:
        with st.expander(
            f"🗑️ Sobran: su materia ya no está en el plan ({n_delete})",
            expanded=True,
        ):
            st.caption(
                "El dictado existe pero la materia ya no está en el plan "
                "asignado al ciclo (suele pasar tras cambiar de versión "
                "de plan)."
            )
            for it in drift.to_delete:
                _render_row_to_delete(ciclo_id, it, on_change_key)

    # ----- Seccion rule_says_skip_but_exists -----
    if n_keep_skip > 0:
        with st.expander(
            f"🔶 Excepciones: existen aunque Recursado dice que no ({n_keep_skip})",
            expanded=False,
        ):
            st.caption(
                "🔶 El dictado existe (probablemente lo creaste a mano) "
                "aunque, según Recursado, la materia no se dicta en este "
                "cuatrimestre. **No se borra solo.** Podés borrarlo si fue "
                "un error, o poner Recursado = Sí en la materia para que "
                "deje de ser una excepción."
            )
            _render_bulk_promover(
                ciclo_id, drift.rule_says_skip_but_exists, on_change_key,
                accion="crear-en-regla",
                confirm_prefix=f"promover_{ciclo_id}",
            )
            for it in drift.rule_says_skip_but_exists:
                _render_row_keep_skip(ciclo_id, it, on_change_key)


def _render_bulk_promover(
    ciclo_id: str,
    items: list[dict],
    on_change_key: str,
    *,
    accion: str,  # "crear-en-regla" | "omitir-en-regla"
    confirm_prefix: str,
) -> None:
    """Boton masivo "Recursado: No/Sí en las N materias" de una seccion,
    con confirmacion en 2 pasos.

    Estado guardado en session_state: `dict_confirming_bulk_{prefix}`
    (bool). Primer click lo setea a True; en el siguiente render, en
    lugar del boton aparece el bloque de confirmacion. `Confirmar`
    aplica y limpia el flag; `Cancelar` solo limpia el flag.
    """
    if not items:
        return
    n = len(items)
    valor = "Sí" if accion == "crear-en-regla" else "No"
    icono = "✔️" if accion == "crear-en-regla" else "🚫"
    confirm_key = f"dict_confirming_bulk_{confirm_prefix}"
    is_confirming = bool(st.session_state.get(confirm_key, False))

    if not is_confirming:
        _c1, _c_rest = st.columns([3, 4])
        with _c1:
            if st.button(
                f"{icono} Recursado: {valor} en "
                f"{'1 materia' if n == 1 else f'las {n} materias'}",
                key=f"btn_bulk_{confirm_prefix}",
                help=(
                    f"Guarda Recursado = {valor} en el catálogo de "
                    f"{_materias(n)} (vale para todos los ciclos). No crea "
                    "ni borra dictados de este ciclo."
                ),
                use_container_width=True,
            ):
                st.session_state[confirm_key] = True
                st.rerun()
        return

    # Modo confirmacion.
    st.warning(
        f"⚠️ Vas a poner **Recursado = {valor}** en **{_materias(n)}** del "
        "catálogo. Vale para **todos los ciclos**, no sólo para éste; no "
        "crea ni borra dictados de este ciclo."
    )
    _c1, _c2, _c_rest = st.columns([2, 1.2, 4])
    with _c1:
        if st.button(
            f"✅ Confirmar: Recursado = {valor} en {_materias(n)}",
            type="primary",
            key=f"btn_bulk_confirm_{confirm_prefix}",
        ):
            _reason = (
                f"Bulk promover: {accion} en {n} materia(s) desde el "
                f"panel del ciclo {ciclo_id}"
            )
            n_aplicados = 0
            with next(get_session()) as _s:
                with change_context(origin="ui:ciclos", reason=_reason):
                    for it in items:
                        if promover_a_regla(
                            _s, it["materia_codigo"], ciclo_id,
                            accion=accion,
                        ):
                            n_aplicados += 1
            st.session_state[on_change_key] = True
            st.session_state[confirm_key] = False
            st.toast(
                f"✅ Recursado de la materia = {valor} en "
                f"{n_aplicados} de {n} (todos los ciclos). Este ciclo no "
                "cambia."
            )
            st.rerun()
    with _c2:
        if st.button(
            "↩️ Cancelar",
            key=f"btn_bulk_cancel_{confirm_prefix}",
        ):
            st.session_state[confirm_key] = False
            st.rerun()


def _render_row_to_create(
    ciclo_id: str, item: dict, on_change_key: str,
) -> None:
    """Fila to_create con acciones [Crear] / [Omitir en regla]."""
    c_info, c_ubic, c_a1, c_a2 = st.columns([3.2, 1.0, 1.4, 2.4])
    with c_info:
        st.markdown(
            f"**{item['materia_codigo']}** — {item['materia_nombre']}  \n"
            f"<span style='color:#888;font-size:0.85em'>"
            f"🎓 {item['carrera_nombre']} · _{item['razon']}_"
            f"</span>",
            unsafe_allow_html=True,
        )
    with c_ubic:
        st.caption(_fmt_ubicacion(item))
    with c_a1:
        if st.button(
            "✅ Crear dictado",
            key=f"btn_create_{ciclo_id}_{item['materia_codigo']}",
            help=f"Crea el dictado de esta materia en {ciclo_id}.",
            use_container_width=True,
        ):
            with next(get_session()) as _s:
                with change_context(
                    origin="ui:ciclos",
                    reason=(
                        f"Crear dictado ({item['materia_codigo']}) "
                        f"desde panel de divergencias del ciclo {ciclo_id}"
                    ),
                ):
                    create_dictado_for_materia(
                        _s, ciclo_id, item["materia_codigo"],
                    )
            st.session_state[on_change_key] = True
            st.toast(f"✅ Dictado creado: {item['materia_codigo']}")
            st.rerun()
    with c_a2:
        _sin_efecto = item.get("omitir_sin_efecto")
        if st.button(
            "🚫 Recursado de la materia: No",
            key=f"btn_skip_rule_{ciclo_id}_{item['materia_codigo']}",
            disabled=bool(_sin_efecto),
            help=(
                f"No disponible: {_sin_efecto}" if _sin_efecto else (
                    "Guarda Recursado = No en la MATERIA (vale para todos "
                    "los ciclos): no se dicta en el otro cuatrimestre. El "
                    "dictado de este ciclo no cambia. Si la materia es del "
                    "mismo cuatrimestre que este ciclo, recién se nota en "
                    "los ciclos del otro cuatrimestre."
                )
            ),
            use_container_width=True,
        ):
            with next(get_session()) as _s:
                with change_context(
                    origin="ui:ciclos",
                    reason=(
                        f"Promoción a regla (omitir) desde panel de "
                        f"divergencias del ciclo {ciclo_id}"
                    ),
                ):
                    promover_a_regla(
                        _s, item["materia_codigo"], ciclo_id,
                        accion="omitir-en-regla",
                    )
            st.session_state[on_change_key] = True
            st.toast(
                f"{item['materia_codigo']}: Recursado de la materia = No "
                "(todos los ciclos). Este ciclo no cambia."
            )
            st.rerun()


def _render_row_to_delete(
    ciclo_id: str, item: dict, on_change_key: str,
) -> None:
    """Fila to_delete con accion [Borrar]."""
    c_info, c_a = st.columns([6, 1.4])
    with c_info:
        st.markdown(
            f"`{item['dictado_codigo']}` — **{item['materia_codigo']}** "
            f"({item['materia_nombre']})"
        )
    with c_a:
        if st.button(
            "🗑️ Borrar dictado",
            key=f"btn_delete_orphan_{ciclo_id}_{item['dictado_id']}",
            help=(
                "Sobra: su materia ya no está en el plan del ciclo. Borra "
                "el dictado; las clases asociadas quedan sin dictado pero "
                "no se borran."
            ),
            use_container_width=True,
        ):
            with next(get_session()) as _s:
                with change_context(
                    origin="ui:ciclos",
                    reason=(
                        f"Borrar huérfano ({item['materia_codigo']}) del "
                        f"ciclo {ciclo_id} (materia ya no está en el plan)"
                    ),
                ):
                    borrar_dictado_de_ciclo(_s, ciclo_id, item["dictado_id"])
            st.session_state[on_change_key] = True
            st.toast(f"🗑️ Dictado borrado: {item['dictado_codigo']}")
            st.rerun()


def _render_row_keep_skip(
    ciclo_id: str, item: dict, on_change_key: str,
) -> None:
    """Fila rule_says_skip_but_exists con acciones [Borrar] / [Promover]."""
    c_info, c_ubic, c_a1, c_a2 = st.columns([3.2, 1.0, 1.4, 2.4])
    with c_info:
        st.markdown(
            f"**{item['materia_codigo']}** — {item['materia_nombre']}  \n"
            f"<span style='color:#888;font-size:0.85em'>"
            f"🎓 {item['carrera_nombre']} · _{item['razon']}_"
            f"</span>",
            unsafe_allow_html=True,
        )
    with c_ubic:
        st.caption(_fmt_ubicacion(item))
    with c_a1:
        if st.button(
            "🗑️ Borrar dictado",
            key=f"btn_delete_keep_{ciclo_id}_{item['dictado_id']}",
            help=(
                "Es una excepción (Recursado dice que no se dicta en este "
                "cuatrimestre): borrarlo si se creó por error."
            ),
            use_container_width=True,
        ):
            with next(get_session()) as _s:
                with change_context(
                    origin="ui:ciclos",
                    reason=(
                        f"Borrar dictado ({item['materia_codigo']}) del "
                        f"ciclo {ciclo_id} — regla decía skippear"
                    ),
                ):
                    borrar_dictado_de_ciclo(_s, ciclo_id, item["dictado_id"])
            st.session_state[on_change_key] = True
            st.toast(f"🗑️ Dictado borrado: {item['dictado_codigo']}")
            st.rerun()
    with c_a2:
        if st.button(
            "✔️ Recursado de la materia: Sí",
            key=f"btn_promote_{ciclo_id}_{item['materia_codigo']}",
            help=(
                "Guarda Recursado = Sí en la MATERIA (vale para todos los "
                "ciclos): los ciclos futuros van a crear el dictado "
                "automáticamente y deja de ser una excepción. El dictado de "
                "este ciclo no cambia."
            ),
            use_container_width=True,
        ):
            with next(get_session()) as _s:
                with change_context(
                    origin="ui:ciclos",
                    reason=(
                        f"Promoción a regla (crear) desde panel de "
                        f"divergencias del ciclo {ciclo_id}"
                    ),
                ):
                    promover_a_regla(
                        _s, item["materia_codigo"], ciclo_id,
                        accion="crear-en-regla",
                    )
            st.session_state[on_change_key] = True
            st.toast(
                f"{item['materia_codigo']}: Recursado de la materia = Sí "
                "(todos los ciclos). Este ciclo no cambia."
            )
            st.rerun()
