"""Panel UI del LP de asignación de aulas.

Este módulo es el wrapper de Streamlit para el tab "Aulas" en la página
de Planes. Contiene:

- ``render_panel(session, plan_id, key_ns)``: form de configuración +
  botón "Correr LP" + summary del último run.

La lógica de cómputo vive en ``src/services/asignacion_aulas_service.py``.
"""

from __future__ import annotations

from datetime import date

import streamlit as st
from sqlmodel import Session, select

from src.services.asignacion_aulas_helpers import clasificar_ocupacion
from src.services.factibilidad_service import nombre_regla
from src.services.tiempo import formatear_hora_local
from src.database.models import (
    ComisionDB,
    HorarioDB,
    LPRunDB,
    PlanificacionCursadaDB,
)
from src.services.asignacion_aulas_service import (
    LPConfig,
    get_latest_run,
    ocupacion_de_la_corrida,
    run_lp,
)


# =============================================================================
# Pre-checks
# =============================================================================

def _precheck(session: Session, plan_id: str) -> tuple[bool, list[str]]:
    """Devuelve (puede_correr, mensajes). Si puede_correr es False, los
    mensajes son los problemas detectados."""
    problemas: list[str] = []
    plan = session.get(PlanificacionCursadaDB, plan_id)
    if plan is None:
        return False, ["Plan no encontrado."]

    # El LP asigna aulas al PATRÓN (HorarioDB.aula_id), así que basta
    # con que el plan tenga al menos un horario.
    tiene_horarios = session.exec(
        select(HorarioDB)
        .join(ComisionDB, HorarioDB.comision_id == ComisionDB.id)  # type: ignore[arg-type]
        .where(ComisionDB.plan_cursada_id == plan_id)
        .limit(1)
    ).first()
    if tiene_horarios is None:
        problemas.append(
            "El plan no tiene horarios cargados. Agregá horarios "
            "desde el tab 📋 Grilla Horaria."
        )

    return (len(problemas) == 0, problemas)


# =============================================================================
# Config form
# =============================================================================

def _render_tabla_manuales(
    session: Session, plan_id: str, key_ns: str,
) -> None:
    """Lista los HorarioDB del plan con
    ``aula_asignada_manualmente=True`` con opción de desmarcarlos.

    Se muestra sólo cuando el toggle "Respetar ediciones manuales"
    está activo (el caller ya lo verifica). Sirve para que el usuario
    revise qué asignaciones va a proteger la próxima corrida y pueda
    liberarlas fácilmente.
    """
    from src.database.models import (
        AulaDB, ComisionDB, HorarioDB, MateriaDB, SedeDB,
    )
    from src.services.asignacion_aulas_service import (
        cambiar_aula_horario,
    )

    com_ids = list(session.exec(
        select(ComisionDB.id).where(
            ComisionDB.plan_cursada_id == plan_id,
        )
    ).all())
    if not com_ids:
        return
    horarios_manuales = list(session.exec(
        select(HorarioDB)
        .where(HorarioDB.comision_id.in_(com_ids))  # type: ignore[attr-defined]
        .where(HorarioDB.aula_asignada_manualmente == True)  # noqa: E712
    ).all())

    with st.expander(
        f"🔒 Asignaciones manuales protegidas "
        f"({len(horarios_manuales)})",
        expanded=False,
    ):
        st.caption(
            "Estas asignaciones tienen el flag **'manual'** activado: "
            "el asignador NO las va a pisar mientras el toggle "
            "'Respetar ediciones manuales' esté activo. Destildá el "
            "flag de las que quieras liberar."
        )

        if not horarios_manuales:
            st.info(
                "No hay asignaciones marcadas como manuales todavía. "
                "Se marcan desde el diálogo de reasignación del "
                "cronograma por aula."
            )
            return

        # Pre-cargar datos relacionados para labels legibles.
        aula_ids = {h.aula_id for h in horarios_manuales if h.aula_id}
        com_ids_h = {h.comision_id for h in horarios_manuales}
        aulas_map = {
            a.id: a for a in session.exec(
                select(AulaDB).where(AulaDB.id.in_(aula_ids))  # type: ignore[attr-defined]
            ).all()
        } if aula_ids else {}
        coms_map = {
            c.id: c for c in session.exec(
                select(ComisionDB).where(
                    ComisionDB.id.in_(com_ids_h)  # type: ignore[attr-defined]
                )
            ).all()
        }
        mat_codes = {c.materia_codigo for c in coms_map.values()}
        mats_map = {
            m.codigo: m for m in session.exec(
                select(MateriaDB).where(
                    MateriaDB.codigo.in_(mat_codes)  # type: ignore[attr-defined]
                )
            ).all()
        } if mat_codes else {}
        sede_ids = {a.sede_id for a in aulas_map.values() if a.sede_id}
        sede_map = {
            s.id: s.nombre for s in session.exec(
                select(SedeDB).where(SedeDB.id.in_(sede_ids))  # type: ignore[attr-defined]
            ).all()
        } if sede_ids else {}

        # Sort por día + hora + materia.
        DIAS_ORDER = {
            "Lunes": 0, "Martes": 1, "Miércoles": 2,
            "Jueves": 3, "Viernes": 4, "Sábado": 5,
        }
        horarios_manuales.sort(
            key=lambda h: (
                DIAS_ORDER.get(h.dia, 99),
                h.hora_inicio,
                mats_map.get(h.codigo_materia).nombre  # type: ignore[union-attr]
                if h.codigo_materia in mats_map
                else h.codigo_materia,
            )
        )

        # Header + filas.
        col_widths = [3, 2, 2, 2, 1]
        h1, h2, h3, h4, h5 = st.columns(col_widths)
        h1.markdown("**Materia**")
        h2.markdown("**Comisión**")
        h3.markdown("**Día / Franja**")
        h4.markdown("**Aula**")
        h5.markdown("")

        for horario in horarios_manuales:
            com = coms_map.get(horario.comision_id)
            mat = mats_map.get(horario.codigo_materia)
            mat_nombre = (
                mat.nombre if mat else horario.codigo_materia
            )
            com_nombre = com.nombre if com else "?"
            aula = aulas_map.get(horario.aula_id) if horario.aula_id else None
            sede_nom = (
                sede_map.get(aula.sede_id, "?") if aula else "—"
            )
            aula_txt = (
                f"{sede_nom} · {aula.nombre}" if aula else "sin aula"
            )
            hf = (
                f"{horario.dia} "
                f"{horario.hora_inicio.strftime('%H:%M')}"
                f"–{horario.hora_fin.strftime('%H:%M')}"
            )

            c1, c2, c3, c4, c5 = st.columns(col_widths)
            c1.write(mat_nombre)
            c2.write(com_nombre)
            c3.write(hf)
            c4.write(aula_txt)
            if c5.button(
                "🔓 Liberar",
                key=f"{key_ns}_liberar_{horario.id}",
                help=(
                    "Baja el flag 'manual' de este horario. La próxima "
                    "corrida del asignador podrá reasignar esta aula."
                ),
            ):
                cambiar_aula_horario(
                    session, horario.id, horario.aula_id,
                    marcar_manual=False,
                )
                st.rerun()


