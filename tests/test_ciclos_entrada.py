"""Rediseño de la entrada de Ciclos (D-035 / D-037, variante compacta).

Cada dictado (o falta de dictado) es un contenedor con borde con un estado
resumido arriba a la derecha y dos bloques: 📚 catálogo de la materia (datos y
Recursado, valen para todos los ciclos) y 📆 en este ciclo (estado, modalidad,
🔶 excepciones y acciones).
"""

from __future__ import annotations

from sqlmodel import Session, select

from src.database.models import CarreraDB, DictadoDB, MateriaDB, PlanEstudioDB
from src.services.dictado_service import create_dictado_for_materia

from tests.test_ciclos_estado_obsoleto import (  # noqa: F401  (fixtures y helpers)
    _abrir, _materia, _otra_sesion, base_temporal,
)


# --- helpers ---------------------------------------------------------------

def _hijos(bloque):
    for c in bloque.children.values():
        yield c
        if hasattr(c, "children"):
            yield from _hijos(c)


def _con_borde(bloque):
    return [
        c for c in _hijos(bloque)
        if getattr(c, "type", None) == "flex_container"
        and c.proto.flex_container.border
    ]


def _textos_de(bloque) -> str:
    return "\n".join(
        str(getattr(c, "value", "")) for c in _hijos(bloque)
        if type(c).__name__ in ("Markdown", "Caption")
    )


def _entrada(at, codigo):
    """La entrada de la materia en la grilla: el contenedor con borde más chico
    que tiene su título `**codigo** —` y el bloque de catálogo (el panel de
    arriba también lista la materia, pero sin catálogo)."""
    candidatos = []
    for b in _con_borde(at.main):
        texto = _textos_de(b)
        if f"**{codigo}** —" in texto and "CATÁLOGO DE LA MATERIA" in texto:
            candidatos.append((sum(1 for _ in _hijos(b)), b))
    assert candidatos, f"no hay entrada para {codigo}"
    return min(candidatos, key=lambda x: x[0])[1]


def _nuevas(eng, ids, *, carrera_dicta=True):
    """M2 (plan 2C: del otro cuatrimestre), M3 (1C sin dictado), M4 (2C sin dictado)."""
    with Session(eng) as s:
        s.get(CarreraDB, "K").dicta_recursado = carrera_dicta
        for cod, cuatri in (("M2", "2C"), ("M3", "1C"), ("M4", "2C")):
            s.add(MateriaDB(codigo=cod, nombre=f"Materia {cod}", periodo="cuatrimestral", active=True))
            s.flush()
            s.add(PlanEstudioDB(
                plan_version_id=ids["pv1"], materia_codigo=cod, carrera_codigo="K",
                anio_plan=1, cuatrimestre_plan=cuatri,
            ))
        s.commit()
        create_dictado_for_materia(s, "2026-1C", "M2")  # M2 con dictado a mano


def _dictado(eng, codigo):
    with Session(eng) as s:
        return s.exec(select(DictadoDB).where(DictadoDB.materia_codigo == codigo)).first()


# --- contenedor y bloques --------------------------------------------------

def test_cada_entrada_es_un_contenedor_con_borde_con_dos_bloques_con_borde(base_temporal):
    at = _abrir()
    entrada = _entrada(at, "M1")
    bloques = [b for b in _con_borde(entrada)]
    textos = [_textos_de(b) for b in bloques]
    assert any("CATÁLOGO DE LA MATERIA" in t and "todos los ciclos" in t for t in textos)
    assert any("EN ESTE CICLO" in t and "2026-1C" in t for t in textos)


def test_el_catalogo_muestra_los_datos_de_la_materia(base_temporal):
    eng, _ = base_temporal
    with Session(eng) as s:
        m = s.get(MateriaDB, "M1")
        m.horas_semanales, m.virtual = 3.0, True
        s.commit()
    texto = _textos_de(_entrada(_abrir(), "M1"))
    assert "Año" in texto and "1°" in texto and "1C" in texto
    assert "3" in texto and "h/sem" in texto
    assert "virtual" in texto


