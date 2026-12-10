#!/usr/bin/env bash
set -euo pipefail
WORKSPACE_DIR="${HARBOR_WORKSPACE_DIR:-/workspace}"
"${HARBOR_PYTHON_BIN:-python3}" - <<PY
import json
from pathlib import Path

p = Path("${WORKSPACE_DIR}/src/derived-design.json")
doc = json.loads(p.read_text(encoding="utf-8"))
doc["site_conditions"]["tcs_supply_c"] = 30.0
doc["site_conditions"]["fws_supply_c"] = 20.0
doc["site_conditions"]["floor_load_kpa"] = 11.5
doc["prefabrication_ratio"] = 0.85
doc["second_source_coverage"] = 0.95
doc["hydraulic_network"]["pipes"][0]["diameter_mm"] = 350.0
doc["hydraulic_network"]["pipes"][1]["diameter_mm"] = 350.0
p.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
PY
