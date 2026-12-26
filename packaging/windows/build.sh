#!/usr/bin/env bash
# Builds the Windows installer (PersonAI-Agents-Setup.exe) from Linux - no Windows machine needed.
#
#   sudo apt-get install -y gcc-mingw-w64-x86-64 nsis      # once
#   packaging/windows/build.sh                              # -> dist/windows/PersonAI-Agents-Setup.exe
#
# Steps: download a standalone Windows Python, install the Windows builds of the libraries into it,
# copy the web app, precompile everything, compile the small launcher exe and pack it all with NSIS.
set -euo pipefail

PY_TAG="20241206"
PY_VER="3.12.8"
PY_BASE="https://github.com/astral-sh/python-build-standalone/releases/download/${PY_TAG}"

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
HERE="$ROOT/packaging/windows"
WORK="${WORK:-$ROOT/build/windows}"
OUT="$ROOT/dist/windows"
STAGE="$WORK/stage"
VERSION="$(sed -n 's/^version = "\(.*\)"/\1/p' "$ROOT/pyproject.toml" | head -1)"

mkdir -p "$WORK" "$OUT"
cd "$WORK"

fetch() {  # fetch <file> : downloads once into the work folder
  [ -s "$1" ] || curl -fsSL -o "$1" "$PY_BASE/$1"
}

echo "==> Python $PY_VER for Windows"
WIN_PY="cpython-${PY_VER}+${PY_TAG}-x86_64-pc-windows-msvc-install_only.tar.gz"
fetch "$WIN_PY"
rm -rf "$STAGE" && mkdir -p "$STAGE"
tar xzf "$WIN_PY" && mv python "$STAGE/runtime"

echo "==> Libraries (Windows builds)"
SITE="$STAGE/runtime/Lib/site-packages"
PIPW=(python3 -m pip install --quiet --disable-pip-version-check --target "$SITE" --platform win_amd64
      --python-version 3.12 --implementation cp --abi cp312 --only-binary=:all: --upgrade)
rm -rf "$WORK/wheel" && python3 -m pip wheel --quiet --no-deps -w "$WORK/wheel" "$ROOT"
# uvicorn without [standard]: its extras are optional, and pip would evaluate their markers for Linux.
"${PIPW[@]}" anthropic ddgs httpx trafilatura python-dotenv rich fastapi uvicorn python-multipart \
  pandas openpyxl numpy pypdf python-docx mcp
# Windows-only dependencies that pip skips when it runs on Linux.
"${PIPW[@]}" --no-deps pywin32 truststore tzdata colorama
"${PIPW[@]}" --no-deps "$WORK"/wheel/*.whl

echo "==> App files"
mkdir -p "$STAGE/app"
cp -r "$ROOT/web" "$ROOT/evals" "$ROOT/examples" "$STAGE/app/"

echo "==> Trimming"
R="$STAGE/runtime"
rm -rf "$R/tcl" "$R/include" "$R/libs" "$R/Scripts" "$R/Lib/idlelib" "$R/Lib/tkinter" "$R/Lib/turtledemo" \
       "$R/Lib/test" "$R/Lib/ensurepip" "$R/Lib/site-packages/pip" "$R/Lib/site-packages/pip-"* \
       "$SITE/pythonwin" "$SITE/PyWin32.chm" "$SITE/bin"
rm -f "$R"/*.pdb "$R/DLLs/_tkinter.pyd" "$R/DLLs/tcl86t.dll" "$R/DLLs/tk86t.dll"
find "$STAGE" -name "__pycache__" -type d -prune -exec rm -rf {} +
find "$SITE" -path "*/tests/*" -name "*.py" -delete 2>/dev/null || true

echo "==> Precompiling (faster first start)"
LIN_PY="cpython-${PY_VER}+${PY_TAG}-x86_64-unknown-linux-gnu-install_only.tar.gz"
fetch "$LIN_PY"
rm -rf "$WORK/hostpy" && mkdir -p "$WORK/hostpy" && tar xzf "$LIN_PY" -C "$WORK/hostpy"
"$WORK/hostpy/python/bin/python3" -m compileall -q -j 0 --invalidation-mode unchecked-hash "$R/Lib" || true

echo "==> Launcher exe and icon"
python3 - "$ROOT/web/icons/icon-512.png" "$WORK/app.ico" <<'PY'
import sys
from PIL import Image
Image.open(sys.argv[1]).convert("RGBA").save(sys.argv[2], sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
PY
cp "$HERE/launcher.rc" "$WORK/"
x86_64-w64-mingw32-windres "$WORK/launcher.rc" -O coff -o "$WORK/launcher.res"
x86_64-w64-mingw32-gcc -O2 -municode -mwindows -s -o "$STAGE/PersonAI Agents.exe" \
  "$HERE/launcher.c" "$WORK/launcher.res"

echo "==> Installer"
cp "$HERE/installer.nsi" "$WORK/"
makensis -V2 -DVERSION="$VERSION" -DSTAGE="$STAGE" -DOUTFILE="$OUT/PersonAI-Agents-Setup.exe" "$WORK/installer.nsi"
# Portable version too: unzip anywhere and double-click "PersonAI Agents.exe".
(cd "$STAGE/.." && rm -f "$OUT/PersonAI-Agents-Portable.zip" && cp "$WORK/app.ico" "$STAGE/" \
  && mv stage "PersonAI Agents" && zip -qr -9 "$OUT/PersonAI-Agents-Portable.zip" "PersonAI Agents" \
  && mv "PersonAI Agents" stage)

ls -lh "$OUT"