def test_el_selector_de_recursado_esta_en_el_catalogo_y_no_se_trunca(base_temporal):
    at = _abrir()
    sel = next(s for s in at.selectbox if s.key and s.key.startswith("rec_mat_") and s.key.endswith("_M1"))
    assert sel.label == "Recursado"
    assert list(sel.options) == ["Como la carrera", "Sí", "No"]
    assert sel.value == "Como la carrera"
    catalogo = next(b for b in _con_borde(_entrada(at, "M1")) if "CATÁLOGO" in _textos_de(b))
    assert sel.key in {getattr(c, "key", None) for c in _hijos(catalogo)}


def test_el_selector_de_modalidad_esta_en_el_ciclo_con_sus_opciones(base_temporal):
    at = _abrir()
    sel = next(s for s in at.selectbox if s.key and s.key.startswith("virtual_"))
    assert sel.label == "Modalidad"
    assert list(sel.options) == ["Como la materia", "Virtual", "Presencial"]
    ciclo = next(b for b in _con_borde(_entrada(at, "M1")) if "EN ESTE CICLO" in _textos_de(b))
    assert sel.key in {getattr(c, "key", None) for c in _hijos(ciclo)}
    boton = next(c for c in _hijos(ciclo) if getattr(c, "key", "") and c.key.startswith("btn_borrar_"))
    assert boton.label == "🗑️ Borrar dictado"


def test_el_estado_resumido_va_arriba_de_cada_entrada(base_temporal):
    entrada = _entrada(_abrir(), "M1")
    assert any(
        type(c).__name__ == "Markdown" and "text-align:right" in c.value
        and "🟢 Con dictado" in c.value
        for c in _hijos(entrada)
    )


# --- excepciones 🔶 --------------------------------------------------------

def test_sin_excepciones_no_hay_marca(base_temporal):
    entrada = _entrada(_abrir(), "M1")
    assert "🔶" not in _textos_de(entrada)


def test_excepcion_de_recursado_se_ve_en_el_estado_y_en_la_banda(base_temporal):
    eng, ids = base_temporal
    _nuevas(eng, ids, carrera_dicta=False)
    texto = _textos_de(_entrada(_abrir(), "M2"))
    assert "🟢 Con dictado · 🔶 Excepción de Recursado" in texto
    assert "🔶 <b>Excepción:</b>" in texto and "Recursado" in texto and "no se dicta en este cuatrimestre" in texto
    assert "sólo virtual" not in texto


def test_excepcion_de_modalidad_se_ve_aunque_recursado_no_sea_la_causa(base_temporal):
    eng, _ = base_temporal
    _otra_sesion(eng, lambda s: setattr(s.exec(select(DictadoDB)).first(), "virtual", True))
    texto = _textos_de(_entrada(_abrir(), "M1"))
    assert "🟢 Con dictado · 🌐 virtual · 🔶 Modalidad distinta a la materia" in texto
    assert "sólo virtual" in texto and "la materia es presencial" in texto
    assert "Excepción de Recursado" not in texto


def test_las_dos_excepciones_a_la_vez_aparecen_las_dos(base_temporal):
    eng, ids = base_temporal
    _nuevas(eng, ids, carrera_dicta=False)
    with Session(eng) as s:
        d = s.exec(select(DictadoDB).where(DictadoDB.materia_codigo == "M2")).first()
        d.virtual = True
        s.commit()
    texto = _textos_de(_entrada(_abrir(), "M2"))
    assert "🔶 Excepción de Recursado y de modalidad" in texto
    assert "no se dicta en este cuatrimestre" in texto
    assert "sólo virtual" in texto and "la materia es presencial" in texto


def test_el_resumen_cuenta_las_excepciones_de_las_dos_clases(base_temporal):
    eng, ids = base_temporal
    _nuevas(eng, ids, carrera_dicta=False)  # M2: excepción de Recursado
    _otra_sesion(eng, lambda s: setattr(
        s.exec(select(DictadoDB).where(DictadoDB.materia_codigo == "M1")).first(), "virtual", True,
    ))  # M1: excepción de modalidad
    at = _abrir()
    metrica = next(m for m in at.metric if m.label == "🔶 Excepciones")
    assert metrica.value == "2"


