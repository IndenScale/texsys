#!/usr/bin/env bash
set -euo pipefail
WORKSPACE_DIR="${HARBOR_WORKSPACE_DIR:-/workspace}"
"${HARBOR_PYTHON_BIN:-python3}" - <<PY
import json
from pathlib import Path

p = Path("${WORKSPACE_DIR}/src/derived-design.json")
doc = json.loads(p.read_text(encoding="utf-8"))
doc["electrical_network"]["branches"][0]["r_ohm"] = 0.0018
doc["electrical_network"]["branches"][0]["ampacity_a"] = 4000.0
p.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
PY
