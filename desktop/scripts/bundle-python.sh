#!/bin/bash
# Build the Python that ships inside the Mac app: a standalone CPython with the backend and
# its locked dependencies installed into it. The result, build/python, can be moved anywhere.
set -euo pipefail
cd "$(dirname "$0")/.."

VERSION=3.13
OUT="$PWD/build/python"
REQUIREMENTS="$PWD/build/requirements.txt"

rm -rf "$OUT"
mkdir -p build
uv python install --no-bin "$VERSION"
SOURCE="$(uv python find --managed-python --no-project "$VERSION")"
SOURCE="$(cd "$(dirname "$SOURCE")/.." && pwd -P)"
cp -R "$SOURCE" "$OUT"

# Keep the one real interpreter: the other names are links to it.
find "$OUT/bin" -mindepth 1 ! -name "python$VERSION" -delete
LIB="$OUT/lib/python$VERSION"
rm -f "$LIB/EXTERNALLY-MANAGED"
# Not needed to run the backend: Tk, IDLE, pip, headers, docs and the standard library's tests.
rm -rf "$OUT/include" "$OUT/share" "$OUT"/lib/{pkgconfig,itcl*,tcl*,tk*,thread*,libtcl*,libtk*} \
  "$LIB"/{idlelib,tkinter,turtledemo,ensurepip,test,config-*} "$LIB"/lib-dynload/_tkinter* \
  "$LIB"/site-packages/pip*

PYTHON="$OUT/bin/python$VERSION"
(cd ../backend && uv export --quiet --frozen --no-dev --no-emit-project --output-file "$REQUIREMENTS" >/dev/null)
uv pip install --quiet --python "$PYTHON" --link-mode copy --require-hashes -r "$REQUIREMENTS"
uv pip install --quiet --python "$PYTHON" --link-mode copy --no-deps --reinstall-package shortfilm ../backend
find "$OUT/bin" -mindepth 1 ! -name "python$VERSION" -delete

# Compile everything now: the app never writes inside its own bundle.
find "$OUT" -name __pycache__ -type d -prune -exec rm -rf {} +
"$PYTHON" -I -m compileall -q -j 0 --invalidation-mode unchecked-hash "$LIB"

"$PYTHON" -I -B -c "import shortfilm.desktop"
du -sh "$OUT"