def test_una_excepcion_deliberada_no_pone_el_resumen_en_amarillo(base_temporal):
    eng, ids = base_temporal
    _nuevas(eng, ids, carrera_dicta=False)  # M2: excepción de Recursado
    with Session(eng) as s:  # M3 ya no falta (M4, de 2C, no corresponde)
        create_dictado_for_materia(s, "2026-1C", "M3")
    at = _abrir()
    assert not any("no coincide con el plan" in w.value for w in at.warning)
    textos = "\n".join(
        str(getattr(c, "value", "")) for c in _hijos(at.main)
        if type(c).__name__ in ("Markdown", "Success", "Warning", "Info")
    )
    assert "El ciclo coincide con el plan" in textos
    assert "🔶 1 excepción" in textos and "1 excepciones" not in textos


def test_con_faltantes_el_resumen_sigue_avisando_y_cuenta_la_excepcion_en_singular(base_temporal):
    eng, ids = base_temporal
    _nuevas(eng, ids, carrera_dicta=False)  # M2 excepción, M3 y M4 faltan
    at = _abrir()
    # El resumen aparece una sola vez: es el encabezado del panel (R1-08).
    aviso = [m.value for m in at.markdown if "no coincide con el plan" in m.value]
    assert len(aviso) == 1
    assert "🔶 1 excepción" in aviso[0] and "1 excepciones" not in aviso[0]


# --- 🌐 virtual (D-051) -----------------------------------------------------

def _estado_de(at, codigo) -> str:
    entrada = _entrada(at, codigo)
    return next(
        c.value for c in _hijos(entrada)
        if type(c).__name__ == "Markdown" and "text-align:right" in c.value
    )


def _titulos_expander(at) -> str:
    return "\n".join(e.label for e in at.expander)


def _dictado_virtual(eng, codigo, valor):
    with Session(eng) as s:
        d = s.exec(select(DictadoDB).where(DictadoDB.materia_codigo == codigo)).first()
        d.virtual = valor
        s.commit()


def test_el_dictado_de_una_materia_presencial_no_dice_virtual(base_temporal):
    estado = _estado_de(_abrir(), "M1")
    assert "🟢 Con dictado" in estado and "🌐" not in estado


def test_el_dictado_hereda_virtual_de_la_materia(base_temporal):
    eng, _ = base_temporal
    with Session(eng) as s:
        s.get(MateriaDB, "M1").virtual = True
        s.commit()
    assert "🟢 Con dictado · 🌐 virtual" in _estado_de(_abrir(), "M1")


def test_el_dictado_forzado_a_virtual_dice_virtual_y_es_excepcion(base_temporal):
    eng, _ = base_temporal
    _dictado_virtual(eng, "M1", True)
    estado = _estado_de(_abrir(), "M1")
    assert "🟢 Con dictado · 🌐 virtual · 🔶" in estado


def test_el_dictado_forzado_a_presencial_en_materia_virtual_no_dice_virtual(base_temporal):
    eng, _ = base_temporal
    with Session(eng) as s:
        s.get(MateriaDB, "M1").virtual = True
        s.commit()
    _dictado_virtual(eng, "M1", False)
    estado = _estado_de(_abrir(), "M1")
    assert "🌐" not in estado and "🔶" in estado


def test_sin_dictado_no_dice_virtual_aunque_la_materia_sea_virtual(base_temporal):
    eng, ids = base_temporal
    _nuevas(eng, ids, carrera_dicta=True)
    with Session(eng) as s:
        s.get(MateriaDB, "M3").virtual = True
        s.commit()
    estado = _estado_de(_abrir(), "M3")
    assert "🔘 Sin dictado" in estado and "🌐" not in estado


def _titulo_carrera(at) -> str:
    return next(e.label for e in at.expander if e.label.startswith("🎓 K"))


def test_el_titulo_del_expander_resume_todo_en_una_linea_sin_contadores_en_cero(base_temporal):
    assert _titulo_carrera(_abrir()) == "🎓 K · Carrera K — 🟢 1 dictado"


def test_el_titulo_cuenta_virtuales_faltantes_y_excepciones(base_temporal):
    eng, ids = base_temporal
    _nuevas(eng, ids, carrera_dicta=False)  # M2 excepción de Recursado; M3 sin dictado (M4 no corresponde)
    with Session(eng) as s:
        s.get(MateriaDB, "M1").virtual = True
        s.commit()
    titulo = _titulo_carrera(_abrir())
    assert titulo == "🎓 K · Carrera K — 🟢 2 dictados · 🔘 2 sin dictado · 🌐 1 virtual · 🔶 1 excepción"