def _render_check_factibilidad(
    session: Session, plan_id: str, key_ns: str,
) -> None:
    """Panel de chequeo de factibilidad estructural pre-solve (Fase 7).

    Ofrece un botón explícito para correr el chequeo. Muestra
    semáforo + panel de bloqueos categorizados por regla.
    """
    from src.services.factibilidad_service import (
        check_factibilidad_estructural,
    )

    with st.container(border=True):
        st.markdown("### 🚦 Chequeo de factibilidad estructural")
        st.caption(
            "Analiza el plan antes de correr el asignador y detecta "
            "situaciones que van a hacer infactible el LP: horarios "
            "sin aula compatible, franjas saturadas, particiones "
            "imposibles teoría/lab, pares conflictivos de "
            "laboratorios y otros. Si el semáforo está en 🔴 rojo, "
            "corregí los datos antes de correr el asignador — ya "
            "sabemos que no va a resolver."
        )

        # Toggle margen intersede — para que el chequeo R11 refleje
        # la misma config que se va a usar al correr el LP.
        margen_key = f"{key_ns}_check_margen_intersede"
        margen_val = st.session_state.get(
            margen_key,
            st.session_state.get(f"{key_ns}_margen_intersede", 30),
        )

        col_btn, col_info = st.columns([1, 3])
        with col_btn:
            correr = st.button(
                "▶️ Chequear factibilidad",
                key=f"{key_ns}_check_run",
                type="primary",
            )
        with col_info:
            estado_key = f"{key_ns}_check_reporte"
            if estado_key not in st.session_state:
                st.caption(
                    "Todavía no se corrió el chequeo. Apretá el "
                    "botón para analizar el plan."
                )

        modos_actuales = _modos_efectivos(session, key_ns, st.session_state)
        modos_key = f"{key_ns}_check_modos"
        if correr:
            with st.spinner("Analizando factibilidad estructural…"):
                reporte = check_factibilidad_estructural(
                    session, plan_id,
                    margen_min_intersede_minutos=int(margen_val),
                    modos_por_grupo=modos_actuales,
                )
            st.session_state[estado_key] = reporte
            # Los modos con los que se hizo el chequeo, para saber si el
            # resultado sigue valiendo (N1, D-067).
            st.session_state[modos_key] = dict(modos_actuales)

        reporte = st.session_state.get(estado_key)
        if reporte is None:
            return
        if st.session_state.get(modos_key) != modos_actuales:
            st.session_state.pop(estado_key, None)
            st.session_state.pop(modos_key, None)
            st.info(
                "ℹ️ Cambiaste el modo de algún grupo después del último "
                "chequeo: ese resultado ya no vale. Volvé a apretar "
                "**▶️ Chequear factibilidad**."
            )
            return

        # Semáforo + resumen.
        if reporte.factible:
            st.success(
                "✅ **El plan pasa las validaciones estructurales.** "
                "No se detectaron bloqueos conocidos que hagan al LP "
                "infactible. Otras causas (por ejemplo capacidad "
                "insuficiente) sólo se ven al correr el asignador."
            )
        else:
            st.error(
                f"❌ **{reporte.n_bloqueos()} bloqueo(s) detectado(s).** "
                "El LP va a dar infactible con la configuración actual. "
                "Corregí los datos antes de correr el asignador."
            )
            # Resumen por regla.
            resumen_texto = ", ".join(
                f"**{nombre_regla(codigo)}**: {n}"
                for codigo, n in sorted(reporte.resumen_por_regla.items())
            )
            st.caption(f"Bloqueos por regla → {resumen_texto}")

            # Panel de detalle.
            for i, bloqueo in enumerate(reporte.bloqueos):
                emoji = "🔴" if bloqueo.severidad == "bloqueante" else "🟡"
                titulo = (
                    f"{emoji} **{nombre_regla(bloqueo.codigo_regla)}** · "
                    f"{bloqueo.titulo}"
                )
                with st.expander(titulo, expanded=(i < 3)):
                    st.markdown(bloqueo.detalle)
                    if bloqueo.entidades_a_revisar:
                        # Mostrar como caption las entidades que hay que
                        # revisar (materias, aulas, carreras, etc.).
                        st.caption(
                            "Entidades a revisar: "
                            + " · ".join(
                                f"`{e}`"
                                for e in bloqueo.entidades_a_revisar
                            )
                        )
                    _render_shortcut_ignorar_par(
                        session, plan_id, bloqueo, key_ns, idx=i,
                    )

        if reporte.advertencias:
            with st.expander(
                f"🟡 {len(reporte.advertencias)} advertencia(s) (no bloquean)",
                expanded=False,
            ):
                for adv in reporte.advertencias:
                    st.markdown(f"**{adv.titulo}**  \n{adv.detalle}")

        # Panel de excepciones activas (pares ignorados). Se muestra
        # siempre que exista al menos uno para dar visibilidad al
        # usuario de qué solapamientos se están silenciando.
        _render_panel_excepciones_activas(session, plan_id, key_ns)

        # Panel de colisiones de aula: si hay HorarioDB del plan
        # asignados a la MISMA aula en franjas que se pisan, es un
        # doble booking físico que el LP no debería tolerar. Aparece
        # típicamente cuando el operador movió un horario después de
        # correr el asignador.
        _render_panel_colisiones_aula(session, plan_id, key_ns)


def _render_panel_colisiones_aula(
    session: Session, plan_id: str, key_ns: str,
) -> None:
    """Detecta y muestra colisiones de aula (mismo aula, overlap
    horario) en el plan. Ofrece shortcut para liberar el aula del
    horario problemático."""
    from src.services.plan_actions_service import (
        detectar_colisiones_aula_plan,
        liberar_aula_horario,
    )
    from src.database.models import AulaDB, MateriaDB

    colisiones = detectar_colisiones_aula_plan(session, plan_id)
    n = len(colisiones)
    if n == 0:
        return
    aula_ids = sorted({c["aula_id"] for c in colisiones})
    aulas = {
        a.id: a for a in session.exec(
            select(AulaDB).where(
                AulaDB.id.in_(aula_ids)  # type: ignore[attr-defined]
            )
        ).all()
    }
    mat_codes = sorted({
        c["codigo_materia_a"] for c in colisiones
    } | {
        c["codigo_materia_b"] for c in colisiones
    })
    mats = {
        m.codigo: m for m in session.exec(
            select(MateriaDB).where(
                MateriaDB.codigo.in_(mat_codes)  # type: ignore[attr-defined]
            )
        ).all()
    }

    st.error(
        f"🚨 **{n} colisión(es) de aula detectada(s)**: hay clases "
        "del plan con la misma aula asignada en franjas que se "
        "pisan. Típicamente ocurre después de mover un horario a "
        "otra franja sin re-correr el asignador. Liberá el aula de "
        "uno de los dos horarios y re-corré el LP para reasignar."
    )
    for i, c in enumerate(colisiones):
        aula = aulas.get(c["aula_id"])
        aula_txt = (
            f"{aula.codigo_aula}" if aula else c["aula_id"][:8]
        )
        with st.expander(
            f"🔴 {aula_txt} · {c['dia']} — "
            f"{c['codigo_materia_a']} vs {c['codigo_materia_b']}",
            expanded=(i < 2),
        ):
            _ma = mats.get(c["codigo_materia_a"])
            _mb = mats.get(c["codigo_materia_b"])
            st.markdown(
                f"- **{c['codigo_materia_a']}** "
                f"({_ma.nombre if _ma else '?'}) — "
                f"{c['hora_inicio_a']}–{c['hora_fin_a']}"
                + (" · manual" if c["manual_a"] else "")
            )
            st.markdown(
                f"- **{c['codigo_materia_b']}** "
                f"({_mb.nombre if _mb else '?'}) — "
                f"{c['hora_inicio_b']}–{c['hora_fin_b']}"
                + (" · manual" if c["manual_b"] else "")
            )
            cols = st.columns(2)
            if cols[0].button(
                f"🧹 Liberar aula de {c['codigo_materia_a']}",
                key=f"{key_ns}_liberar_a_{i}",
                help=(
                    "Deja este horario sin aula asignada. El LP la "
                    "reasigna en la próxima corrida."
                ),
            ):
                liberar_aula_horario(session, c["horario_a_id"])
                st.toast(
                    f"Aula liberada para {c['codigo_materia_a']}. "
                    "Re-corré el asignador."
                )
                st.rerun()
            if cols[1].button(
                f"🧹 Liberar aula de {c['codigo_materia_b']}",
                key=f"{key_ns}_liberar_b_{i}",
                help=(
                    "Deja este horario sin aula asignada. El LP la "
                    "reasigna en la próxima corrida."
                ),
            ):
                liberar_aula_horario(session, c["horario_b_id"])
                st.toast(
                    f"Aula liberada para {c['codigo_materia_b']}. "
                    "Re-corré el asignador."
                )
                st.rerun()


def _render_panel_excepciones_activas(
    session: Session, plan_id: str, key_ns: str,
) -> None:
    """Panel que lista los pares en ``IgnoredConflictDB`` para el
    plan actual, con opción de quitar cada excepción.

    Sólo se agrega desde los shortcuts inline (aca no permite crear
    excepciones nuevas). Sirve para auditar y revertir.
    """
    from src.services.plan_validation_service import (
        get_ignored_pairs,
        remove_ignored_pair,
    )
    from src.database.models import IgnoredConflictDB

    filas = list(session.exec(
        select(IgnoredConflictDB).where(
            IgnoredConflictDB.plan_cursada_id == plan_id,
        ).order_by(
            IgnoredConflictDB.materia_a,  # type: ignore[arg-type]
            IgnoredConflictDB.materia_b,  # type: ignore[arg-type]
        )
    ).all())

    n = len(filas)
    with st.expander(
        f"🙈 Excepciones de conflicto activas ({n})",
        expanded=False,
    ):
        if n == 0:
            st.caption(
                "No hay pares de materias marcados como excepción "
                "para este plan. Los shortcuts que aparecen dentro de "
                "los bloqueos del chequeo estructural (cuando hay "
                "solapamientos) permiten agregar excepciones puntuales."
            )
            return

        st.caption(
            "Cada fila representa un par de materias cuyo "
            "solapamiento se está silenciando en los chequeos de "
            "camino de cursada — tanto en el detalle del plan como "
            "en el pre-check del asignador. Sólo afectan a este plan."
        )
        _ = get_ignored_pairs  # smoke ref (util para tests)
        for i, f in enumerate(filas):
            cols = st.columns([2, 2, 4, 1])
            cols[0].markdown(f"`{f.materia_a}`")
            cols[1].markdown(f"`{f.materia_b}`")
            cols[2].caption(
                f"**Razón**: {f.razon or '_(sin razón)_'} · "
                f"desde {f.fecha_creacion.strftime('%Y-%m-%d')}"
            )
            if cols[3].button(
                "🗑️",
                key=f"{key_ns}_del_ign_{i}",
                help=(
                    f"Quitar excepción {f.materia_a} ↔ {f.materia_b}. "
                    "Vuelve a activar los bloqueos correspondientes."
                ),
            ):
                remove_ignored_pair(
                    session, plan_id, f.materia_a, f.materia_b,
                )
                # Invalidar el reporte cacheado para que el chequeo
                # se re-corra.
                st.session_state.pop(f"{key_ns}_check_reporte", None)
                st.toast(
                    f"Excepción {f.materia_a} ↔ {f.materia_b} "
                    "quitada. Volvé a correr el chequeo."
                )
                st.rerun()


