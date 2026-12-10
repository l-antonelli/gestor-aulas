"""Tests estáticos de la distribución con instalador (Windows).

No ejecutan el instalador ni el lanzador (eso sólo se puede probar en
Windows): verifican las propiedades que no deben romperse:

- El ZIP portable vigente queda intacto (`start.bat` y `start.command` no se
  modifican; `scripts/build_portable_zip.sh` sólo suma la exclusión de
  `data/backups/`, D-050).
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
# D-054 levantó la protección de start.bat y start.command SÓLO para sumar la
# migración previa a abrir la app: el resto se sigue guardando por hash (ver
# los tests de D-054 más abajo, que restan los bloques agregados).
HASHES_PORTABLE = {}

# build_portable_zip.sh: D-050 levantó la restricción sólo para excluir
# data/backups/. El resto del script sigue protegido por este hash.
HASH_ZIP_ORIGINAL = "0569fd5290754e06161c72fd31d60d3b07f5bc0a3c9c375b64c37fd79c1b6fb8"
EXCLUSION_BACKUPS = "    --exclude='data/backups/' \\\n"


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


# ---------------------------------------------------------------------------
# Script de Inno Setup y script de build
# ---------------------------------------------------------------------------

ISS = RAIZ / "installer" / "gestor-aulas.iss"
BUILD = RAIZ / "scripts" / "build_installer.sh"


@pytest.fixture(scope="module")
def iss():
    assert ISS.is_file(), f"falta {ISS.relative_to(RAIZ)}"
    return ISS.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def build():
    assert BUILD.is_file(), f"falta {BUILD.relative_to(RAIZ)}"
    return BUILD.read_text(encoding="utf-8")


def _linea(iss, clave):
    m = re.search(rf"^{clave}=(.*)$", iss, re.M)
    assert m, f"el .iss no define {clave}="
    return m.group(1).strip()


def test_iss_instala_por_usuario_sin_pedir_admin(iss):
    assert _linea(iss, "PrivilegesRequired") == "lowest"
    assert _linea(iss, "DefaultDirName") == r"{localappdata}\Programs\GestorAulas"


def test_iss_carpeta_fija_para_poder_borrar_la_app_sin_riesgo(iss):
    # Con la carpeta fija, desinstalar puede borrar {app} completo.
    assert _linea(iss, "DisableDirPage") == "yes"


def test_iss_appid_fijo_para_que_reinstalar_actualice(iss):
    assert re.fullmatch(
        r"\{\{[0-9A-F]{8}(-[0-9A-F]{4}){3}-[0-9A-F]{12}\}", _linea(iss, "AppId")
    )


def test_iss_version_viene_de_afuera_no_esta_escrita_a_mano(iss):
    assert re.search(r"#ifndef\s+AppVersion\s*\n\s*#error", iss)
    assert _linea(iss, "AppVersion") == "{#AppVersion}"
    assert not re.search(r"^#define\s+AppVersion", iss, re.M)


def test_iss_solo_64_bits_porque_uv_exe_es_x86_64(iss):
    assert _linea(iss, "ArchitecturesAllowed") == "x64compatible"


def test_iss_idioma_espanol(iss):
    assert re.search(r'Name:\s*"spanish";\s*MessagesFile:\s*"compiler:Languages\\Spanish\.isl"', iss)


def test_iss_no_lleva_binarios_de_macos_ni_los_lanzadores_del_zip(iss):
    m = re.search(r"Excludes:\s*\"([^\"]+)\"", iss)
    assert m, "falta Excludes en [Files]"
    excluidos = m.group(1).split(",")
    # `\.git` es un archivo (no un directorio) cuando se arma desde un worktree
    # y build_portable_zip.sh sólo excluye `.git/`.
    for patron in (
        r"\bin\uv-macos-*",
        r"\start.command",
        r"\start.bat",
        r"\installer",  # la carpeta entera: con `\installer\*` quedaba vacía en {app}
        r"\.git",
    ):
        assert patron in excluidos, patron


def test_iss_instala_el_lanzador_en_la_raiz_de_la_app(iss):
    # El lanzador usa %~dp0 como raiz de la app: tiene que quedar en {app}.
    assert re.search(r'Source:\s*"\.\.\\installer\\lanzador\.bat";\s*DestDir:\s*"\{app\}"', iss)


def test_iss_accesos_directos_apuntan_al_lanzador(iss):
    iconos = re.findall(r"^Name:\s*\"\{[^\"]+\}[^\"]*\";.*Filename:\s*\"([^\"]+)\"", iss, re.M)
    assert iconos, "no hay [Icons]"
    assert set(iconos) == {r"{app}\lanzador.bat"}


def test_iss_desinstalar_conserva_la_base_salvo_que_el_usuario_diga_que_no(iss):
    # La base vive en {localappdata}\GestorAulas\data (igual que el lanzador).
    assert r"{localappdata}\GestorAulas" in iss
    assert "UninstallSilent" in iss, "una desinstalación silenciosa no debe borrar la base"
    assert "MB_DEFBUTTON2" in iss, "la opción por defecto debe ser conservar la base"
    # La base nunca se instala ni se borra desde [Files]/[UninstallDelete].
    secciones = re.split(r"^\[Code\]", iss, flags=re.M)[0]
    sin_comentarios = "\n".join(
        l for l in secciones.splitlines() if not l.lstrip().startswith(";")
    )
    assert r"GestorAulas\data" not in sin_comentarios


def test_iss_desinstalar_borra_el_entorno_virtual_que_crea_uv(iss):
    assert re.search(r'\[UninstallDelete\][^\[]*Name:\s*"\{app\}"', iss, re.S)


def test_build_usa_el_script_del_zip_sin_modificarlo(build):
    assert "scripts/build_portable_zip.sh" in build
    assert "pyproject.toml" in build


def test_build_pasa_la_version_al_compilador(build):
    assert "/DAppVersion=" in build


def test_build_compila_con_iscc_local_o_con_docker_y_wine(build):
    assert "iscc" in build
    assert "docker" in build


def test_build_docker_usa_locale_utf8_por_los_emojis_de_las_paginas(build):
    # Las páginas de Streamlit tienen emojis en el nombre de archivo; con el
    # locale C de la imagen, Wine falla con "Invalid name".
    assert "LC_ALL=C.UTF-8" in build


def test_build_sintaxis_bash_valida():
    import subprocess

    assert BUILD.is_file()
    r = subprocess.run(["bash", "-n", str(BUILD)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


# ---------------------------------------------------------------------------
# Workflow de release (GitHub Actions)
# ---------------------------------------------------------------------------

WORKFLOW = RAIZ / ".github" / "workflows" / "release-instalador.yml"


@pytest.fixture(scope="module")
def wf():
    assert WORKFLOW.is_file(), f"falta {WORKFLOW.relative_to(RAIZ)}"
    return WORKFLOW.read_text(encoding="utf-8")


def test_workflow_corre_al_publicar_una_release_y_a_mano(wf):
    assert re.search(r"^on:\s*\n\s+release:\s*\n\s+types:\s*\[published\]", wf, re.M)
    assert re.search(r"^\s+workflow_dispatch:", wf, re.M)


def test_workflow_permite_subir_assets_a_la_release_solo_en_el_job_que_publica(wf):
    # Permisos mínimos: el resto del workflow (build y prueba) sólo lee.
    assert re.search(r"^permissions:\s*\n\s+contents:\s*read", wf, re.M)
    assert len(re.findall(r"contents:\s*write", wf)) == 1
    publicar = wf[wf.index("  publicar:"):]
    assert re.search(r"permissions:\s*\n\s+contents:\s*write", publicar)


def test_workflow_arma_y_prueba_el_instalador_en_windows_antes_de_publicar(wf):
    # C4 (D-076): ya no se compila con Docker/Wine en Ubuntu. El .exe sale del
    # workflow de prueba (Windows limpio) y se publica sólo si esa prueba pasó.
    assert "uses: ./.github/workflows/prueba-instalacion-windows.yml" in wf
    assert re.search(r"publicar:\s*\n\s+needs:\s*\[?\s*prueba", wf)
    assert "docker" not in wf.lower() and "wine" not in wf.lower()
    assert "amake/innosetup" not in wf


def test_workflow_publica_el_mismo_exe_que_paso_la_prueba(wf):
    assert "actions/download-artifact@v4" in wf
    assert re.search(r"name:\s*instalador-windows", wf)


def test_workflow_no_interpola_datos_del_evento_dentro_de_run(wf):
    # El nombre del tag llega por `env:`; interpolarlo en un `run:` permite
    # inyección de comandos. Fuera de `env:` y `if:` no se usa ${{ github.event.
    for linea in wf.splitlines():
        if "${{ github.event." in linea and not linea.startswith("#"):
            assert re.match(r"\s*(TAG:|- name:|if:)", linea), linea


def test_workflow_verifica_que_el_tag_coincide_con_la_version_antes_de_armar(wf):
    assert "pyproject.toml" in wf
    assert re.search(r'\[\s*"v\$VERSION"\s*=\s*"\$TAG"\s*\]', wf)
    assert wf.index("pyproject.toml") < wf.index("uses: ./.github/workflows/prueba-instalacion-windows.yml")
    assert re.search(r"prueba:\s*\n\s+needs:\s*\[?\s*verificar", wf)


def test_workflow_sube_el_exe_a_la_release_solo_en_eventos_de_release(wf):
    assert "if: github.event_name == 'release'" in wf
    assert re.search(r"gh release upload\s+\"\$TAG\"\s+dist/Instalar-GestorAulas-v\*\.exe\s+--clobber", wf)
    # El job de verificación no puede quedar "skipped" y dejar sin correr la prueba.
    verificar = wf[wf.index("  verificar:"):wf.index("  prueba:")]
    assert not re.search(r"^\s{4}if:", verificar, re.M)


def test_workflow_acciones_fijadas_a_una_version_mayor(wf):
    usos = re.findall(r"uses:\s*(\S+)", wf)
    assert usos, "no usa ninguna acción"
    for uso in usos:
        assert uso.startswith("./.github/workflows/") or re.fullmatch(r"[\w./-]+@v\d+", uso), uso


def test_prueba_workflow_tambien_se_puede_llamar_desde_otro_workflow(wf_prueba):
    assert re.search(r"^\s+workflow_call:", wf_prueba, re.M)


# ---------------------------------------------------------------------------
# Documentación (README y LEEME.txt)
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def readme():
    return (RAIZ / "README.md").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def leeme():
    return (RAIZ / "LEEME.txt").read_text(encoding="utf-8")


def test_readme_explica_el_instalador_de_windows(readme):
    assert "Instalar-GestorAulas-vX.Y.Z.exe" in readme
    assert "SmartScreen" in readme, "hay que documentar el aviso por no estar firmado"
    assert "Más información" in readme and "Ejecutar de todas formas" in readme


def test_readme_dice_donde_queda_la_base_y_que_actualizar_no_la_pisa(readme):
    assert r"%LOCALAPPDATA%\GestorAulas\data" in readme
    assert "no pisa" in readme


def test_readme_sigue_explicando_el_zip_portable(readme):
    assert "gestor-aulas-vX.Y.Z-portable.zip" in readme
    assert "start.bat" in readme and "start.command" in readme


def test_readme_documenta_como_se_arma_el_instalador(readme):
    assert "scripts/build_installer.sh" in readme
    assert "installer/gestor-aulas.iss" in readme
    assert ".github/workflows/release-instalador.yml" in readme


@pytest.mark.parametrize(
    "ruta",
    [
        "scripts/build_installer.sh",
        "scripts/build_portable_zip.sh",
        "installer/gestor-aulas.iss",
        "installer/lanzador.bat",
        ".github/workflows/release-instalador.yml",
    ],
)
def test_readme_menciona_solo_archivos_que_existen(readme, ruta):
    assert (RAIZ / ruta).is_file()


def test_leeme_avisa_que_hay_instalador_y_mantiene_las_instrucciones_del_zip(leeme):
    assert "Instalar-GestorAulas" in leeme
    assert "start.bat" in leeme and "start.command" in leeme


def test_lanzador_nunca_apunta_la_app_a_la_base_inicial_de_la_carpeta_de_la_app(lanzador):
    # La base inicial se COPIA; la app trabaja sobre la copia. Si apuntara a
    # %~dp0data\database.db, las migraciones del primer arranque se harían
    # sobre la semilla y una reinstalación la pisaría.
    for linea in lanzador.splitlines():
        if linea.lower().startswith('set "database_url='):
            assert "%~dp0" not in linea
            assert "DB_URL_PATH" in linea
    assert "%~dp0data" not in lanzador.replace('copy /y "%~dp0data\\database.db"', "")


def test_readme_explica_que_la_base_se_migra_sobre_la_copia_del_usuario(readme):
    plano = " ".join(readme.split())  # el README parte las frases en líneas
    assert "migra" in plano.lower()
    assert "base inicial" in plano
    assert "no se modifica" in plano


# ---------------------------------------------------------------------------
# D-022: limpiar el código viejo al actualizar, e imagen de Docker por digest
# ---------------------------------------------------------------------------

DIGEST = re.compile(r"amake/innosetup@sha256:[0-9a-f]{64}")


def test_iss_borra_el_codigo_viejo_antes_de_instalar_pero_nunca_los_datos(iss):
    m = re.search(r"^\[InstallDelete\]\n((?:(?!\[).*\n)+)", iss, re.M)
    assert m, "falta la sección [InstallDelete]"
    lineas = [l for l in m.group(1).splitlines() if l.strip() and not l.lstrip().startswith(";")]
    nombres = set()
    for l in lineas:
        assert 'Type: filesandordirs' in l, l
        n = re.search(r'Name:\s*"([^"]+)"', l)
        assert n, l
        nombres.add(n.group(1))
    # Todas las carpetas de código que el bundle instala.
    assert {r"{app}\app", r"{app}\src", r"{app}\scripts", r"{app}\project"} <= nombres
    # Nunca: la base inicial, el entorno virtual ni la raíz de la app.
    for prohibido in (r"{app}", r"{app}\data", r"{app}\.venv", r"{app}\bin"):
        assert prohibido not in nombres, prohibido


def test_iss_install_delete_cubre_todas_las_carpetas_de_codigo_del_bundle(iss):
    # Si el bundle suma una carpeta de código nueva, hay que agregarla a
    # [InstallDelete]; si no, una actualización dejaría archivos viejos.
    carpetas_bundle = {
        p.name
        for p in RAIZ.iterdir()
        if p.is_dir() and p.name in {"app", "src", "scripts", "project"}
    }
    for c in carpetas_bundle:
        assert rf'Name: "{{app}}\{c}"' in iss, c


def test_build_fija_la_imagen_de_docker_por_digest(build):
    assert DIGEST.search(build), "INNOSETUP_IMAGE debe fijarse por digest sha256"
    assert "innosetup:innosetup7" not in build.replace("# ", "#").split("INNOSETUP_IMAGE=")[1].splitlines()[0]


# ---------------------------------------------------------------------------
# D-036: respaldo automático previo a migrar (lo implementa el worker migraciones)
# ---------------------------------------------------------------------------

RUTA_RESPALDOS = r"%LOCALAPPDATA%\GestorAulas\data\backups"


def _plano(texto):
    return " ".join(texto.split())


@pytest.mark.parametrize("doc", ["readme", "leeme"])
def test_docs_dicen_donde_quedan_los_respaldos_previos_a_migrar(doc, request):
    plano = _plano(request.getfixturevalue(doc))
    assert RUTA_RESPALDOS in plano
    assert "database_pre-v" in plano
    assert "últimas 3" in plano


@pytest.mark.parametrize("doc", ["readme", "leeme"])
def test_docs_explican_como_volver_a_un_respaldo(doc, request):
    plano = _plano(request.getfixturevalue(doc))
    assert "cerrar la aplicación" in plano.lower()
    assert "sobre database.db" in plano
    assert "si el respaldo falla" in plano.lower()


def test_desinstalar_y_borrar_los_datos_se_lleva_tambien_los_respaldos(iss):
    # Los respaldos viven dentro de {localappdata}\GestorAulas, la carpeta que
    # borra el desinstalador si el usuario lo elige: los docs deben decirlo.
    assert "DatosDir := ExpandConstant('{localappdata}\\GestorAulas')" in iss


@pytest.mark.parametrize("doc", ["readme", "leeme"])
def test_docs_avisan_que_borrar_la_base_al_desinstalar_borra_los_respaldos(doc, request):
    plano = _plano(request.getfixturevalue(doc)).lower()
    assert "al desinstalar" in plano
    assert "también se borran los respaldos" in plano


@pytest.mark.parametrize("doc", ["readme", "leeme"])
def test_docs_piden_renombrar_la_copia_y_abrir_la_version_que_corresponde(doc, request):
    plano = _plano(request.getfixturevalue(doc)).lower()
    assert "renombrándola" in plano
    assert "versión que corresponde" in plano


# ---------------------------------------------------------------------------
# D-047: el cartel del desinstalador avisa que también se borran las copias
# ---------------------------------------------------------------------------


def test_cartel_del_desinstalador_avisa_que_se_borran_tambien_las_copias_de_seguridad(iss):
    m = re.search(r"MsgBox\((.*?)mbConfirmation", iss, re.S)
    assert m, "falta el cartel de confirmación del desinstalador"
    cartel = m.group(1)
    assert "la base de datos y sus copias de seguridad" in cartel
    assert "Querés borrar" in cartel


# ---------------------------------------------------------------------------
# D-048: Python propio de uv, sin carpeta `installer\` y sin carpeta de la app vacía
# ---------------------------------------------------------------------------


def test_iss_no_deja_la_carpeta_installer_vacia_dentro_de_la_app(iss):
    m = re.search(r'Source:\s*"\{#StageDir\}\\\*";.*?Excludes:\s*"([^"]+)"', iss)
    assert m, "falta el [Files] del staging"
    excluidos = m.group(1).split(",")
    assert r"\installer" in excluidos
    assert r"\installer\*" not in excluidos, "deja la carpeta vacía (createallsubdirs)"


def test_lanzador_usa_siempre_el_python_que_trae_la_app(lanzador):
    # D-048: la app no depende del Python que el usuario tenga instalado. Desde
    # D-074 ese Python viaja DENTRO de la app ({app}\\python) y uv lo usa por ruta.
    lineas = [l.strip().lower() for l in lanzador.splitlines()]
    py = 'set "uv_python=%python_exe%"'
    assert 'set "python_exe=%~dp0python\\python.exe"' in lineas
    assert py in lineas
    assert lineas.index(py) < next(i for i, l in enumerate(lineas) if l.startswith('"%uv_bin%" sync'))


def test_lanzador_no_pisa_la_preferencia_con_el_python_del_sistema(lanzador):
    assert "only-system" not in lanzador.lower()
    assert "--system" not in lanzador.lower()


def test_iss_limpia_la_carpeta_de_la_app_al_terminar_de_desinstalar(iss):
    # unins000.exe sigue en uso mientras corre el desinstalador (error 32), así
    # que la carpeta {app} se borra desde un proceso aparte, ya sin el uninstaller.
    m = re.search(r"CurUninstallStepChanged.*?\nend;", iss, re.S)
    assert m, "falta CurUninstallStepChanged"
    codigo = m.group(0)
    assert "usPostUninstall" in codigo
    assert "ewNoWait" in codigo, "la limpieza tiene que correr después de que termine el desinstalador"
    assert re.search(r"rmdir\s+\"", codigo, re.I)
    assert not re.search(r"rmdir\s+/s", codigo, re.I), "sólo una carpeta vacía: nunca recursivo"
    assert "{app}" in codigo


def test_la_limpieza_de_la_app_corre_tambien_en_la_desinstalacion_silenciosa(iss):
    codigo = re.search(r"CurUninstallStepChanged.*?\nend;", iss, re.S).group(0)
    desde = codigo.index("not UninstallSilent")
    limpieza = codigo.index("ewNoWait")
    assert limpieza > desde
    profundidad = 0
    for palabra in re.findall(r"\b(begin|end)\b", codigo[desde:limpieza], re.I):
        profundidad += 1 if palabra.lower() == "begin" else -1
    assert profundidad == 0, "la limpieza no puede quedar dentro del bloque de la pregunta"


# ---------------------------------------------------------------------------
# D-050: los respaldos de la base del desarrollador no viajan ni en el ZIP ni en el instalador
# ---------------------------------------------------------------------------

ZIP_SCRIPT = RAIZ / "scripts" / "build_portable_zip.sh"


def test_build_portable_zip_solo_cambio_la_exclusion_de_backups():
    texto = ZIP_SCRIPT.read_text(encoding="utf-8")
    assert texto.count(EXCLUSION_BACKUPS) == 1, "falta --exclude='data/backups/'"
    sin_la_linea = texto.replace(EXCLUSION_BACKUPS, "")
    assert hashlib.sha256(sin_la_linea.encode("utf-8")).hexdigest() == HASH_ZIP_ORIGINAL


def test_build_portable_zip_no_copia_data_backups_al_staging(tmp_path):
    import shutil
    import subprocess

    if shutil.which("rsync") is None:
        pytest.skip("rsync no está instalado")
    excludes = re.findall(r"--exclude='([^']+)'", ZIP_SCRIPT.read_text(encoding="utf-8"))
    origen = tmp_path / "repo"
    (origen / "data" / "backups").mkdir(parents=True)
    (origen / "data" / "database.db").write_text("base")
    (origen / "data" / "backups" / "database_pre-v0.13.1_2026-12-06_100000.db").write_text("copia")
    destino = tmp_path / "stage"
    cmd = ["rsync", "-a", *[f"--exclude={e}" for e in excludes], f"{origen}/", f"{destino}/"]
    subprocess.run(cmd, check=True)
    assert (destino / "data" / "database.db").is_file(), "la base inicial sí viaja"
    assert not (destino / "data" / "backups").exists()


def test_iss_tampoco_instala_data_backups(iss):
    m = re.search(r'Source:\s*"\{#StageDir\}\\\*";.*?Excludes:\s*"([^"]+)"', iss)
    assert m, "falta el [Files] del staging"
    assert r"\data\backups" in m.group(1).split(",")


# ---------------------------------------------------------------------------
# D-054: migraciones y respaldo ANTES de abrir Streamlit; problema conocido documentado
# ---------------------------------------------------------------------------

INIT_DB = 'run --frozen python -c "from src.database.connection import init_db; init_db()"'


def _lineas_lanzador(lanzador):
    return [l.strip() for l in lanzador.splitlines()]


def test_lanzador_migra_la_base_antes_de_abrir_streamlit(lanzador):
    lineas = _lineas_lanzador(lanzador)
    idx_init = next((i for i, l in enumerate(lineas) if INIT_DB in l and l.startswith('"%UV_BIN%"')), None)
    assert idx_init is not None, "falta el init_db() del lanzador"
    idx_sync = next(i for i, l in enumerate(lineas) if l.startswith('"%UV_BIN%" sync'))
    idx_url = next(i for i, l in enumerate(lineas) if l.lower().startswith('set "database_url='))
    idx_app = next(i for i, l in enumerate(lineas) if l.startswith('"%UV_BIN%" run streamlit'))
    assert idx_url < idx_init, "DATABASE_URL tiene que estar fijado antes de migrar"
    assert idx_sync < idx_init < idx_app, "migrar después de sync y antes de abrir la app"


def test_lanzador_no_abre_la_app_si_la_migracion_falla(lanzador):
    lineas = _lineas_lanzador(lanzador)
    idx_init = next(i for i, l in enumerate(lineas) if INIT_DB in l)
    assert lineas[idx_init + 1].lower() == "if errorlevel 1 goto error_migracion"
    inicio = lineas.index(":error_migracion")
    bloque = []
    for l in lineas[inicio + 1:]:
        if l.startswith(":"):
            break
        bloque.append(l)
    assert "pause" in bloque, "el error debe quedar a la vista en la consola"
    assert "exit /b 1" in bloque
    assert not any("streamlit" in l for l in bloque)


def test_readme_documenta_la_carpeta_vacia_al_desinstalar_como_problema_conocido(readme):
    plano = _plano(readme).lower()
    assert "problema conocido" in plano
    assert "carpeta vacía" in plano
    assert "programs\\gestoraulas" in plano


# D-054 (segunda parte): start.bat y start.command también migran antes de abrir la app.
HASH_START_BAT_ORIGINAL = "3e3feb8a0bbeff86f83010adafc59cc5de9f628dab09396f7cdebb07aab180cc"
HASH_START_COMMAND_ORIGINAL = "46fc922a281c6cc74555cfa3e8cecd69f7cd0b932f500a6c5185807054f161ea"

BAT_MIGRA = (
    "REM Migraciones y copia de seguridad ANTES de abrir la app (D-054): si init_db()\n"
    "REM corriera recien con la primera sesion del navegador, la base quedaria sin\n"
    "REM migrar hasta que alguien la abra. Si falla, no se abre la app.\n"
    "echo Actualizando la base de datos (si hace falta, se guarda una copia antes)...\n"
    '"%UV_BIN%" run --frozen python -c "from src.database.connection import init_db; init_db()"\n'
    "if errorlevel 1 goto error_migracion\n"
    "\n"
)
BAT_ERROR = (
    ":error_migracion\n"
    "echo.\n"
    "echo No pude actualizar la base de datos. La aplicacion NO se abrio.\n"
    "echo Si el problema es la copia de seguridad, la base quedo sin cambios.\n"
    "echo Copiar el mensaje de error de arriba y contactar al soporte.\n"
    "pause\n"
    "exit /b 1\n"
    "\n"
)
COMMAND_MIGRA = (
    "# Migraciones y copia de seguridad ANTES de abrir la app (D-054): si init_db()\n"
    "# corriera recién con la primera sesión del navegador, la base quedaría sin\n"
    "# migrar hasta que alguien la abra. Si falla, no se abre la app.\n"
    'echo "Actualizando la base de datos (si hace falta, se guarda una copia antes)..."\n'
    'if ! "$UV_BIN" run --frozen python -c "from src.database.connection import init_db; init_db()"; then\n'
    '    echo ""\n'
    '    echo "No pude actualizar la base de datos. La aplicación NO se abrió."\n'
    '    echo "Si el problema es la copia de seguridad, la base quedó sin cambios."\n'
    '    echo "Copiá el mensaje de error de arriba y contactá al soporte."\n'
    '    read -n 1 -s -r -p "Presioná cualquier tecla para cerrar..."\n'
    "    exit 1\n"
    "fi\n"
    "\n"
)


def _sha(texto):
    return hashlib.sha256(texto.encode("utf-8")).hexdigest()


def test_start_bat_solo_suma_la_migracion_previa_a_abrir_la_app():
    texto = (RAIZ / "start.bat").read_bytes().decode("utf-8")
    assert texto.count(BAT_MIGRA) == 1 and texto.count(BAT_ERROR) == 1
    assert _sha(texto.replace(BAT_MIGRA, "").replace(BAT_ERROR, "")) == HASH_START_BAT_ORIGINAL


def test_start_command_solo_suma_la_migracion_previa_a_abrir_la_app():
    texto = (RAIZ / "start.command").read_bytes().decode("utf-8")
    assert texto.count(COMMAND_MIGRA) == 1
    assert _sha(texto.replace(COMMAND_MIGRA, "")) == HASH_START_COMMAND_ORIGINAL


def test_start_bat_migra_despues_de_sync_y_antes_de_abrir_la_app():
    texto = (RAIZ / "start.bat").read_bytes().decode("utf-8")
    assert texto.index('"%UV_BIN%" sync') < texto.index("init_db()") < texto.index('"%UV_BIN%" run streamlit')
    assert texto.count("error_migracion") == 2  # el goto y la etiqueta
    assert "\n:error_migracion\n" in texto


def test_start_command_migra_despues_de_sync_y_antes_de_abrir_la_app():
    texto = (RAIZ / "start.command").read_bytes().decode("utf-8")
    assert texto.index('"$UV_BIN" sync') < texto.index("init_db()") < texto.index('"$UV_BIN" run streamlit')


def test_start_bat_sigue_siendo_ascii():
    (RAIZ / "start.bat").read_bytes().decode("ascii")


# ---------------------------------------------------------------------------
# D-074 (tanda A): el lanzador no usa NINGUNA junction de uv
# ---------------------------------------------------------------------------
#
# Errores vistos en la PC: "Failed to query Python interpreter ... untrusted
# mount point (os error 448)" y, al recrear el entorno, "Failed to create Python
# minor version link directory ... os error 448". Windows no deja que uv cree ni
# use la junction de versión menor (cpython-3.12-windows-...) y uv 0.12 no tiene
# forma de omitirla al instalar Python. Por eso el Python viaja con la app
# ({app}\\python, python-build-standalone) y uv lo usa por ruta, sin descargar
# ni instalar nada (`uv python install` es lo que crea la junction).


def _indice(lineas, empieza):
    return next(i for i, l in enumerate(lineas) if l.lower().startswith(empieza.lower()))


def _bloque(lineas, etiqueta):
    inicio = lineas.index(etiqueta)
    bloque = []
    for l in lineas[inicio + 1:]:
        if l.startswith(":"):
            break
        bloque.append(l)
    return bloque


def test_lanzador_usa_el_python_de_la_app_por_ruta(lanzador):
    lineas = _lineas_lanzador(lanzador)
    sync = _indice(lineas, '"%UV_BIN%" sync')
    for esperado in (
        'set "PYTHON_EXE=%~dp0python\\python.exe"',
        'set "UV_PYTHON=%PYTHON_EXE%"',
        'set "UV_NO_MANAGED_PYTHON=1"',
    ):
        assert esperado in lineas, esperado
        assert lineas.index(esperado) < sync


def test_lanzador_nunca_descarga_ni_instala_pythons(lanzador):
    # `uv python install` (y la descarga automática) es lo que crea la junction.
    lineas = _lineas_lanzador(lanzador)
    sync = _indice(lineas, '"%UV_BIN%" sync')
    assert 'set "UV_PYTHON_DOWNLOADS=never"' in lineas
    assert lineas.index('set "UV_PYTHON_DOWNLOADS=never"') < sync
    codigo = [l for l in lineas if not l.upper().startswith(("REM", "ECHO"))]
    assert not any(re.search(r"\bpython\s+install\b", l, re.I) for l in codigo)
    assert not any("UV_PYTHON_INSTALL_DIR" in l or "UV_PYTHON_PREFERENCE" in l for l in codigo)


def test_lanzador_no_usa_la_carpeta_de_pythons_compartida_de_uv(lanzador):
    codigo = [l for l in _lineas_lanzador(lanzador) if not l.upper().startswith(("REM", "ECHO"))]
    assert not any("%APPDATA%" in l.upper() for l in codigo)


def test_lanzador_avisa_si_falta_el_python_de_la_app_en_vez_de_buscar_otro(lanzador):
    lineas = _lineas_lanzador(lanzador)
    assert 'if not exist "%PYTHON_EXE%" (' in lineas
    i = lineas.index('if not exist "%PYTHON_EXE%" (')
    bloque = "\n".join(lineas[i:i + 10])
    assert "pause" in bloque and "exit /b 1" in bloque
    assert "instalador" in bloque.lower()


def test_lanzador_si_falla_el_entorno_lo_recrea_una_vez(lanzador):
    lineas = _lineas_lanzador(lanzador)
    idx_sync = _indice(lineas, '"%UV_BIN%" sync')
    assert lineas[idx_sync + 1].lower() == "if errorlevel 1 goto recuperar_entorno"
    bloque = _bloque(lineas, ":recuperar_entorno")
    texto = "\n".join(bloque).lower()
    # Borra SOLO el .venv de la app y vuelve a sincronizar.
    assert 'rmdir /s /q "%~dp0.venv"' in texto
    assert len(re.findall(r"rmdir\s+/s", lanzador, re.I)) == 1, "el único borrado recursivo es el .venv"
    assert '"%uv_bin%" sync --frozen' in texto
    # Un solo reintento: si vuelve a fallar, va al error; si anda, sigue el arranque.
    assert "if errorlevel 1 goto error_entorno" in texto
    assert "goto entorno_listo" in texto
    assert ":entorno_listo" in lineas
    assert lineas.index(":entorno_listo") < _indice(lineas, '"%UV_BIN%" run streamlit')


def test_la_recuperacion_nunca_toca_los_datos_del_usuario(lanzador):
    lineas = _lineas_lanzador(lanzador)
    bloque = "\n".join(_bloque(lineas, ":recuperar_entorno")).lower()
    for prohibido in ("datos_dir", "db_file", "database", "del ", "move "):
        assert prohibido not in bloque


def test_el_error_del_entorno_no_promete_una_solucion_que_no_garantiza(lanzador):
    lineas = _lineas_lanzador(lanzador)
    bloque = "\n".join(_bloque(lineas, ":error_entorno"))
    plano = bloque.lower()
    assert "448" in bloque and "untrusted mount point" in bloque
    # Ofrece algo para probar, pero dice que puede no alcanzar y pide el mensaje.
    assert "puede que no" in plano or "si sigue" in plano
    assert "copiar el mensaje" in plano
    assert "tus datos no se tocaron" in plano
    for promesa in ("se vuelven a crear solas", "se arregla", "se soluciona", "listo"):
        assert promesa not in plano
    assert "pause" in bloque.splitlines()
    assert "exit /b 1" in bloque.splitlines()
    assert "streamlit" not in plano


def test_readme_documenta_el_python_que_trae_la_app_y_la_recuperacion(readme):
    plano = _plano(readme).lower()
    assert "%localappdata%\\programs\\gestoraulas\\python" in plano
    assert "448" in plano
    assert "junction" in plano
    assert "vuelve a crear" in plano or "recrea" in plano


# --- el Python se arma e instala junto con la app (build + .iss) -------------

PBS_URL = re.compile(
    r'PBS_URL="(https://github\.com/astral-sh/python-build-standalone/releases/download/'
    r'(\d{8})/cpython-(\d+\.\d+\.\d+)(?:%2B|\+)\2-x86_64-pc-windows-msvc-install_only_stripped\.tar\.gz)"'
)


def test_build_baja_python_standalone_de_windows_x64_fijado_por_version_y_sha256(build):
    m = PBS_URL.search(build)
    assert m, "falta PBS_URL fijada a una release de python-build-standalone (Windows x64)"
    assert re.search(r'PBS_SHA256="[0-9a-f]{64}"', build)
    assert re.search(r"sha256sum|shasum -a 256", build)
    assert "UV_PYTHON_INSTALL_MIRROR" not in build


def test_build_el_python_pedido_cumple_el_requires_python_del_proyecto(build):
    pyproject = (RAIZ / "pyproject.toml").read_text(encoding="utf-8")
    assert re.search(r'requires-python\s*=\s*">=3\.11,<3\.13"', pyproject), \
        "si cambia requires-python, revisar el Python que trae el instalador"
    mayor, menor, _ = map(int, PBS_URL.search(build).group(3).split("."))
    assert (mayor, menor) in {(3, 11), (3, 12)}


def test_build_pone_el_python_en_el_staging_despues_de_armar_el_zip(build):
    # build_portable_zip.sh no se toca y el ZIP portable no lleva este Python.
    assert build.index('scripts/build_portable_zip.sh "$VERSION"') < build.index("dist/gestor-aulas/python")
    assert 'python/python.exe' in build
    assert build.index("python/python.exe") < build.index("Compilando $ISS")


def test_build_falla_si_el_python_descargado_no_coincide_con_el_hash(build):
    assert 'ACTUAL" != "$PBS_SHA256"' in build
    bloque = build[build.index('ACTUAL" != "$PBS_SHA256"'):]
    cuerpo = bloque.split("\nfi", 1)[0]
    assert "no coincide" in cuerpo
    assert "exit 1" in cuerpo


def test_iss_borra_el_python_viejo_de_la_app_antes_de_instalar(iss):
    assert re.search(r'^Type: filesandordirs; Name: "\{app\}\\python"', iss, re.M)


def test_iss_instala_el_python_de_la_app_con_el_resto_del_staging(iss):
    # `python\` viaja dentro de dist\gestor-aulas\*: no debe excluirse.
    m = re.search(r'Excludes:\s*"([^"]*)"', iss)
    assert m
    assert r"\python" not in m.group(1).split(",")


# ---------------------------------------------------------------------------
# D-074 (tanda B): al instalar, si ya hay una base, el asistente pregunta
# ---------------------------------------------------------------------------


def _codigo_iss(iss):
    return re.split(r"^\[Code\]", iss, flags=re.M)[1]


def _procedimiento(iss, nombre):
    m = re.search(rf"^(?:procedure|function)\s+{nombre}\b.*?^end;", _codigo_iss(iss), re.S | re.M | re.I)
    assert m, f"falta {nombre} en el [Code] del .iss"
    return m.group(0)


def test_iss_define_la_ruta_de_la_base_igual_que_el_lanzador(iss, lanzador):
    assert r"{localappdata}\GestorAulas\data\database.db" in _codigo_iss(iss)
    assert r"%LOCALAPPDATA%\GestorAulas\data" in lanzador


def test_iss_pregunta_conservar_o_empezar_de_nuevo_con_conservar_por_defecto(iss):
    codigo = _procedimiento(iss, "InitializeWizard")
    assert "CreateInputOptionPage" in codigo
    # Radios (exclusivo, sin lista): una sola opción elegida.
    assert re.search(r"CreateInputOptionPage\([^;]*True,\s*False\)", codigo)
    assert "Conservar mis datos" in codigo
    assert "Empezar con la base nueva" in codigo
    assert codigo.index("Conservar mis datos") < codigo.index("Empezar con la base nueva")
    assert re.search(r"Values\[0\]\s*:=\s*True", codigo), "el valor por defecto es conservar"


def test_iss_solo_pregunta_si_hay_base_previa_y_no_es_silencioso(iss):
    codigo = _procedimiento(iss, "InitializeWizard")
    condicion = codigo[: codigo.index("CreateInputOptionPage")]
    assert "FileExists" in condicion
    assert "WizardSilent" in condicion
    assert re.search(r"FileExists\(.*\)\s+and\s+not\s+WizardSilent", condicion, re.I)


def test_iss_la_pagina_avisa_que_la_base_actual_se_guarda_como_copia(iss):
    codigo = _procedimiento(iss, "InitializeWizard")
    assert "copia" in codigo.lower()
    assert r"data\backups" in codigo


def test_iss_base_nueva_guarda_la_copia_antes_de_borrar_la_base(iss):
    codigo = _procedimiento(iss, "CurStepChanged")
    assert "ssInstall" in codigo
    assert codigo.index("FileCopy") < codigo.index("DeleteFile"), "primero la copia, después el borrado"
    # Si la copia falla no se borra nada.
    assert re.search(r"if\s+FileCopy\(", codigo, re.I) or re.search(r"CopiaOk\s*:=\s*FileCopy\(", codigo, re.I)
    assert "ForceDirectories" in codigo and r"data\backups" in codigo


def test_iss_base_nueva_solo_si_el_usuario_la_eligio(iss):
    elegida = _procedimiento(iss, "BaseNuevaElegida")
    assert "PaginaDatos" in elegida
    assert re.search(r"Values\[1\]", elegida), "sólo la opción 'Empezar con la base nueva' borra"
    assert "<> nil" in elegida or "Assigned(" in elegida, "sin base previa la página no existe"
    assert "BaseNuevaElegida()" in _procedimiento(iss, "CurStepChanged")


def test_iss_la_copia_no_se_llama_como_los_respaldos_que_rota_la_app(iss):
    # respaldo.py rota sólo `database_pre-v*.db`: la copia del instalador no
    # puede coincidir con ese patrón o se borraría sola.
    codigo = _procedimiento(iss, "CurStepChanged")
    assert "database_antes-de-reinstalar_" in codigo
    assert "database_pre-v" not in codigo


def test_iss_base_nueva_borra_tambien_los_archivos_auxiliares_de_sqlite(iss):
    # Un -journal viejo junto a una base nueva podría "recuperarla" mal.
    codigo = _procedimiento(iss, "CurStepChanged")
    for sufijo in ("-journal", "-wal", "-shm"):
        assert sufijo in codigo


def test_iss_base_nueva_nunca_borra_la_carpeta_de_datos_ni_los_respaldos(iss):
    codigo = _procedimiento(iss, "CurStepChanged")
    assert "DelTree" not in codigo
    assert "DelayDeleteFile" not in codigo
    assert len(re.findall(r"DeleteFile\(", codigo)) == 4  # base + 3 auxiliares


def test_iss_avisa_si_no_pudo_guardar_la_copia_y_conserva_la_base(iss):
    codigo = _procedimiento(iss, "CurStepChanged")
    assert "MsgBox" in codigo
    assert "se conservan tus datos" in codigo.lower() or "se conserva" in codigo.lower()


def test_readme_documenta_la_pregunta_de_datos_del_instalador(readme):
    plano = _plano(readme).lower()
    assert "conservar mis datos" in plano
    assert "empezar con la base nueva" in plano
    assert "data\\backups" in plano
    assert "silenciosa" in plano


# ---------------------------------------------------------------------------
# D-075 (C1): ningún camino del instalador ni del lanzador borra o pisa la base
# del usuario sin una copia previa o sin que el usuario lo haya pedido
# ---------------------------------------------------------------------------
#
# Inventario (todo lo que puede borrar, mover o sobrescribir la base):
#   lanzador.bat   - `copy` de la semilla: sólo si la base NO existe.
#                  - `rmdir /s /q`: sólo el .venv.
#   .iss [Files]   - nunca instala dentro de {localappdata}\GestorAulas.
#   .iss [InstallDelete] / [UninstallDelete] - sólo carpetas de la app.
#   .iss [Code]    - DeleteFile de la base: sólo tras FileCopy ok y sólo si el
#                    usuario eligió "Empezar con la base nueva" (o /BASENUEVA=1).
#                  - DelTree de los datos: sólo con "Sí" explícito (por defecto
#                    "No") y nunca en una desinstalación silenciosa.
#   app (Python)   - init_db copia antes de migrar y no migra si la copia falla
#                    (tests/test_respaldo_migracion.py).


def _comandos_del_lanzador(lanzador):
    """Líneas de código (sin REM ni echo), en minúsculas."""
    return [
        l.lower()
        for l in _lineas_lanzador(lanzador)
        if l and not l.upper().startswith(("REM", "ECHO", "::"))
    ]


def test_lanzador_no_borra_mueve_ni_renombra_la_base(lanzador):
    for l in _comandos_del_lanzador(lanzador):
        if re.match(r"(del|erase|move|ren|rename|rd|rmdir|xcopy|robocopy)\b", l.strip()) or \
                re.search(r"\b(del|erase|move|ren|rename)\s", l):
            assert "datos_dir" not in l and "db_file" not in l and "database" not in l, l
            assert "localappdata" not in l, l


def test_lanzador_los_unicos_borrados_son_del_venv_de_la_app(lanzador):
    borrados = [
        l for l in _comandos_del_lanzador(lanzador)
        if re.search(r"(^|\s)(del|erase|rd|rmdir)\s", l) and not l.startswith("powershell")
    ]
    assert borrados, "se esperaba el borrado del .venv"
    for l in borrados:
        assert '"%~dp0.venv"' in l, f"borra algo que no es el .venv de la app: {l}"


def test_lanzador_el_unico_copy_es_la_semilla_y_solo_si_no_hay_base(lanzador):
    lineas = _comandos_del_lanzador(lanzador)
    copias = [i for i, l in enumerate(lineas) if re.match(r"\s*(copy|xcopy|robocopy)\b", l)]
    assert len(copias) == 1
    assert lineas[copias[0] - 1].strip() == 'if not exist "%db_file%" ('


def test_iss_files_nunca_instala_dentro_de_los_datos_del_usuario(iss):
    seccion = re.search(r"^\[Files\](.*?)^\[", iss, re.S | re.M).group(1)
    for l in seccion.splitlines():
        if l.strip() and not l.lstrip().startswith(";"):
            destino = re.search(r'DestDir:\s*"([^"]*)"', l).group(1)
            assert destino.startswith("{app}"), l
            assert "localappdata" not in destino.lower(), l


def test_iss_install_y_uninstall_delete_solo_tocan_carpetas_de_la_app(iss):
    for seccion in ("InstallDelete", "UninstallDelete"):
        cuerpo = re.search(rf"^\[{seccion}\](.*?)^\[", iss, re.S | re.M).group(1)
        for l in cuerpo.splitlines():
            if l.strip() and not l.lstrip().startswith(";"):
                nombre = re.search(r'Name:\s*"([^"]*)"', l).group(1)
                assert nombre.startswith("{app}"), l
                assert "localappdata" not in nombre.lower(), l
                assert "data" not in nombre.lower().replace("{app}", ""), l


def test_iss_todo_deletefile_viene_despues_de_la_copia_y_solo_si_la_copia_salio_bien(iss):
    codigo = _codigo_iss(iss)
    # Fuera de CurStepChanged no hay DeleteFile.
    sin_paso = codigo.replace(_procedimiento(iss, "CurStepChanged"), "")
    assert "DeleteFile" not in sin_paso
    paso = _procedimiento(iss, "CurStepChanged")
    primero = paso.index("DeleteFile")
    dentro_del_if = paso.index("if CopiaOk then")
    assert paso.index("CopiaOk := FileCopy(") < dentro_del_if < primero
    # Y el `else` de la copia fallida sólo avisa.
    cola = paso[paso.index("else", dentro_del_if):]
    assert "DeleteFile" not in cola and "DelTree" not in cola


def test_iss_deltree_solo_con_si_explicito_y_nunca_en_silencioso(iss):
    codigo = _codigo_iss(iss)
    assert codigo.count("DelTree(") == 1, "el único borrado recursivo es el de los datos al desinstalar"
    desinstalar = _procedimiento(iss, "CurUninstallStepChanged")
    i = desinstalar.index("DelTree(")
    antes = desinstalar[:i]
    assert "not UninstallSilent" in antes
    assert "= IDYES" in antes
    assert "MB_YESNO or MB_DEFBUTTON2" in antes  # por defecto, "No"


# --- /BASENUEVA=1: la base nueva también se puede pedir explícito (D-076) ----


def test_iss_basenueva_es_un_parametro_explicito_con_valor_por_defecto_cero(iss):
    codigo = _procedimiento(iss, "BaseNuevaElegida")
    assert "{param:BASENUEVA|0}" in codigo
    assert re.search(r"=\s*'1'", codigo), "sólo actúa con /BASENUEVA=1"


def test_iss_basenueva_se_combina_con_la_pregunta_sin_cambiar_el_defecto(iss):
    codigo = _procedimiento(iss, "BaseNuevaElegida")
    assert "PaginaDatos" in codigo and "Values[1]" in codigo
    assert "<> nil" in codigo or "Assigned(" in codigo
    paso = _procedimiento(iss, "CurStepChanged")
    assert "BaseNuevaElegida()" in paso
    # La pregunta sigue sin mostrarse en silencioso y sigue por defecto en "Conservar".
    assert "not WizardSilent" in _procedimiento(iss, "InitializeWizard")
    assert re.search(r"Values\[0\]\s*:=\s*True", _procedimiento(iss, "InitializeWizard"))


def test_iss_basenueva_sin_base_previa_no_hace_nada(iss):
    paso = _procedimiento(iss, "CurStepChanged")
    assert "FileExists(Base)" in paso or "FileExists(RutaBase())" in paso


def test_readme_documenta_basenueva(readme):
    plano = _plano(readme)
    assert "/BASENUEVA=1" in plano


# ---------------------------------------------------------------------------
# D-075 (C3): prueba automática de instalación en Windows limpio (GitHub Actions)
# ---------------------------------------------------------------------------

WORKFLOW_PRUEBA = RAIZ / ".github" / "workflows" / "prueba-instalacion-windows.yml"
SCRIPT_PRUEBA = RAIZ / "scripts" / "prueba_instalacion_windows.ps1"


@pytest.fixture(scope="module")
def wf_prueba():
    assert WORKFLOW_PRUEBA.is_file(), f"falta {WORKFLOW_PRUEBA.relative_to(RAIZ)}"
    return WORKFLOW_PRUEBA.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def ps1():
    assert SCRIPT_PRUEBA.is_file(), f"falta {SCRIPT_PRUEBA.relative_to(RAIZ)}"
    return SCRIPT_PRUEBA.read_text(encoding="utf-8-sig")


def test_prueba_workflow_corre_a_mano_y_en_prs_que_tocan_el_instalador(wf_prueba):
    assert re.search(r"^\s+workflow_dispatch:", wf_prueba, re.M)
    m = re.search(r"pull_request:\s*\n\s+paths:\s*\n((?:\s+-\s+\S+\n)+)", wf_prueba)
    assert m, "el PR sólo dispara la prueba si toca el instalador (y permite probarla antes de estar en main)"
    rutas = m.group(1)
    for ruta in ("installer/**", "scripts/build_installer.sh", "scripts/prueba_instalacion_windows.ps1",
                 ".github/workflows/prueba-instalacion-windows.yml"):
        assert ruta in rutas, ruta


def test_prueba_workflow_corre_en_windows_limpio_y_con_permisos_minimos(wf_prueba):
    assert "runs-on: windows-latest" in wf_prueba
    assert re.search(r"permissions:\s*\n\s+contents:\s*read", wf_prueba)
    assert "contents: write" not in wf_prueba
    assert "gh release" not in wf_prueba, "la prueba nunca publica nada"
    assert "secrets." not in wf_prueba


def test_prueba_workflow_arma_el_exe_en_windows_con_inno_por_choco_y_msys2(wf_prueba):
    assert re.search(r"choco install innosetup", wf_prueba)
    assert "msys2/setup-msys2@v2" in wf_prueba
    install = re.search(r"install:\s*>-?\s*\n((?:\s+\S.*\n)+)", wf_prueba)
    assert install and all(p in install.group(1) for p in ("rsync", "zip", "unzip", "curl"))
    assert "path-type: inherit" in wf_prueba, "para que bash vea iscc"
    # `iscc /DAppVersion=...` no puede pasar por la conversión de rutas de MSYS2.
    assert re.search(r"MSYS2_ARG_CONV_EXCL:\s*['\"]?\*", wf_prueba)
    assert "scripts/build_installer.sh" in wf_prueba
    assert "build_portable_zip.sh" not in wf_prueba.replace("scripts/build_portable_zip.sh", "")  # sólo por ruta del repo


def test_prueba_workflow_corre_el_script_con_el_exe_recien_armado(wf_prueba):
    assert "scripts/prueba_instalacion_windows.ps1" in wf_prueba
    assert "-Instalador" in wf_prueba and "dist/Instalar-GestorAulas-v" in wf_prueba


def test_prueba_workflow_guarda_los_logs_aunque_falle(wf_prueba):
    assert re.search(r"if:\s*always\(\)", wf_prueba)
    assert "actions/upload-artifact@v4" in wf_prueba


def test_prueba_workflow_acciones_fijadas_a_una_version_mayor(wf_prueba):
    usos = re.findall(r"uses:\s*(\S+)", wf_prueba)
    assert usos
    for uso in usos:
        assert re.fullmatch(r"[\w./-]+@v\d+", uso), uso


def test_prueba_workflow_no_interpola_datos_del_evento_dentro_de_run(wf_prueba):
    for linea in wf_prueba.splitlines():
        if "${{ github.event." in linea and not linea.startswith("#"):
            assert re.match(r"\s*(\w+:|- name:|if:)", linea), linea


def test_prueba_script_se_niega_a_correr_fuera_de_github_actions(ps1):
    # Instala y desinstala de verdad: en una máquina con datos (la de Luciano) no puede correr.
    codigo = "\n".join(l for l in ps1.splitlines() if not l.lstrip().startswith("#"))
    guarda = codigo.index("GITHUB_ACTIONS")
    assert guarda < codigo.index("Start-Process"), "la guarda va antes de instalar nada"
    assert re.search(r"if\s*\(-not\s+\$env:GITHUB_ACTIONS\)\s*\{\s*throw", codigo)
    # No hay forma de saltearla ni de correrla sobre una instalación o datos existentes.
    assert not re.search(r"param\([^)]*(Force|Forzar|Saltear|Skip)", codigo, re.I | re.S)
    assert re.search(r"Test-Path\s+\$datos", codigo) and re.search(r"Test-Path\s+\$app", codigo)
    assert "ya hay" in ps1.lower()


def test_prueba_script_instala_arranca_y_espera_el_health_de_streamlit(ps1):
    assert "/VERYSILENT" in ps1 and "/SUPPRESSMSGBOXES" in ps1 and "/NORESTART" in ps1
    assert "lanzador.bat" in ps1
    assert "_stcore/health" in ps1
    assert re.search(r"-eq\s+'ok'|-eq\s+\"ok\"", ps1)


def test_prueba_script_verifica_el_python_de_la_app_y_que_no_hay_junctions(ps1):
    assert r"python\python.exe" in ps1
    assert "pyvenv.cfg" in ps1
    assert "cpython-3.12-windows" in ps1, "el venv no puede apuntar al enlace de versión menor"


def test_prueba_script_verifica_migracion_y_copia_automatica(ps1):
    assert "PRAGMA user_version" in ps1
    assert "codigo_de_version" in ps1
    assert "database_pre-v" in ps1
    # Simula venir de una versión vieja y que la copia previa contenga los datos marcados.
    assert re.search(r"\$versionVieja\s*=\s*1301", ps1)
    assert re.search(r"poner_version[^\n]*\$versionVieja", ps1)


def test_prueba_script_reinstala_en_silencio_y_exige_que_los_datos_sigan(ps1):
    assert ps1.count("Instalar ") >= 3 or ps1.count("Instalar-") >= 1
    assert re.search(r"marca", ps1, re.I)
    assert "los datos se conservaron" in ps1.lower()
    assert "desinstalar en silencio no borra la base" in ps1.lower()


def test_prueba_script_cubre_basenueva_con_copia_y_desinstalacion_silenciosa(ps1):
    assert "/BASENUEVA=1" in ps1
    assert "database_antes-de-reinstalar_" in ps1
    assert "unins000.exe" in ps1
    assert re.search(r"desinstal", ps1, re.I) and "datos" in ps1.lower()


# ---------------------------------------------------------------------------
# D-080: la consola del lanzador abre minimizada y con un título claro
# ---------------------------------------------------------------------------
#
# La ventana negra ES la aplicación (Streamlit corre dentro): cerrarla cierra la
# app. Por eso arranca minimizada (para que no estorbe) y con un título que dice
# que no se cierre. Como minimizada un error quedaría escondido, los errores
# abren un cartel de Windows que manda a esa ventana.

TITULO_CONSOLA = "Gestor de Aulas: no cerrar"


def test_lanzador_pone_titulo_claro_a_la_consola_al_arrancar(lanzador):
    lineas = _lineas_lanzador(lanzador)
    assert f"title {TITULO_CONSOLA}" in lineas
    # Antes de cualquier trabajo largo (uv sync tarda ~1 minuto la primera vez).
    assert lineas.index(f"title {TITULO_CONSOLA}") < _indice(lineas, '"%UV_BIN%" sync')
    assert lineas.index(f"title {TITULO_CONSOLA}") < _indice(lineas, "set \"UV_BIN=")


def test_lanzador_dice_que_la_ventana_es_la_app_y_que_cerrarla_la_cierra(lanzador):
    lineas = _lineas_lanzador(lanzador)
    inicio = _indice(lineas, "echo Iniciando la aplicacion")
    fin = _indice(lineas, '"%UV_BIN%" run streamlit')
    texto = " ".join(lineas[inicio:fin]).lower()
    assert "no la cierres" in texto or "no cierres" in texto
    assert "minimizada" in texto and "barra de tareas" in texto
    assert "cerrarla" in texto or "si la cerras" in texto or "cierra la aplicacion" in texto
    assert "deja de funcionar" in texto or "se cierra la aplicacion" in texto


def test_lanzador_con_la_consola_minimizada_todo_error_abre_un_cartel_de_windows(lanzador):
    lineas = _lineas_lanzador(lanzador)
    pausas = [i for i, l in enumerate(lineas) if l.lower() == "pause"]
    assert len(pausas) >= 5, "se esperaban las 5 salidas con error del lanzador"
    for i in pausas:
        previas = lineas[max(0, i - 12):i]
        assert "call :avisar_error" in [l.lower() for l in previas], (
            f"el error de la línea {i + 1} quedaría escondido en la ventana minimizada"
        )


def test_lanzador_el_aviso_de_error_usa_un_cartel_y_cambia_el_titulo(lanzador):
    lineas = _lineas_lanzador(lanzador)
    bloque = [l for l in _bloque(lineas, ":avisar_error")]
    texto = "\n".join(bloque)
    assert "title Gestor de Aulas: error" in bloque
    assert "MessageBox" in texto and "powershell" in texto.lower()
    assert ">nul 2>&1" in texto, "si PowerShell no está, el aviso falla en silencio y el error sigue en consola"
    assert [l for l in bloque if l][-1].lower() == "exit /b 0", "tiene que volver a quien lo llamó"
    # El cartel manda a la ventana de la barra de tareas.
    assert "barra de tareas" in texto.lower() and "Gestor de Aulas: error" in texto
    # `call :etiqueta` sólo se llega desde un `call`: la subrutina va después del arranque.
    assert lineas.index(":avisar_error") > lineas.index("goto end")


def test_lanzador_el_cartel_de_error_no_rompe_la_sintaxis_de_cmd(lanzador):
    lineas = _lineas_lanzador(lanzador)
    texto = "\n".join(_bloque(lineas, ":avisar_error"))
    # Dentro del comando de PowerShell: comillas simples adentro y sin %, ! ni ^.
    comando = [l for l in texto.splitlines() if "MessageBox" in l][0]
    interior = re.search(r'-Command "(.*)"', comando).group(1)
    assert '"' not in interior
    assert not re.search(r"[%!^&|<>]", interior)


def test_iss_los_accesos_directos_y_la_apertura_posterior_arrancan_minimizados(iss):
    iconos = re.search(r"^\[Icons\](.*?)^\[", iss, re.S | re.M).group(1)
    lineas = [l for l in iconos.splitlines() if l.strip().startswith("Name:")]
    assert len(lineas) == 2
    for l in lineas:
        assert "runminimized" in l, l
    run = re.search(r"^\[Run\](.*?)^\[", iss, re.S | re.M).group(1)
    assert "runminimized" in run


def test_prueba_script_verifica_que_el_acceso_directo_arranca_minimizado(ps1):
    assert "WScript.Shell" in ps1 and "CreateShortcut" in ps1
    assert re.search(r"WindowStyle\s+-eq\s+7", ps1)
    assert "Gestor de Aulas.lnk" in ps1


def test_readme_explica_que_la_ventana_negra_es_la_app_y_arranca_minimizada(readme):
    plano = _plano(readme).lower()
    assert "minimizada" in plano
    assert "gestor de aulas: no cerrar" in plano
    assert "cerrarla" in plano or "si se cierra" in plano
