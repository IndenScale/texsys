#!/bin/sh
set -eu
stage=$1
mkdir -p "$HOME" vector
. /bridge/library.sh

case "$stage" in
  inspect|cut)
    cp /source/matrix.kicad_pcb /source/matrix.kicad_sch /source/matrix.kicad_pro .
    if [ "$stage" = "cut" ]; then
      uv run --offline --python /opt/kicad/bin/python --no-project python -B /bridge/board.py break >cut.log 2>&1
    fi
    ;;
  build|reversed)
    if [ "$stage" = "reversed" ]; then
      uv run --offline --locked --project /opt/schematic python -B /bridge/schematic.py /input --reverse-one
    else
      uv run --offline --locked --project /opt/schematic python -B /bridge/schematic.py /input
    fi
    ;;
  *) exit 2 ;;
esac
kicad-cli sch export netlist --format kicadxml -o nets.xml matrix.kicad_sch
kicad-cli sch erc --format json --severity-all -o erc.json matrix.kicad_sch
if [ "$stage" = "build" ] || [ "$stage" = "reversed" ]; then
  uv run --offline --python /opt/kicad/bin/python --no-project python -B /bridge/board.py create >create.log 2>&1
  timeout 100 freerouting-cli -de matrix.dsn -do matrix.ses --router.autorouter.max_passes=15 --router.max_threads=1 \
    --gui.enabled=false --usage_and_diagnostic_data.disable_analytics=true >routing.log 2>&1
  uv run --offline --python /opt/kicad/bin/python --no-project python -B /bridge/board.py route >handoff.log 2>&1
else
  uv run --offline --python /opt/kicad/bin/python --no-project python -B /bridge/board.py inspect >handoff.log 2>&1
fi
kicad-cli pcb drc --format json --schematic-parity --all-track-errors --severity-all -o drc.json matrix.kicad_pcb
kicad-cli sch export svg -o vector matrix.kicad_sch
kicad-cli sch export bom -o electrical.csv matrix.kicad_sch
if [ "$stage" != "build" ] && [ "$stage" != "inspect" ]; then
  exit 0
fi
mkdir -p manufacturing
kicad-cli pcb export gerbers --layers F.Cu,B.Cu,F.Mask,B.Mask,F.Silkscreen,B.Silkscreen,B.Paste,Edge.Cuts \
  --no-protel-ext -o manufacturing/ matrix.kicad_pcb
kicad-cli pcb export drill --excellon-separate-th --excellon-units mm -o manufacturing/ matrix.kicad_pcb
kicad-cli pcb export ipcd356 -o manufacturing/matrix.d356 matrix.kicad_pcb
if [ "$stage" = "inspect" ]; then
  exit 0
fi
kicad-cli pcb export svg --mode-single --layers F.Cu,Edge.Cuts,F.Silkscreen --page-size-mode 2 \
  --exclude-drawing-sheet -o vector/top.svg matrix.kicad_pcb
kicad-cli pcb export svg --mirror --mode-single --layers B.Cu,Edge.Cuts,B.Silkscreen --page-size-mode 2 \
  --exclude-drawing-sheet -o vector/bottom.svg matrix.kicad_pcb
kicad-cli pcb export step --user-origin 80x60mm --subst-models -o matrix.step matrix.kicad_pcb >step.log 2>&1
kicad-cli pcb export glb --user-origin 80x60mm --subst-models --include-pads --include-tracks \
  --include-silkscreen -o matrix.glb matrix.kicad_pcb >glb.log 2>&1
kicad-cli pcb render --width 1350 --height 900 --side bottom --background opaque --quality high \
  --rotate 15,0,0 --zoom 1.1 -o vector/back.png matrix.kicad_pcb >render.log 2>&1