def _render_shortcut_ignorar_par(
    session: Session,
    plan_id: str,
    bloqueo,
    key_ns: str,
    idx: int,
) -> None:
    """Muestra un shortcut inline para agregar una excepción de
    conflicto ignorado desde el bloqueo del pre-check.

    Sólo se activa cuando el bloqueo publica un contexto con
    ``tipo="solapamiento"`` y ``par_materias=[a, b]`` (lo que hace
    ``_add_bloqueos_camino_cursada`` para conflictos de solapamiento
    horario). Otros bloqueos (intersede, R1, R3, etc.) no ofrecen el
    shortcut — la excepción no aplica al problema.
    """
    ctx = getattr(bloqueo, "contexto", None) or {}
    if ctx.get("tipo") != "solapamiento":
        return
    par = ctx.get("par_materias") or []
    if len(par) != 2:
        return
    from src.services.plan_validation_service import (
        add_ignored_pair,
        get_ignored_pairs,
    )

    a, b = sorted((str(par[0]), str(par[1])))
    ya_ignorado = (a, b) in get_ignored_pairs(session, plan_id)
    if ya_ignorado:
        st.success(
            f"✅ Par **{a} ↔ {b}** ya está marcado como excepción "
            "para este plan. Volvé a correr el chequeo para "
            "confirmar que el bloqueo desaparece."
        )
        return

    st.divider()
    st.markdown(
        f"**¿Cursan alumnos distintos {a} y {b} en la práctica?**"
    )
    st.caption(
        "Si el solapamiento es formal pero en la realidad **cada "
        "materia la cursan grupos de alumnos distintos** (ej. una "
        "misma materia con dos codigos según el año del plan), "
        "podés marcar el par como excepción. El chequeo de camino "
        "de cursada dejará de bloquearlo. Sólo afecta a este plan."
    )
    razon_key = f"{key_ns}_ignora_razon_{idx}"
    razon = st.text_input(
        "Razón (opcional, queda registrada)",
        key=razon_key,
        placeholder=(
            "Ej.: 'Alumnos distintos según año del plan'"
        ),
    )
    btn_key = f"{key_ns}_ignora_btn_{idx}"
    if st.button(
        f"🙈 Ignorar par {a} ↔ {b} en este plan",
        key=btn_key,
    ):
        try:
            add_ignored_pair(
                session, plan_id, a, b, razon=razon or "",
            )
            st.session_state.pop(f"{key_ns}_check_result", None)
            st.session_state.pop(f"{key_ns}_check_reporte", None)
            st.toast(
                f"Par {a} ↔ {b} agregado como excepción. "
                "Volvé a correr el chequeo."
            )
            st.rerun()
        except Exception as e:  # pragma: no cover
            st.error(f"No se pudo guardar la excepción: {e}")


def _modos_efectivos(
    session: Session, key_ns: str, estado,
) -> dict[str, str]:
    """Modos DURO/BLANDO que valen ahora para cada grupo: el de los radios del
    formulario (``{key_ns}_modo_grupo_<id>`` en ``estado``) y, si un grupo no
    tiene radio, el guardado en el grupo. Es lo que usa el chequeo previo para
    mirar el mismo problema que va a resolver el asignador (R1-01)."""
    from src.services.grupo_materia_service import modos_de_los_grupos

    modos = modos_de_los_grupos(session)
    for gid in list(modos):
        elegido = estado.get(f"{key_ns}_modo_grupo_{gid}")
        if elegido in ("DURO", "BLANDO"):
            modos[gid] = elegido
    return modos


def _valores_por_defecto(session: Session, plan_id: str) -> dict[str, object]:
    """Valores iniciales de los widgets escalares del formulario, por sufijo de
    key. Parten de ``LPConfig()`` (los del informe, D-065) y los pisa la última
    corrida del plan, si hay una."""
    from src.database.models import LPRunDB
    from sqlmodel import select as _select
    import json as _json

    cfg = LPConfig()
    ra: dict = {}
    last_run = session.exec(
        _select(LPRunDB)
        .where(LPRunDB.plan_cursada_id == plan_id)
        .order_by(LPRunDB.run_at.desc())  # type: ignore[attr-defined]
        .limit(1)
    ).first()
    if last_run is not None:
        # Corridas viejas sin el bloque `restricciones_activas`: sólo las
        # columnas persistidas.
        ra = {
            "lambda_over": last_run.lambda_over,
            "lambda_under": last_run.lambda_under,
            "tol_over": last_run.tol_over,
            "tol_under": last_run.tol_under,
            "respetar_ediciones_manuales": last_run.respetar_ediciones_manuales,
            "timeout_seconds": last_run.timeout_seconds,
        }
        try:
            d = _json.loads(last_run.details_json or "{}")
            ra.update((d.get("veredicto", {}) or {}).get("restricciones_activas", {}) or {})
        except (ValueError, TypeError):
            pass

    def _v(clave: str, por_defecto):
        return ra.get(clave, por_defecto)

    return {
        "lover": float(_v("lambda_over", cfg.lambda_over)),
        "lunder": float(_v("lambda_under", cfg.lambda_under)),
        "tover": float(_v("tol_over", cfg.tol_over)),
        "tunder": float(_v("tol_under", cfg.tol_under)),
        "lsede": float(_v("lambda_sede_pref", cfg.lambda_sede_pref)),
        "margen_intersede": int(_v(
            "margen_min_intersede_minutos", cfg.margen_min_intersede_minutos,
        )),
        "forzar_misma_sede": bool(_v(
            "forzar_misma_sede_por_comision", cfg.forzar_misma_sede_por_comision,
        )),
        "strict_r5": bool(_v("strict_r5", cfg.strict_r5)),
        "respetar": bool(_v(
            "respetar_ediciones_manuales", cfg.respetar_ediciones_manuales,
        )),
        "timeout": int(_v("timeout_seconds", cfg.timeout_seconds)),
    }


def _cargar_defaults_desde_ultima_corrida(
    session: Session, plan_id: str, key_ns: str,
) -> None:
    """Deja en ``st.session_state`` el valor inicial de cada widget del
    formulario, en vez de ``value=`` en el widget (Streamlit avisa si un
    widget con key tiene las dos cosas, R1-06).

    - Parámetros escalares: ``LPConfig()`` pisado por la última corrida del plan
      (``_valores_por_defecto``). Se completan los que faltan en cada render
      (un widget que se desmonta pierde su estado) y se reescriben todos al
      cambiar de plan; lo que el usuario cambió en esta sesión no se pisa.
    - Modos por grupo: el modo guardado en cada grupo (D-061), no el de la
      última corrida.
    """
    marker_key = f"{key_ns}_defaults_loaded_for_plan"
    plan_nuevo = st.session_state.get(marker_key) != plan_id

    for sufijo, valor in _valores_por_defecto(session, plan_id).items():
        k = f"{key_ns}_{sufijo}"
        if plan_nuevo or k not in st.session_state:
            st.session_state[k] = valor

    # Modos por grupo en CADA render: los `st.radio` con keys dinámicas se
    # destruyen cuando la vista colapsa y sin esto volverían a un default
    # equivocado. Si la key ya existe es porque el usuario la cambió.
    from src.services.grupo_materia_service import modos_de_los_grupos
    for gid, modo in modos_de_los_grupos(session).items():
        k = f"{key_ns}_modo_grupo_{gid}"
        if plan_nuevo or k not in st.session_state:
            st.session_state[k] = modo

    st.session_state[marker_key] = plan_id


