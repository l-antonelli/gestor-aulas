#!/usr/bin/env bash
# Arma el instalador de Windows (dist/Instalar-GestorAulas-vX.Y.Z.exe).
#
# Envuelve el mismo bundle que el ZIP portable: primero corre
# scripts/build_portable_zip.sh (sin modificarlo; deja el staging en
# dist/gestor-aulas/ y el ZIP en dist/) y después compila
# installer/gestor-aulas.iss con Inno Setup.
#
# Cómo compila, en orden:
#   1. `iscc` si está en el PATH (Windows, o Inno Setup instalado con Wine).
#   2. Docker con la imagen amake/innosetup (Inno Setup sobre Wine): es el
#      camino normal desde macOS o Linux. Se cambia con INNOSETUP_IMAGE.
#
# Uso:
#   scripts/build_installer.sh [version]
#
# Si no se pasa versión, la lee de pyproject.toml. Requiere lo mismo que
# build_portable_zip.sh (curl, unzip, rsync) y iscc o docker.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

if [[ $# -ge 1 ]]; then
    VERSION="$1"
else
    VERSION="$(grep '^version' pyproject.toml | head -1 | cut -d'"' -f2)"
fi

# Imagen fijada por digest (equivale a amake/innosetup:innosetup7, Inno Setup
# 7.1.1 sobre Wine) para que el build no cambie si se republica el tag. Para
# actualizarla: docker pull amake/innosetup:innosetup7 y copiar el digest de
# `docker image inspect --format '{{index .RepoDigests 0}}'`; el workflow
# fija el mismo digest y un test verifica que coincidan.
INNOSETUP_IMAGE="${INNOSETUP_IMAGE:-amake/innosetup@sha256:a95717f466f35d59fe5e0d0c0a0f15ad9eaa9d2500981a3bf5eda708a60bc71c}"
# Python que viaja DENTRO de la app (D-074): python-build-standalone 3.12.14 para
# Windows x64, fijado por release y por SHA256 (el de SHA256SUMS de esa release).
# El lanzador lo usa por ruta, sin `uv python install`: ese comando crea una
# junction de versión menor que Windows rechaza ("untrusted mount point", error
# 448) y uv 0.12 no tiene forma de omitirla. Tiene que cumplir el requires-python
# de pyproject.toml (un test lo verifica).
PBS_URL="https://github.com/astral-sh/python-build-standalone/releases/download/20260924/cpython-3.12.14%2B20260924-x86_64-pc-windows-msvc-install_only_stripped.tar.gz"
PBS_SHA256="c5bf8edfe858c1df9891be498b5bbc8761d383df5b9790658b088fea4870433a"
PBS_CACHE="dist/pbs-cache"
ISS="installer/gestor-aulas.iss"
EXE="dist/Instalar-GestorAulas-v${VERSION}.exe"

echo "==================================================================="
echo "  Build del instalador de gestor-aulas v$VERSION"
echo "==================================================================="

# 1. Staging + ZIP portable (el ZIP sigue siendo una distribución válida).
scripts/build_portable_zip.sh "$VERSION"

# 1b. Python standalone dentro del staging (después del ZIP: el ZIP portable no
# lo lleva). El .iss lo instala con el resto de dist/gestor-aulas/.
echo ""
echo "Python que trae la app (python-build-standalone)..."
mkdir -p "$PBS_CACHE"
PBS_FILE="$PBS_CACHE/$(basename "$PBS_URL")"
if [[ ! -f "$PBS_FILE" ]]; then
    curl -fsSL -o "$PBS_FILE.part" "$PBS_URL"
    mv "$PBS_FILE.part" "$PBS_FILE"
fi
if command -v sha256sum >/dev/null 2>&1; then
    ACTUAL="$(sha256sum "$PBS_FILE" | cut -d' ' -f1)"
else
    ACTUAL="$(shasum -a 256 "$PBS_FILE" | cut -d' ' -f1)"
fi
if [[ "$ACTUAL" != "$PBS_SHA256" ]]; then
    echo "El Python descargado no coincide con el hash fijado ($ACTUAL, se esperaba $PBS_SHA256)." >&2
    rm -f "$PBS_FILE"
    exit 1
fi
tar -xzf "$PBS_FILE" -C dist/gestor-aulas
if [[ ! -f dist/gestor-aulas/python/python.exe ]]; then
    echo "El Python descargado no trae python/python.exe." >&2
    exit 1
fi

# 2. Compilar el instalador.
echo ""
echo "Compilando $ISS..."

rm -f "$EXE"
if command -v iscc >/dev/null 2>&1; then
    iscc "/DAppVersion=${VERSION}" "$ISS"
elif command -v docker >/dev/null 2>&1; then
    # Locale UTF-8: las páginas de Streamlit tienen emojis en el nombre y con el
    # locale C de la imagen Wine falla con "Invalid name".
    docker run --rm -e LC_ALL=C.UTF-8 -e LANG=C.UTF-8 \
        -v "$REPO_ROOT:/work" "$INNOSETUP_IMAGE" \
        "/DAppVersion=${VERSION}" "$ISS"
else
    echo "No encuentro iscc ni docker: instalá Inno Setup o Docker." >&2
    exit 1
fi

if [[ ! -f "$EXE" ]]; then
    echo "El compilador terminó pero no generó $EXE" >&2
    exit 1
fi

SIZE="$(du -h "$EXE" | cut -f1)"
echo ""
echo "==================================================================="
echo "  Instalador listo:"
echo "  $REPO_ROOT/$EXE   ($SIZE)"
echo ""
echo "  Subir como asset de la release con:"
echo "    gh release upload v${VERSION} $EXE"
echo "==================================================================="
