#!/bin/sh
set -eu
here=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
if [ "$(podman info --format '{{.Host.Arch}}')" != "arm64" ]; then
  echo '此锁定工具包使用 arm64。' >&2
  exit 2
fi
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
cp "$here"/Containerfile "$here"/Integrationfile "$here"/pyproject.toml "$here"/uv.lock "$tmp/"
cd "$tmp"
podman build -t localhost/texsys/kicad:9.0.2-r1 -f Containerfile .
fetch() {
  if [ -n "$CACHE_HINT" ] && [ -f "$CACHE_HINT/$1" ]; then
    cp "$CACHE_HINT/$1" "$1"
  else
    curl -fLsS --retry 3 --max-time 240 "$2" -o "$1"
  fi
  printf '%s  %s\n' "$3" "$1" | shasum -a 256 -c -
}
CACHE_HINT=${TEXSYS_KICAD_CACHE:-}
fetch freerouting.tar.gz \
  'https://github.com/freerouting/freerouting/releases/download/v2.6.0/freerouting-cli-2.6.0-linux-arm64.tar.gz' \
  fdbe82a36a1ae1e937819670630cfb5d05e6844850afc0144792e5d6c4ca9ab5
fetch kiswitch.tar.gz \
  'https://codeload.github.com/kiswitch/keyswitch-kicad-library/tar.gz/9edbd5ea3f5f4e36cbdfaefdf3d8b5c28277a416' \
  6ecae8089e8298c799192253a4055401ead404d68f89c610ce8566c1cf5e469a
diodes=https://gitlab.com/kicad/libraries/kicad-packages3D/-/raw/9.0.2/Diode_SMD.3dshapes
fetch D_SOD-123.step "$diodes/D_SOD-123.step" \
  4413b86c5a559a63b29f1f53fd235ffe38dd235d3c16750a8a78e855c9a802ef
fetch D_SOD-123.wrl "$diodes/D_SOD-123.wrl" \
  5fd4e8488bd75b6b0fad9ad82e75257cf19dc83750caac25b29b758def07b636
podman build --pull=never -t localhost/texsys/kicad:9.0.2-fr2.6.0 -f Integrationfile .