def _render_config_form(
    session: Session, plan_id: str, key_ns: str,
) -> LPConfig | None:
    """Renderiza el form. Devuelve un LPConfig si el usuario apretó
    "Correr LP", sino None."""
    plan = session.get(PlanificacionCursadaDB, plan_id)
    if plan is None:
        return None
    from src.database.models import CicloDB
    ciclo = session.get(CicloDB, plan.ciclo_id) if plan.ciclo_id else None

    # Prefill de session_state con los valores de la última corrida
    # del plan. Idempotente por (key_ns, plan_id): sólo aplica al
    # primer render; después Streamlit mantiene el estado y las
    # ediciones del usuario prevalecen.
    _cargar_defaults_desde_ultima_corrida(session, plan_id, key_ns)

    # Por defecto se reasigna todo el ciclo: arranca en su inicio, no en hoy
    # (un ciclo ya cursado con "hoy" no reasignaba nada, hallazgo 13).
    default_fecha = date.today()
    if ciclo is not None:
        default_fecha = ciclo.fecha_inicio

    # Fuera del form: si el toggle "Respetar ediciones manuales" está
    # activo, mostramos la tabla de asignaciones ya marcadas como
    # manuales con controles para desmarcarlas.
    _respetar_state = st.session_state.get(f"{key_ns}_respetar", True)
    if _respetar_state:
        _render_tabla_manuales(session, plan_id, key_ns)

    # Modo por grupo FUERA del formulario: dentro de un `st.form` el valor de
    # un radio no llega a `session_state` hasta enviar, y el chequeo de arriba
    # no veía el modo que se estaba eligiendo en pantalla (H1, D-067). Fuera,
    # cada cambio se aplica al instante y el chequeo y la corrida usan lo
    # mismo.
    with st.container(border=True):
        st.markdown("**🧭 Modo de sede por grupo**")
        st.caption(
            "Cada grupo declara AMBAS configuraciones de sede (set DURO y "
            "lista BLANDA) en **Materias → 📦 Grupos**, junto con el modo "
            "con el que se asigna. Acá se puede cambiar el modo **para esta "
            "corrida**; el chequeo de factibilidad (más abajo) usa lo que se "
            "ve acá."
        )
        modos_por_grupo = _render_modos_por_grupo(session, key_ns)

    with st.form(f"{key_ns}_lp_form"):
        st.markdown("### ⚙️ Configuración del asignador")
        st.caption(
            "Estos parámetros controlan cómo el asignador decide qué "
            "aula darle a cada horario. Arrancan con los criterios "
            "vigentes de la facultad (los del informe) o con los de la "
            "última corrida de este plan; podés ajustarlos si algún "
            "resultado no te convence. Pasá el mouse por el ⓘ de "
            "cada campo para ver el detalle."
        )

        with st.expander(
            "ℹ️ ¿Qué son las restricciones duras y las preferencias "
            "blandas? ¿Dónde se configura cada regla?",
            expanded=False,
        ):
            st.markdown(
                """
                El asignador combina **reglas duras** (que si no se
                cumplen, no hay solución) con **preferencias blandas**
                (pesos que priorizan sin bloquear). Los parámetros de
                este panel gobiernan los pesos, tolerancias y umbrales
                de esas reglas; los **datos** que las alimentan se
                editan en otras páginas.

                **🔒 Reglas duras**

                | Regla | Qué garantiza | Dónde se configuran los datos |
                |---|---|---|
                | Asignación única | Cada horario recibe un aula. | Automática. |
                | Tipo compatible | Teórica → aulas teóricas/anfiteatros; laboratorio → labs de la lista de compatibles de la materia. | 🏛️ **Aulas** → tipo del aula y "Materias que usan este laboratorio". |
                | Sin doble reserva | Dos horarios simultáneos no comparten aula. | 📅 Cronogramas (la simultaneidad se deriva). |
                | Horas de teoría y laboratorio | La comisión cumple las horas declaradas. | 📚 **Materias** → horas de teoría y de laboratorio. |
                | Sedes admisibles | Sólo aulas de sedes habilitadas para la materia. | 📚 **Materias** → 📦 **Grupos de materias** (sedes admisibles de cada grupo). |
                | Ediciones manuales | Se respetan las aulas fijadas a mano. | Toggle abajo + edición manual en el panel de horarios. |
                | Sedes consecutivas | Horarios contiguos de la misma comisión con gap corto quedan en la misma sede. | Campo `Margen mínimo entre sedes` de este panel. |

                **🎯 Preferencias blandas** (aparecen en la función objetivo)

                | Preferencia | Prefiere… | Parámetro |
                |---|---|---|
                | Ajuste al pronóstico (sobre-ocupación) | Aulas que no rebalsan. | `Peso de sobre-ocupación`. |
                | Ajuste al pronóstico (sub-utilización) | Aulas ajustadas al pronóstico. | `Peso de sub-utilización`. |
                | Sede preferida | Sede del lab si hay lab; si no, la sede preferida del grupo de la materia. | `Peso de preferencia de sede blanda`. |

                **Regla rápida de troubleshooting**

                - "Este horario no encuentra aula" → revisar el tipo de
                  aula y las sedes admisibles: faltan labs compatibles
                  o el grupo de la materia no tiene sedes admisibles
                  con aulas del tipo correcto.
                - "Este horario está en otra sede que la que esperaba"
                  → la preferida se saturó. Subir el peso de
                  preferencia de sede o revisar la capacidad del
                  catálogo.
                - "Sobrecupo persistente" → falta aula grande en esa
                  sede/franja o hay que subir el peso de
                  sobre-ocupación.
                """
            )

        # -----------------------------------------------------------------
        # Fecha de aplicación + toggle de manuales.
        # -----------------------------------------------------------------
        with st.container(border=True):
            st.markdown("**📅 Alcance temporal y ediciones manuales**")
            c_alcance1, c_alcance2 = st.columns(2)
            with c_alcance1:
                fecha_desde = st.date_input(
                    "Aplicar desde la fecha",
                    value=default_fecha,
                    help=(
                        "Las clases anteriores a esta fecha quedan "
                        "intactas. Sólo se reasignan clases con "
                        "fecha ≥ la elegida y no ejecutadas."
                    ),
                    key=f"{key_ns}_fecha_desde",
                )
            with c_alcance2:
                respetar = st.toggle(
                    "Respetar ediciones manuales",
                    help=(
                        "Si está activo, la asignación no pisa "
                        "clases con aula elegida manualmente. "
                        "Desactivalo sólo si querés re-asignar todo "
                        "desde cero."
                    ),
                    key=f"{key_ns}_respetar",
                )

        # -----------------------------------------------------------------
        # Pesos y tolerancias de capacidad.
        # -----------------------------------------------------------------
        with st.container(border=True):
            st.markdown("**⚖️ Ajuste de capacidad al forecast**")
            st.caption(
                "Cómo se decide entre aulas del tipo correcto según la "
                "cantidad esperada de inscriptos. Los pesos definen la "
                "importancia relativa; las tolerancias marcan un "
                "margen aceptable sin penalidad."
            )
            c_cap1, c_cap2 = st.columns(2)
            with c_cap1:
                lambda_over = st.number_input(
                    "Peso de sobre-ocupación",
                    min_value=0.0, step=1.0,
                    help=(
                        "Cuánto se castiga que el aula tenga menos "
                        "capacidad que los inscriptos esperados. "
                        "Cuanto más alto, más prioriza evitar que "
                        "una comisión no entre."
                    ),
                    key=f"{key_ns}_lover",
                )
                tol_over = st.slider(
                    "Tolerancia de sobre-ocupación",
                    min_value=0.0, max_value=0.5, step=0.05,
                    help=(
                        "Margen relativo donde la sobre-ocupación "
                        "no penaliza. 0 = cualquier exceso penaliza."
                    ),
                    key=f"{key_ns}_tover",
                )
            with c_cap2:
                lambda_under = st.number_input(
                    "Peso de sub-utilización",
                    min_value=0.0, step=0.5,
                    help=(
                        "Cuánto se castiga que el aula tenga "
                        "capacidad muy superior a los inscriptos "
                        "(aula grande con pocos alumnos). Default: 1."
                    ),
                    key=f"{key_ns}_lunder",
                )
                tol_under = st.slider(
                    "Tolerancia de sub-utilización",
                    min_value=0.0, max_value=1.0, step=0.05,
                    help=(
                        "Margen relativo donde la sub-utilización "
                        "no penaliza. 0.20 = hasta 20% de espacio "
                        "vacío sin penalidad."
                    ),
                    key=f"{key_ns}_tunder",
                )

        # -----------------------------------------------------------------
        # Preferencias y restricciones de sede — todo lo relacionado a la
        # configuración de sedes se agrupa acá: peso de preferencia de sede (
        # sólo aplica a grupos BLANDO; el modo por-grupo está fuera del form),
        # margen intersede y misma sede por comisión.
        # -----------------------------------------------------------------
        with st.container(border=True):
            st.markdown("**🏛️ Preferencias y restricciones de sede**")
            st.caption(
                "Cómo pesar las preferencias blandas frente a los "
                "traslados entre sedes. El modo de cada grupo (DURO o "
                "BLANDO) se elige arriba, en **Modo de sede por grupo**."
            )

            lambda_sede_pref = st.number_input(
                "Peso de preferencia de sede blanda",
                min_value=0.0, step=1.0,
                help=(
                    "Aplica **sólo a los grupos configurados en modo "
                    "BLANDO** (arriba): costo por cada horario asignado "
                    "a una sede que no es la preferida del grupo. Con "
                    "un peso alto el asignador respeta la sede "
                    "preferida a costa de aceptar aulas más chicas o "
                    "más grandes. Con 0 la preferencia se ignora (elige "
                    "la sede admisible que mejor caiga por capacidad). "
                    "En los grupos DURO no tiene efecto: ahí las sedes "
                    "fuera del set directamente no son admisibles."
                ),
                key=f"{key_ns}_lsede",
            )

            st.divider()
            # -- Traslados entre sedes (misma comisión / mismos alumnos).
            st.markdown("**Traslados intersede**")
            st.caption(
                "Reglas para que los horarios contiguos de una misma "
                "comisión (o los alumnos entre materias) puedan "
                "trasladarse entre sedes distintas."
            )
            c_sede1, c_sede2 = st.columns(2)
            with c_sede1:
                margen_intersede = st.number_input(
                    "Margen mínimo entre sedes (minutos)",
                    min_value=0, max_value=180, step=5,
                    help=(
                        "Si dos horarios contiguos de una misma "
                        "comisión tienen un gap menor a este margen, "
                        "el asignador los deja en la misma sede. "
                        "Setear en 0 desactiva la restricción; 30 "
                        "minutos cubre traslados cortos. Sedes "
                        "alejadas pueden requerir 60."
                    ),
                    key=f"{key_ns}_margen_intersede",
                )
            with c_sede2:
                forzar_misma_sede = st.toggle(
                    "Forzar misma sede por comisión",
                    help=(
                        "Cuando está activo, el asignador obliga a "
                        "que todos los horarios de una misma comisión "
                        "caigan en la misma sede. Evita comisiones "
                        "fragmentadas entre sedes distintas — "
                        "típicamente el profesor no viaja a mitad de "
                        "semana.\n\n"
                        "Introduce variables auxiliares por comisión "
                        "× sede, así que aumenta el tamaño del "
                        "modelo. Recomendado dejarlo apagado para "
                        "diagnóstico estructural, y encendido en la "
                        "corrida final."
                    ),
                    key=f"{key_ns}_forzar_misma_sede",
                )

        # -----------------------------------------------------------------
        # Timeout + avanzado.
        # -----------------------------------------------------------------
        with st.container(border=True):
            st.markdown("**🛠 Configuración avanzada**")
            timeout = st.number_input(
                "Tiempo máximo de resolución (segundos)",
                min_value=10, max_value=1800, step=30,
                help=(
                    "Si la asignación tarda más que esto, se corta "
                    "y devuelve la mejor solución parcial encontrada."
                ),
                key=f"{key_ns}_timeout",
            )

            strict_r5 = st.toggle(
                "Validación estricta de horas de teoría y de laboratorio",
                help=(
                    "Con la validación **estricta** el asignador exige que la suma de "
                    "horarios de teoría iguale las horas de teoría "
                    "declaradas por la materia, **y** que la suma de "
                    "horarios de laboratorio iguale las horas de "
                    "laboratorio. Además, los horarios virtuales "
                    "cuentan hacia estas sumas aunque no ocupen aula.\n\n"
                    "Con la validación **apagada** (modo anterior) sólo "
                    "se valida el balance de laboratorio, y los "
                    "horarios virtuales quedan excluidos. "
                    "Los planes con teoría incompleta pasan sin aviso. "
                    "Sirve para migrar planes viejos sin que "
                    "revienten. **Recomendado: encendido.**"
                ),
                key=f"{key_ns}_strict_r5",
            )

            # `lambda_intersede` (peso blando por cambiar de sede entre
            # horarios consecutivos) no está implementado en el modelo:
            # no se ofrece en la interfaz y la corrida siempre lo deja
            # en 0. Ver LPConfig.lambda_intersede.

        submitted = st.form_submit_button("🚀 Asignar aulas", type="primary")

    if not submitted:
        return None

    return LPConfig(
        lambda_over=float(lambda_over),
        lambda_under=float(lambda_under),
        lambda_sede_pref=float(lambda_sede_pref),
        tol_over=float(tol_over),
        tol_under=float(tol_under),
        margen_min_intersede_minutos=int(margen_intersede),
        lambda_intersede=0.0,
        strict_r5=bool(strict_r5),
        timeout_seconds=int(timeout),
        respetar_ediciones_manuales=bool(respetar),
        forzar_misma_sede_por_comision=bool(forzar_misma_sede),
        modos_por_grupo=modos_por_grupo,
        fecha_desde=fecha_desde,
    )


