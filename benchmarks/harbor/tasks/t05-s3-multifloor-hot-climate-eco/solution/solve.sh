#!/usr/bin/env bash
set -euo pipefail
WORKSPACE_DIR="${HARBOR_WORKSPACE_DIR:-/workspace}"
"${HARBOR_PYTHON_BIN:-python3}" - <<PY
import json
from pathlib import Path

p = Path("${WORKSPACE_DIR}/src/derived-design.json")
doc = json.loads(p.read_text(encoding="utf-8"))
doc["site_conditions"]["tcs_supply_c"] = 33.0
doc["site_conditions"]["fws_supply_c"] = 25.0
doc["hydraulic_network"]["pipes"][2]["diameter_mm"] = 150.0
p.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
PY
