#!/usr/bin/env bash
set -euo pipefail
WORKSPACE_DIR="${HARBOR_WORKSPACE_DIR:-/workspace}"
"${HARBOR_PYTHON_BIN:-python3}" - <<PY
import json
from pathlib import Path

p = Path("${WORKSPACE_DIR}/src/derived-design.json")
doc = json.loads(p.read_text(encoding="utf-8"))
doc["placements"][0]["origin_m"] = [2.0, 1.5, 0.0]
doc["placements"][0]["door_swing_polygon"] = [
  [2.0, 0.4],
  [2.6, 0.4],
  [2.6, 1.3],
  [2.0, 1.3],
]
p.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
PY