def _render_modos_por_grupo(
    session: Session, key_ns: str,
) -> dict[str, str]:
    """Renderiza la sección "Modo por grupo de materias" con un radio
    DURO/BLANDO por cada ``GrupoMateriaDB``.

    Cada grupo declara AMBAS configuraciones (set DURO y lista BLANDA);
    acá elegimos cuál usa el LP en la corrida. Muestra a la izquierda
    el nombre del grupo + cantidad de materias, a la derecha el radio.
    Estado se persiste en ``st.session_state`` bajo la key
    ``{key_ns}_modo_grupo_{grupo_id}`` para sobrevivir al rerun.

    Devuelve ``{grupo_id: "DURO" | "BLANDO"}`` con las selecciones
    para pasar a ``LPConfig.modos_por_grupo``.
    """
    from src.services.grupo_materia_service import (
        contar_materias_por_grupo,
        get_config_grupo,
        list_grupos,
    )
    from src.database.models import SedeDB

    grupos = list_grupos(session)
    counts = contar_materias_por_grupo(session)
    if not grupos:
        return {}

    # Nombres de sedes para armar el caption del efecto del modo.
    sedes = list(session.exec(select(SedeDB)).all())
    sede_nombre = {s.id: s.nombre for s in sedes}

    def _fmt_lista(sede_ids: list[str]) -> str:
        if not sede_ids:
            return "_(lista vacía)_"
        return ", ".join(sede_nombre.get(sid, sid) for sid in sede_ids)

    # Ordenar: Sin clasificar primero, resto alfabético.
    def _sort_key(g):
        return (0 if g.es_sin_clasificar else 1, g.nombre.lower())

    grupos_ord = sorted(grupos, key=_sort_key)

    st.caption(
        "**DURO**: filtra por el set duro del grupo (si está vacío, "
        "deja pasar todas). **BLANDO**: no filtra, usa la primera "
        "sede de la lista blanda como preferida: el peso de "
        "preferencia de sede de abajo decide cuánto se respeta."
    )
    resultado: dict[str, str] = {}
    for g in grupos_ord:
        state_key = f"{key_ns}_modo_grupo_{g.id}"
        cfg_grupo = get_config_grupo(session, g.id)
        cols = st.columns([3, 2])
        with cols[0]:
            prefix = "⚠️ " if g.es_sin_clasificar else "📦 "
            n = counts.get(g.id, 0)
            st.markdown(
                f"{prefix}**{g.nombre}** · {n} materia(s)"
            )
        with cols[1]:
            modo = st.radio(
                f"Modo {g.nombre}",
                options=["DURO", "BLANDO"],
                horizontal=True,
                key=state_key,
                label_visibility="collapsed",
            )
            resultado[g.id] = modo

        # Caption con el efecto concreto del modo seleccionado sobre
        # este grupo. Ayuda a entender de un vistazo qué sedes se
        # están habilitando o preferenciando sin abrir el editor.
        if modo == "DURO":
            duras = cfg_grupo.sedes_duras
            if duras:
                st.caption(
                    "🔒 **DURO**: sólo se admiten aulas en → "
                    + _fmt_lista(duras)
                )
            else:
                st.caption(
                    "🔒 **DURO**: set vacío → fallback permisivo "
                    "(cualquier sede es admisible). Configuralo en "
                    "**Materias → 📦 Grupos** si querés restringir."
                )
        else:
            blandas = cfg_grupo.sedes_blandas_ordenadas
            if blandas:
                preferida = sede_nombre.get(blandas[0]) or blandas[0]
                alt = [
                    (sede_nombre.get(sid) or sid) for sid in blandas[1:]
                ]
                if alt:
                    st.caption(
                        f"🎯 **BLANDO**: sede preferida → **{preferida}**; "
                        f"alternativas (con costo) → "
                        + ", ".join(alt)
                    )
                else:
                    st.caption(
                        f"🎯 **BLANDO**: sede preferida → **{preferida}** "
                        "(sin alternativas configuradas)."
                    )
            else:
                st.caption(
                    "🎯 **BLANDO**: lista blanda vacía → este grupo no "
                    "tiene sede preferida (cualquier sede, sin preferencia). "
                    "Configuralo en **Materias → 📦 Grupos**."
                )
        st.divider()
    return resultado


# =============================================================================
# Summary del último run
# =============================================================================

def _render_summary(run: LPRunDB) -> None:
    """Renderiza el resumen del LPRunDB en métricas + nota de status.

    Se asume que el caller lo envuelve dentro del expander principal
    del "Asignador de aulas".
    """
    status_emoji = {
        "optimal": "✅",
        "infeasible": "❌",
        "infeasible_estructural": "❌",
        "timeout": "⏱️",
        "error": "⚠️",
    }.get(run.status, "❔")
    _status_humano = {
        "optimal": "resuelta",
        "infeasible": "no se pudo resolver",
        "infeasible_estructural": "no se pudo resolver (bloqueo estructural)",
        "timeout": "se agotó el tiempo",
        "error": "hubo un error",
    }.get(run.status, run.status)
    if _aviso_sin_prueba_de_optimalidad(run) is not None:
        _status_humano += " (tiempo máximo alcanzado: sin prueba de optimalidad)"
    st.markdown(
        f"**{status_emoji} Estado:** {_status_humano}  \n"
        f"**🕒 Corrida:** {formatear_hora_local(run.run_at)}"
    )

    # Fase 8.2: bloque veredicto (persistido en details_json).
    _render_veredicto(run)

    if run.error_message:
        st.error(run.error_message)


def _aviso_sin_prueba_de_optimalidad(run: LPRunDB) -> str | None:
    """Aviso cuando la corrida cortó por tiempo con una solución factible.

    CBC encontró una asignación y se aplicó, pero no llegó a probar que sea
    la óptima. Las corridas viejas (sin el campo ``proved_optimal``) no
    avisan.
    """
    import json
    try:
        details = json.loads(run.details_json or "{}")
    except (TypeError, ValueError):
        return None
    veredicto = details.get("veredicto") or {}
    if veredicto.get("proved_optimal") is False and run.status == "optimal":
        return (
            "⚠️ Se alcanzó el tiempo máximo de resolución: la asignación es "
            "factible y quedó aplicada, pero sin prueba de optimalidad "
            "(puede existir una mejor). Aumentá el tiempo máximo para "
            "intentar probarla."
        )
    return None