def test_una_excepcion_doble_cuenta_una_sola_vez_en_el_titulo(base_temporal):
    eng, ids = base_temporal
    _nuevas(eng, ids, carrera_dicta=False)
    _dictado_virtual(eng, "M2", True)  # M2: excepción de Recursado y de modalidad
    assert "🔶 1 excepción" in _titulo_carrera(_abrir())


def test_el_conteo_del_expander_no_cuenta_materias_virtuales_sin_dictado(base_temporal):
    eng, ids = base_temporal
    _nuevas(eng, ids, carrera_dicta=True)
    with Session(eng) as s:
        s.get(MateriaDB, "M3").virtual = True  # sin dictado: no cuenta
        s.commit()
    assert "🌐" not in _titulo_carrera(_abrir())


def test_el_expander_de_comunes_resume_dictados_y_virtuales(base_temporal):
    import uuid
    from datetime import date
    from src.database.models import CicloPlanVersionDB, PlanCarreraVersionDB
    eng, ids = base_temporal
    with Session(eng) as s:  # M1 pasa a ser compartida por K y K2
        s.add(CarreraDB(codigo="K2", nombre="Carrera K2"))
        pv3 = PlanCarreraVersionDB(
            id=str(uuid.uuid4()), carrera_codigo="K2", nombre="Plan K2",
            fecha_creacion=date(2025, 1, 1),
        )
        s.add(pv3)
        s.flush()
        s.add(CicloPlanVersionDB(ciclo_id="2026-1C", plan_version_id=pv3.id))
        s.add(PlanEstudioDB(
            plan_version_id=pv3.id, materia_codigo="M1", carrera_codigo="K2",
            anio_plan=1, cuatrimestre_plan="1C",
        ))
        s.get(MateriaDB, "M1").virtual = True
        # Una materia exclusiva de K: sin ella los filtros de año quedan vacíos.
        s.add(MateriaDB(codigo="M5", nombre="Materia 5", periodo="cuatrimestral", active=True))
        s.flush()
        s.add(PlanEstudioDB(
            plan_version_id=ids["pv1"], materia_codigo="M5", carrera_codigo="K",
            anio_plan=1, cuatrimestre_plan="1C",
        ))
        s.commit()
        create_dictado_for_materia(s, "2026-1C", "M5")
    labels = [e.label for e in _abrir().expander]
    comunes = next(l for l in labels if l.startswith("🔗 Comunes"))
    assert comunes == "🔗 Comunes — 🟢 1 dictado · 🌐 1 virtual", labels


# --- crear desde la entrada ------------------------------------------------

def test_materia_que_corresponde_y_no_tiene_dictado_ofrece_crear_dictado(base_temporal):
    eng, ids = base_temporal
    _nuevas(eng, ids, carrera_dicta=True)
    at = _abrir()
    boton = at.button(key="btn_crear_excep_exc_K_M3")
    assert boton.label == "✅ Crear dictado"
    assert "🔘 Sin dictado" in _textos_de(_entrada(at, "M3"))


def test_materia_que_recursado_no_dicta_ofrece_crear_como_excepcion(base_temporal):
    eng, ids = base_temporal
    _nuevas(eng, ids, carrera_dicta=False)
    at = _abrir()
    boton = at.button(key="btn_crear_excep_exc_K_M4")
    assert boton.label == "🔶 Crear como excepción"
    assert "no se dicta en este cuatrimestre" in _textos_de(_entrada(at, "M4"))
    boton.click()
    at.run()
    assert _dictado(eng, "M4") is not None
    assert "creado como excepción" in " ".join(t.value for t in at.toast)
    assert "🔶 Excepción de Recursado" in _textos_de(_entrada(at, "M4"))


# --- carreras plegadas -----------------------------------------------------

def test_las_carreras_arrancan_plegadas(base_temporal):
    at = _abrir()
    carrera = next(e for e in at.expander if e.label.startswith("🎓 K"))
    assert carrera.proto.expanded is False
