"""Tanda 5 (D-039/D-040): se quita la opción "Redistribuir pesos entre
comisiones" (α: coeficientes que ajustaba el LP). Pedido de Luciano: "no es algo
que se vaya a usar ... solo se usarán los valores por defecto (distribución
uniforme) o los que sobreescriba el usuario".

Estos tests fijan que no quede ni la opción ni ninguna referencia, y que las
corridas guardadas que la mencionaban sigan leyéndose.
"""
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent

# Palabras que identifican la funcionalidad quitada. "alpha" a secas no sirve:
# el pronóstico usa un alfa de suavizado exponencial (otra cosa).
PROHIBIDAS = (
    "Redistribuir pesos",
    "redistribuir pesos",
    "activar_alpha",
    "alpha_propuest",
    "aplicar_alpha",
    "alpha_resuelto",
    "_render_alpha",
)

# Archivos que la tanda 5 deja limpios, de a poco (5a UI, 5b servicio, 5c resto).
ARCHIVOS_5A = (
    "src/ui/asignacion_panel.py",
    "src/ui/asignacion_resultado_ui.py",
)
ARCHIVOS_5B = (
    "src/services/asignacion_aulas_service.py",
)


@pytest.mark.parametrize("ruta", ARCHIVOS_5A)
def test_la_interfaz_no_menciona_la_redistribucion_de_pesos(ruta):
    texto = (RAIZ / ruta).read_text(encoding="utf-8")
    encontradas = [p for p in PROHIBIDAS if p in texto]
    assert encontradas == [], f"{ruta} todavía menciona {encontradas}"


def test_el_panel_ya_no_ofrece_el_interruptor():
    from src.ui import asignacion_resultado_ui as ui

    assert not hasattr(ui, "_render_alpha_propuesto")


# --------------------------------------------------------------------------
# 5b: el servicio
# --------------------------------------------------------------------------

@pytest.mark.parametrize("ruta", ARCHIVOS_5B)
def test_el_servicio_no_menciona_la_redistribucion_de_pesos(ruta):
    texto = (RAIZ / ruta).read_text(encoding="utf-8")
    encontradas = [p for p in PROHIBIDAS if p in texto]
    assert encontradas == [], f"{ruta} todavía menciona {encontradas}"


def test_lpconfig_ya_no_acepta_activar_alpha():
    from src.services.asignacion_aulas_service import LPConfig

    with pytest.raises(TypeError):
        LPConfig(activar_alpha=True)  # type: ignore[call-arg]


def test_la_solucion_y_las_entradas_ya_no_traen_campos_de_alfa():
    from src.services import asignacion_aulas_service as svc

    assert "alpha_resuelto" not in svc.LPSolution.__dataclass_fields__
    for campo in ("total_esp", "dictado_de_comision", "coef_actual"):
        assert campo not in svc.LPInputs.__dataclass_fields__
    assert not hasattr(svc, "aplicar_alpha_propuesto")


# --------------------------------------------------------------------------
# 5c: modelo y scripts. D-040: la columna lp_runs.activar_alpha queda como
# columna heredada (en las bases existentes es NOT NULL sin valor por defecto):
# siempre False, sin que nadie más la lea ni la escriba.
# --------------------------------------------------------------------------

def test_los_scripts_no_mencionan_la_redistribucion_de_pesos():
    texto = (RAIZ / "scripts/clonar_ciclo_para_demo.py").read_text(encoding="utf-8")
    assert [p for p in PROHIBIDAS if p in texto] == []


def test_el_modelo_sólo_conserva_la_columna_heredada():
    texto = (RAIZ / "src/database/models.py").read_text(encoding="utf-8")
    assert texto.count("activar_alpha") == 1          # sólo el campo heredado
    for p in ("Redistribuir pesos", "alpha_propuest", "alpha_resuelto", "alpha["):
        assert p not in texto
    linea = next(l for l in texto.splitlines() if "activar_alpha" in l)
    assert "heredada" in linea.lower()


def test_la_columna_heredada_vale_false_por_defecto():
    from src.database.models import LPRunDB

    assert LPRunDB.model_fields["activar_alpha"].default is False