def _horarios_sin_aula_a_mostrar(veredicto: dict) -> list:
    """Horarios que el veredicto puede listar como «sin aula».

    Sólo una corrida ``optimal`` escribe aulas; con otro estado el plan
    conserva las que tenía. Las corridas viejas guardaron igual la lista de
    lo que faltaba en la solución, así que se filtra también al leer.
    """
    if veredicto.get("status") != "optimal":
        return []
    return veredicto.get("horarios_sin_asignar") or []


def _render_veredicto(run: LPRunDB) -> None:
    """Extrae y renderiza el bloque `veredicto` del details_json."""
    import json
    try:
        details = json.loads(run.details_json or "{}")
    except (TypeError, ValueError):
        return
    veredicto = details.get("veredicto")
    if not veredicto:
        return
    with st.container(border=True):
        st.markdown("### 📋 Veredicto de la corrida")
        resumen = veredicto.get("resumen", "")
        status = veredicto.get("status", "")
        if status == "optimal":
            st.success(resumen)
            aviso = _aviso_sin_prueba_de_optimalidad(run)
            if aviso:
                st.warning(aviso)
        elif status.startswith("infeasible"):
            st.error(resumen)
        elif status == "timeout":
            st.warning(resumen)
        else:
            st.info(resumen)

        # Causa concreta (si aplica).
        causa = veredicto.get("causa_infactibilidad")
        if causa:
            st.markdown(f"**Causa detectada**: {causa}")

        # Bloqueos diagnosticados (pre-solve).
        bloqueos = veredicto.get("bloqueos_diagnosticados") or []
        if bloqueos:
            with st.expander(
                f"🔴 Detalle de {len(bloqueos)} bloqueo(s) pre-solve",
                expanded=(status == "infeasible_estructural"),
            ):
                for b in bloqueos[:10]:
                    st.markdown(
                        f"**{nombre_regla(b.get('codigo_regla', '?'))}** · "
                        f"{b.get('titulo', '')}"
                    )
                    st.markdown(b.get("detalle", ""))
                    st.markdown("---")
                if len(bloqueos) > 10:
                    st.caption(f"(+ {len(bloqueos) - 10} más)")

        # Horarios sin asignar (si LP corrió pero dejó horarios afuera).
        sin_asig = _horarios_sin_aula_a_mostrar(veredicto)
        if sin_asig:
            with st.expander(
                f"❓ {len(sin_asig)} horario(s) presenciales sin aula",
                expanded=False,
            ):
                st.caption(
                    "Estos horarios están en el modelo pero no "
                    "recibieron aula. Suele indicar infactibilidad "
                    "parcial o horarios sin aulas compatibles."
                )
                for hid in sin_asig[:20]:
                    st.text(f"  · {hid}")
                if len(sin_asig) > 20:
                    st.caption(f"(+ {len(sin_asig) - 20} más)")

        # Restricciones activas (transparencia total).
        rest = veredicto.get("restricciones_activas") or {}
        if rest:
            with st.expander(
                "⚙️ Parámetros usados en esta corrida",
                expanded=False,
            ):
                for k, v in sorted(rest.items()):
                    st.markdown(f"- **{k}**: `{v}`")

    _n_sobre_corrida, _n_sub_corrida = ocupacion_de_la_corrida(run)
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric(
        "Horarios totales", run.n_horarios_total,
        help=(
            "Cantidad total de horarios del plan que la asignación "
            "consideró. Excluye horarios virtuales (que no requieren "
            "aula por definición)."
        ),
    )
    c2.metric(
        "Asignados", run.n_horarios_asignados,
        help=(
            "Horarios a los que la asignación les encontró aula. "
            "Idealmente coincide con Horarios totales; si es menor, "
            "hay horarios sin aula (revisar el diagnóstico)."
        ),
    )
    c3.metric(
        "Horarios reasignados", run.n_horarios_reasignados,
        help=(
            "Cantidad de horarios del patrón cuya aula cambió respecto "
            "al valor previo. Un valor bajo puede significar que la "
            "asignación anterior ya era óptima, que la mayoría de los "
            "horarios están pinneados como manuales, o que los "
            "parámetros de esta corrida no afectan la solución."
        ),
    )
    c4.metric(
        "Sobre-ocupados (de la última corrida)", _n_sobre_corrida,
        help=(
            "Horarios en aulas más chicas que los inscriptos esperados "
            "(esperados > capacidad), contados al terminar la última "
            "corrida. Es la misma definición que 'Calidad del "
            "resultado', que cuenta el estado actual del plan (puede "
            "cambiar si editás aulas después). Idealmente cero."
        ),
    )
    c5.metric(
        "Sub-utilizados (de la última corrida)", _n_sub_corrida,
        help=(
            "Horarios en aulas mucho más grandes que los inscriptos "
            "esperados (esperados < capacidad · (1 − tolerancia de "
            "subutilización)), contados al terminar la última corrida; "
            "misma definición que 'Calidad del resultado'. No es un "
            "problema grave, pero indica margen "
            "de mejora de ajuste (aulas grandes que podrían usarse "
            "para grupos más grandes)."
        ),
    )

    c6, c7, c8 = st.columns(3)
    if run.objective_value is not None:
        c6.metric(
            "Costo total", f"{run.objective_value:.2f}",
            help=(
                "Puntaje del ajuste global calculado por la asignación: "
                "suma ponderada de la sobre-ocupación (penalizada con "
                "el peso de sobre-ocupación) y de la sub-utilización "
                "(penalizada con el peso de sub-utilización). Cuanto "
                "más bajo, mejor. Sirve para comparar corridas entre "
                "sí; el número absoluto por sí solo no dice mucho."
            ),
        )
    if run.solver_seconds is not None:
        c7.metric(
            "Tiempo de resolución (s)", f"{run.solver_seconds:.2f}",
            help=(
                "Cuánto tardó la asignación en encontrar la solución. "
                "Si se acerca al tiempo máximo configurado, la solución "
                "puede no ser óptima."
            ),
        )
    c8.metric(
        "Manuales respetadas", run.n_ediciones_manuales_respetadas,
        help=(
            "Aulas asignadas manualmente que la corrida decidió NO "
            "modificar (respetadas por el toggle 'Respetar ediciones "
            "manuales'). Si el toggle está desactivado, siempre es 0."
        ),
    )

    with st.expander("⚙️ Configuración aplicada", expanded=False):
        st.write({
            "Aplicar desde la fecha": run.fecha_desde.isoformat(),
            "Peso sobre-ocupación": run.lambda_over,
            "Peso sub-utilización": run.lambda_under,
            "Tolerancia sobre-ocupación": run.tol_over,
            "Tolerancia sub-utilización": run.tol_under,
            "Respetar ediciones manuales": run.respetar_ediciones_manuales,
            "Tiempo máximo de resolución (s)": run.timeout_seconds,
        })


# =============================================================================
# Métricas en vivo del estado de asignaciones
# =============================================================================

