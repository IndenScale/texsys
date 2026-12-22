#!/bin/sh
set -eu
config="$HOME/.config/kicad/9.0"
mkdir -p "$config" lib/Switch_Keyboard_Hotswap_Kailh.pretty lib/3dmodels/com_github_perigoso_keyswitch-kicad-library
cp /usr/share/kicad/template/sym-lib-table /usr/share/kicad/template/fp-lib-table "$config/"
cp /bridge/fp-lib-table .
if [ ! -e matrix.kicad_pro ]; then
  cp /usr/share/kicad/template/kicad.kicad_pro matrix.kicad_pro
fi
cp /opt/kiswitch/library/footprints/Switch_Keyboard_Hotswap_Kailh.pretty/SW_Hotswap_Kailh_MX_1.00u.kicad_mod lib/Switch_Keyboard_Hotswap_Kailh.pretty/
cp /opt/kiswitch/LICENSE-* lib/
dir=lib/3dmodels/com_github_perigoso_keyswitch-kicad-library/3d-library.3dshapes
mkdir -p "$dir"
cp /opt/kiswitch/library/3dmodels/3d-library.3dshapes/SW_Hotswap_Kailh_MX.stp "$dir/"
cp /opt/kiswitch/library/3dmodels/3d-library.3dshapes/SW_Hotswap_Kailh_MX.wrl "$dir/"
export KICAD6_3RD_PARTY="$PWD/lib"
export KICAD9_3RD_PARTY="$PWD/lib"
