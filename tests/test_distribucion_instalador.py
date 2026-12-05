"""Tests estáticos de la distribución con instalador (Windows).

No ejecutan el instalador ni el lanzador (eso sólo se puede probar en
Windows): verifican las propiedades que no deben romperse:

- El ZIP portable vigente queda intacto (`start.bat`, `start.command` y
  `scripts/build_portable_zip.sh` no se modifican).
- El lanzador del instalador deja la base del usuario **fuera** de la
  carpeta de la app, para que actualizar no la pise.
"""

import hashlib
import re
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
LANZADOR = RAIZ / "installer" / "lanzador.bat"

# Hashes de los archivos de la distribución portable vigente (v0.13.1).
# Si hay que tocarlos a propósito, actualizar el hash en el mismo commit.
HASHES_PORTABLE = {
    "start.bat": "3e3feb8a0bbeff86f83010adafc59cc5de9f628dab09396f7cdebb07aab180cc",
    "start.command": "46fc922a281c6cc74555cfa3e8cecd69f7cd0b932f500a6c5185807054f161ea",
    "scripts/build_portable_zip.sh": "0569fd5290754e06161c72fd31d60d3b07f5bc0a3c9c375b64c37fd79c1b6fb8",
}


@pytest.mark.parametrize("ruta,esperado", sorted(HASHES_PORTABLE.items()))
def test_distribucion_portable_no_se_modifica(ruta, esperado):
    contenido = (RAIZ / ruta).read_bytes()
    assert hashlib.sha256(contenido).hexdigest() == esperado


@pytest.fixture(scope="module")
def lanzador_bytes():
    assert LANZADOR.is_file(), f"falta {LANZADOR.relative_to(RAIZ)}"
    return LANZADOR.read_bytes()


@pytest.fixture(scope="module")
def lanzador(lanzador_bytes):
    return lanzador_bytes.decode("ascii")


def test_lanzador_es_ascii_y_usa_crlf(lanzador_bytes):
    # cmd.exe lee con la code page del sistema: sin acentos. Y los
    # `goto` con etiquetas son frágiles con finales de línea LF.
    lanzador_bytes.decode("ascii")
    assert b"\r\n" in lanzador_bytes
    assert re.search(rb"(?<!\r)\n", lanzador_bytes) is None


def test_lanzador_guarda_la_base_fuera_de_la_carpeta_de_la_app(lanzador):
    assert re.search(
        r'set\s+"DATOS_DIR=%LOCALAPPDATA%\\GestorAulas\\data"', lanzador, re.I
    )
    assert re.search(r'set\s+"DB_FILE=%DATOS_DIR%\\database\.db"', lanzador, re.I)


def test_lanzador_exporta_database_url_con_barras_normales(lanzador):
    # SQLAlchemy necesita `sqlite:///C:/ruta/...` (barras `/`).
    assert re.search(r'set\s+"DB_URL_PATH=%DB_FILE:\\=/%"', lanzador, re.I)
    assert re.search(r'set\s+"DATABASE_URL=sqlite:///%DB_URL_PATH%"', lanzador, re.I)


def test_lanzador_copia_la_semilla_solo_si_la_base_no_existe(lanzador):
    patron = (
        r'if\s+not\s+exist\s+"%DB_FILE%"\s*\(\s*'
        r'copy\s+/y\s+"%~dp0data\\database\.db"\s+"%DB_FILE%"'
    )
    assert re.search(patron, lanzador, re.I)
    # Nunca copia sobre una base existente sin la guarda anterior.
    assert len(re.findall(r"copy\s", lanzador, re.I)) == 1


def test_lanzador_crea_la_carpeta_de_datos(lanzador):
    assert re.search(r'if\s+not\s+exist\s+"%DATOS_DIR%"\s+mkdir\s+"%DATOS_DIR%"', lanzador, re.I)


def test_lanzador_arranca_la_app_como_start_bat(lanzador):
    assert '"%UV_BIN%" sync --frozen' in lanzador
    assert "streamlit run app/main.py" in lanzador
    assert "--server.port=8501" in lanzador
    assert 'set "UV_BIN=%~dp0bin\\uv.exe"' in lanzador
    assert 'cd /d "%~dp0"' in lanzador