def _compute_estado_metricas(
    session: Session, plan_id: str, latest: LPRunDB | None,
) -> dict:
    """Recorre el patrón en vivo y calcula métricas del estado actual:

    - ``asignados`` / ``total``: horarios (no virtuales) con aula.
    - ``sobre``: horarios con ``esperados > cap`` (misma definición que Calidad).
    - ``manuales``: horarios con ``aula_asignada_manualmente=True``.
    - ``colisiones``: cantidad de pares de horarios que comparten
      aula y se superponen en el mismo día.

    Las tolerancias se toman del último ``LPRunDB`` (si existe) para
    mantener consistencia con la corrida vigente. Si no hay run,
    fallback a los defaults de ``LPConfig``.
    """
    from src.services.plan_generation_service import (
        get_inscriptos_esperados_por_comision,
    )
    from src.services.resolucion_jerarquica import resolve_virtual
    from src.database.models import (
        AulaDB, DictadoCicloDB, DictadoDB, MateriaDB,
    )

    plan = session.get(PlanificacionCursadaDB, plan_id)
    if plan is None:
        return {
            "asignados": 0, "total": 0, "sobre": 0,
            "manuales": 0, "colisiones": 0,
        }

    com_ids = list(session.exec(
        select(ComisionDB.id).where(
            ComisionDB.plan_cursada_id == plan_id,
        )
    ).all())
    if not com_ids:
        return {
            "asignados": 0, "total": 0, "sobre": 0,
            "manuales": 0, "colisiones": 0,
        }

    horarios = list(session.exec(
        select(HorarioDB).where(
            HorarioDB.comision_id.in_(com_ids)  # type: ignore[attr-defined]
        )
    ).all())

    # Filtrar virtuales usando la resolución jerárquica (misma lógica
    # que el LP y el detalle en vivo).
    materia_codigos = sorted({h.codigo_materia for h in horarios})
    materias = list(session.exec(
        select(MateriaDB).where(
            MateriaDB.codigo.in_(materia_codigos)  # type: ignore[attr-defined]
        )
    ).all()) if materia_codigos else []
    materia_virtual = {m.codigo: m.virtual for m in materias}
    materia_dictado_virtual: dict[str, bool | None] = {}
    if plan.ciclo_id is not None:
        for mc, v in session.exec(
            select(DictadoDB.materia_codigo, DictadoDB.virtual)
            .join(DictadoCicloDB, DictadoDB.id == DictadoCicloDB.dictado_id)  # type: ignore[arg-type]
            .where(DictadoCicloDB.ciclo_id == plan.ciclo_id)
        ).all():
            materia_dictado_virtual[mc] = v

    horarios_no_virt = [
        h for h in horarios
        if not resolve_virtual(
            horario_virtual=h.virtual,
            dictado_virtual=materia_dictado_virtual.get(h.codigo_materia),
            materia_virtual=materia_virtual.get(h.codigo_materia, False),
        )
    ]
    total = len(horarios_no_virt)
    asignados = sum(1 for h in horarios_no_virt if h.aula_id is not None)
    manuales = sum(
        1 for h in horarios_no_virt if h.aula_asignada_manualmente
    )

    # Sobre-ocupación en vivo (estado actual del plan).
    esperados_por_com = get_inscriptos_esperados_por_comision(
        session, plan_id,
    )
    aula_ids = {h.aula_id for h in horarios_no_virt if h.aula_id}
    aulas_db = list(session.exec(
        select(AulaDB).where(
            AulaDB.id.in_(aula_ids)  # type: ignore[attr-defined]
        )
    ).all()) if aula_ids else []
    cap_por_aula = {a.id: a.capacidad for a in aulas_db}
    sobre = 0
    for h in horarios_no_virt:
        if h.aula_id is None:
            continue
        insc = float(esperados_por_com.get(h.comision_id, 0.0) or 0.0)
        cap = cap_por_aula.get(h.aula_id, 0)
        # Misma definición que "Calidad del resultado" (R5-04, D-080).
        if clasificar_ocupacion(insc, cap, 0.0) == "sobre":
            sobre += 1

    # Colisiones: dos horarios del plan comparten aula y se superponen
    # en día/franja. Sólo miramos horarios con aula asignada.
    colisiones = 0
    por_aula: dict[str, list[HorarioDB]] = {}
    for h in horarios_no_virt:
        if h.aula_id is not None:
            por_aula.setdefault(h.aula_id, []).append(h)
    for lista in por_aula.values():
        for i, h1 in enumerate(lista):
            for h2 in lista[i + 1:]:
                if h1.dia != h2.dia:
                    continue
                if not (
                    h1.hora_fin <= h2.hora_inicio
                    or h2.hora_fin <= h1.hora_inicio
                ):
                    colisiones += 1

    # Desactualizados: horarios cuya aula actual ya NO es compatible
    # con las reglas vigentes (R2 tipo, R5 lab, R8 sede admisible).
    # Detecta asignaciones heredadas de corridas viejas donde las
    # reglas eran distintas (ej: se cambió la carrera admisible de
    # una comisión, o la sede default de comunes, o el tipo de aula).
    desactualizados = _contar_desactualizados(
        session, plan_id, horarios_no_virt,
    )

    return {
        "asignados": asignados, "total": total,
        "sobre": sobre, "manuales": manuales,
        "colisiones": colisiones,
        "desactualizados": desactualizados,
    }


def _contar_desactualizados(
    session: Session, plan_id: str, horarios_no_virt: list[HorarioDB],
) -> dict:
    """Detecta horarios cuyo ``aula_id`` actual ya no es admisible
    según las reglas vigentes (compat matrix del LP).

    Devuelve ``{"count": int, "detalle": list[dict]}`` con los primeros
    N desactualizados para mostrar en el banner.

    Razón habitual: la asignación fue seteada por una corrida vieja
    del LP, y desde entonces cambió alguna regla (R8 sede admisible,
    tipo de aula, compatibilidad lab). El aula está seteada pero el
    LP la rechazaría hoy — el flujo se ve inconsistente al usuario
    (aparecen "aulas libres" en franjas saturadas porque hay horarios
    que "escaparon" a sedes que hoy no admiten).

    Nota sobre modos por-grupo: si la última corrida usó BLANDO para
    algún grupo, las asignaciones "alternativas" (a la sede que no es
    la preferida) son completamente legítimas — no son
    desactualizaciones. Para evitar falsos positivos, este chequeo
    reconstruye ``LPConfig`` con los modos por-grupo de la última
    corrida y usa ese ``compat``. Sólo marca como desactualizado un
    horario que **hoy** no es compatible con la config que la corrida
    efectivamente usó (típicamente porque cambiaron datos de sede,
    tipo de aula o el grupo de la materia después de la corrida).
    """
    import json as _json
    from src.services.asignacion_aulas_service import (
        build_inputs, LPConfig,
    )
    from src.database.models import LPRunDB

    # Reconstruir LPConfig desde el snapshot de la última corrida del
    # plan — así la detección refleja exactamente la config con la que
    # se asignaron las aulas actuales. Si no hay corridas (o un grupo es
    # posterior a ellas), vale el modo guardado en el grupo.
    from src.services.grupo_materia_service import modos_de_los_grupos
    modos_por_grupo: dict[str, str] = modos_de_los_grupos(session)
    forzar_misma_sede = False
    last_run = session.exec(
        select(LPRunDB)
        .where(LPRunDB.plan_cursada_id == plan_id)
        .order_by(LPRunDB.run_at.desc())  # type: ignore[attr-defined]
        .limit(1)
    ).first()
    if last_run is not None:
        try:
            d = _json.loads(last_run.details_json or "{}")
            ra = (d.get("veredicto", {}) or {}).get(
                "restricciones_activas", {}
            )
            modos_por_grupo.update(ra.get("modos_por_grupo") or {})
            forzar_misma_sede = bool(
                ra.get("forzar_misma_sede_por_comision", False)
            )
        except (ValueError, TypeError):
            pass

    cfg = LPConfig(
        modos_por_grupo=modos_por_grupo,
        forzar_misma_sede_por_comision=forzar_misma_sede,
    )

    try:
        inputs = build_inputs(session, plan_id, cfg)
    except Exception:
        return {"count": 0, "detalle": []}

    horario_ids_lp = {h.id for h in inputs.horarios}
    desactualizados: list[dict] = []
    for h in horarios_no_virt:
        if h.aula_id is None:
            continue
        if h.id not in horario_ids_lp:
            # Filtrado del LP (virtual, sin forecast, etc.); no
            # aplica compat.
            continue
        if not inputs.compat.get((h.id, h.aula_id), False):
            desactualizados.append({
                "horario_id": h.id,
                "codigo_materia": h.codigo_materia,
                "dia": h.dia,
                "hora_inicio": h.hora_inicio.strftime("%H:%M"),
                "hora_fin": h.hora_fin.strftime("%H:%M"),
                "aula_id": h.aula_id,
                "manual": h.aula_asignada_manualmente,
            })

    return {
        "count": len(desactualizados),
        "detalle": desactualizados,
    }


def _render_estado_metricas(metricas: dict) -> None:
    """Renderiza la fila de métricas top del expander Estado de
    Asignaciones + banner de desactualizados si aplica."""
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric(
        "Asignados",
        f"{metricas['asignados']}/{metricas['total']}",
        help=(
            "Horarios presenciales del plan con aula asignada, sobre "
            "el total de horarios no virtuales. Si es menor al total, "
            "hay horarios sin aula todavía."
        ),
    )
    c2.metric(
        "Sobre-ocupados",
        metricas["sobre"],
        help=(
            "Horarios cuyo aula asignada tiene capacidad menor a los "
            "inscriptos esperados (estado actual del plan; misma "
            "definición que 'Calidad del resultado'). Idealmente cero."
        ),
    )
    if metricas["colisiones"] > 0:
        c3.metric(
            "Colisiones ⚠️",
            metricas["colisiones"],
            help=(
                "Pares de horarios que comparten aula y se superponen "
                "en el mismo día/franja. NO debería haber ninguna — "
                "significa que dos clases pretenden usar la misma aula "
                "al mismo tiempo."
            ),
        )
    else:
        c3.metric(
            "Colisiones",
            0,
            help=(
                "Pares de horarios que comparten aula y se superponen "
                "en el mismo día/franja. Cero es el valor esperado."
            ),
        )
    c4.metric(
        "Manuales protegidos 🔒",
        metricas["manuales"],
        help=(
            "Horarios con aula fijada por el usuario que el asignador "
            "va a respetar como restricción en la próxima corrida."
        ),
    )
    desact = metricas.get("desactualizados", {"count": 0, "detalle": []})
    n_desact = desact.get("count", 0)
    if n_desact > 0:
        c5.metric(
            "Desactualizados ⚠️",
            n_desact,
            help=(
                "Horarios cuya aula actual ya no es admisible según las "
                "reglas vigentes (sede/tipo/compatibilidad lab). Suelen "
                "ser herencia de una corrida vieja del LP con reglas "
                "distintas — el asignador las rechazaría hoy."
            ),
        )
    else:
        c5.metric(
            "Desactualizados",
            0,
            help=(
                "Horarios cuya aula actual ya no es admisible según "
                "las reglas vigentes. Cero es el valor esperado."
            ),
        )


def _render_banner_desactualizados(
    session: Session, metricas: dict,
) -> None:
    """Banner explicativo cuando hay asignaciones desactualizadas.

    Se muestra arriba del contenido del panel para dejar claro por
    qué las métricas y las 'aulas libres' pueden parecer
    inconsistentes (ver hallazgo del usuario 2026-09-03).
    """
    desact = metricas.get("desactualizados", {"count": 0, "detalle": []})
    n_desact = desact.get("count", 0)
    if n_desact == 0:
        return

    detalle = desact.get("detalle", [])
    st.warning(
        f"⚠️ **{n_desact} horario(s) tienen aulas que ya no son "
        f"admisibles según las reglas vigentes.** Esto suele pasar "
        f"cuando la última corrida del asignador se hizo con reglas "
        f"distintas (carrera admisible de una comisión, sede default "
        f"de comunes, tipo de aula, etc.) y desde entonces cambiaron.\n"
        f"\n**Consecuencia visible**: el mapa de saturación y las "
        f"'aulas libres' pueden parecer contradictorios — hay aulas "
        f"libres en franjas 'saturadas' porque algunos horarios "
        f"están usando aulas de sedes que hoy no los admiten. Al "
        f"correr el asignador de nuevo, esos horarios se moverían a "
        f"su sede correcta y la saturación real quedaría expuesta."
    )
    with st.expander(
        f"Ver detalle de los {n_desact} horarios desactualizados",
        expanded=False,
    ):
        from src.database.models import AulaDB, SedeDB
        aula_ids = {d["aula_id"] for d in detalle if d.get("aula_id")}
        aulas_db = list(session.exec(
            select(AulaDB).where(
                AulaDB.id.in_(aula_ids)  # type: ignore[attr-defined]
            )
        ).all()) if aula_ids else []
        aula_map = {a.id: a for a in aulas_db}
        sede_ids = {a.sede_id for a in aulas_db if a.sede_id}
        sede_map = {
            s.id: s.nombre for s in session.exec(
                select(SedeDB).where(
                    SedeDB.id.in_(sede_ids)  # type: ignore[attr-defined]
                )
            ).all()
        } if sede_ids else {}

        st.caption(
            "Muestro hasta 50 desactualizados. Al correr la "
            "asignación de nuevo, el LP va a intentar re-ubicarlos "
            "en aulas admisibles."
        )
        rows: list[dict] = []
        for d in detalle[:50]:
            aula = aula_map.get(d.get("aula_id"))
            sede_nom = (
                sede_map.get(aula.sede_id, "?") if aula else "—"
            )
            rows.append({
                "Materia": d.get("codigo_materia", ""),
                "Día": d.get("dia", ""),
                "Horario": (
                    f"{d.get('hora_inicio')}–{d.get('hora_fin')}"
                ),
                "Aula actual": (
                    f"{sede_nom} · {aula.nombre}"
                    if aula else "(aula borrada)"
                ),
                "Manual": "🔒" if d.get("manual") else "",
            })
        import pandas as pd
        st.dataframe(
            pd.DataFrame(rows),
            width="stretch",
            hide_index=True,
        )


# =============================================================================
# Public API
# =============================================================================

@st.fragment
def _fragmento_mapa(plan_id: str, key_ns: str) -> None:
    """Mapa de saturación como fragmento: un clic en sus controles vuelve a
    ejecutar sólo esto y no toda la página de Cursada (7 a 10 s por clic en
    la base de la demo, revisión del asignador, hallazgo 2).

    Abre su propia sesión (la del panel se cierra al terminar la corrida
    completa del script) y lee los modos DURO/BLANDO de los radios del
    formulario, que viven en ``session_state``.
    """
    import json

    from src.database.connection import get_session
    from src.ui.asignacion_resultado_ui import render_mapa

    with next(get_session()) as sesion:
        latest = get_latest_run(sesion, plan_id)
        respaldo = None
        if latest is not None:
            respaldo = json.loads(
                latest.details_json or "{}"
            ).get("heatmap_por_sede")
        render_mapa(
            sesion, plan_id, key_ns=f"{key_ns}_res",
            modos_por_grupo=_modos_efectivos(
                sesion, key_ns, st.session_state,
            ),
            con_ocupacion=latest is not None,
            heatmap_respaldo=respaldo,
        )


def render_panel(session: Session, plan_id: str, key_ns: str = "asig") -> None:
    """Punto de entrada del tab 'Aulas' en la página de Planes."""
    ok, problemas = _precheck(session, plan_id)
    if not ok:
        for p in problemas:
            st.error(p)
        return

    # Sugerencias antes de correr — informativas, no bloquean.
    from src.services.plan_actions_service import (
        preview_auto_completar_tipos,
    )
    _autotipos_prev = preview_auto_completar_tipos(session, plan_id)
    if _autotipos_prev.total > 0:
        st.warning(
            f"💡 Hay **{_autotipos_prev.total} horario(s)** con tipo "
            "todavía sin determinar que se podrían completar "
            "automáticamente a partir de las horas declaradas en sus "
            "materias "
            f"({len(_autotipos_prev.a_teorica)} a teórica, "
            f"{len(_autotipos_prev.a_laboratorio)} a laboratorio). "
            "Aplicalo desde **🔧 Acciones del plan → Auto-completar "
            "tipo de horarios** para que las vistas e informes los "
            "muestren bien. La asignación igual los deduce sola al "
            "correr, así que no bloquea esta corrida."
        )

    latest = get_latest_run(session, plan_id)

    # ======================================================
    # Expander: Asignador de Aulas (correr nueva corrida + resumen)
    # → PRIMERO para que sea lo primero que ve el usuario.
    # ======================================================
    cfg = None
    with st.expander(
        "🏛️ Asignador de aulas",
        expanded=True,
    ):
        if latest is not None:
            _render_summary(latest)
        else:
            st.info(
                "Configurá los parámetros abajo y apretá "
                "**🚀 Asignar aulas** para correr por primera vez."
            )

        with st.expander(
            "🚀 Correr la asignación (config + botón)",
            expanded=latest is None,
        ):
            st.markdown(
                "Configurá los parámetros y apretá **🚀 Asignar "
                "aulas** para correr una nueva corrida."
            )
            st.caption(
                "ℹ️ La asignación intenta encontrar un aula a cada "
                "horario presencial del plan. Los horarios virtuales "
                "cuentan para las horas de teoría y laboratorio de la "
                "materia pero no toman aula. Si la asignación no "
                "resuelve, revisá el chequeo de factibilidad "
                "estructural abajo."
            )

            cfg = _render_config_form(session, plan_id, key_ns)

        # El semáforo es lo que anticipa lo estructural antes de resolver:
        # vive en su propio expander, visible haya o no una corrida.
        with st.expander(
            "🚦 Chequeo de factibilidad",
            expanded=latest is None,
        ):
            _render_check_factibilidad(session, plan_id, key_ns)

    if cfg is not None:
        with st.spinner("Asignando aulas…"):
            run = run_lp(session, plan_id, cfg)
        if run.status == "optimal":
            st.success(
                f"Asignación resuelta en {run.solver_seconds:.2f}s. "
                f"{run.n_horarios_reasignados} horario(s) reasignado(s)."
            )
        else:
            _mensajes_status = {
                "infeasible": "no se encontró solución válida",
                "infeasible_estructural": (
                    "el chequeo estructural detectó bloqueos antes "
                    "del solve"
                ),
                "timeout": "se agotó el tiempo máximo",
                "error": "hubo un error inesperado",
            }
            _msg = _mensajes_status.get(run.status, run.status)
            st.error(
                f"La asignación no resolvió: {_msg}. Mirá el "
                "**📋 Veredicto de la corrida** arriba para el detalle."
            )
        st.rerun()

    # ======================================================
    # Expander: Estado de Asignaciones (métricas + mapa + tabla)
    # → SEGUNDO: mapa de saturación como visor de factibilidad.
    # ======================================================
    metricas = _compute_estado_metricas(session, plan_id, latest)
    _render_banner_desactualizados(session, metricas)
    with st.expander(
        "📊 Estado de asignaciones y mapa de saturación",
        expanded=False,
    ):
        st.caption(
            "Este panel funciona en dos modos: **antes** de correr el "
            "asignador, el mapa de saturación te ayuda a analizar si "
            "el plan es factible (dónde puede haber demanda mayor a "
            "la oferta de aulas). **Después** de correr el asignador, "
            "muestra además el detalle del resultado. Usá el mapa "
            "junto con el 🚦 chequeo de factibilidad para detectar "
            "fuentes de infactibilidad antes de correr el LP."
        )
        _render_estado_metricas(metricas)
        st.markdown("---")
        _fragmento_mapa(plan_id, key_ns)
        if latest is not None:
            from src.ui.asignacion_resultado_ui import render_resultado
            render_resultado(session, latest, key_ns=f"{key_ns}_res")
        else:
            st.info(
                "Todavía no se ejecutó ninguna asignación para este "
                "plan. Corré la asignación arriba para ver el detalle "
                "por horario."
            )

    # ======================================================
    # Expander: Gestión de Asignaciones (edición manual + cronograma)
    # ======================================================
    with st.expander("🛠️ Gestión de asignaciones", expanded=False):
        st.caption(
            "Editá manualmente las asignaciones de aulas de cada "
            "horario, marcá cambios como manuales para que la próxima "
            "corrida del asignador los respete, y revisá el cronograma "
            "de cada aula."
        )
        from src.ui.aula_cronograma_view import render_aula_cronograma
        render_aula_cronograma(session, plan_id, key_ns=f"{key_ns}_aula")

