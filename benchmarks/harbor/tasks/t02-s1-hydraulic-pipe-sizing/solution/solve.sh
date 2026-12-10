#!/usr/bin/env bash
set -euo pipefail
WORKSPACE_DIR="${HARBOR_WORKSPACE_DIR:-/workspace}"
"${HARBOR_PYTHON_BIN:-python3}" - <<PY
import json
from pathlib import Path

p = Path("${WORKSPACE_DIR}/src/derived-design.json")
doc = json.loads(p.read_text(encoding="utf-8"))
doc["hydraulic_network"]["nodes"][0]["pressure_kpa"] = 280.0
diams = {"P-SUP": 125.0, "P-BR-1": 100.0, "P-BR-2": 100.0}
for pipe in doc["hydraulic_network"]["pipes"]:
  if pipe["id"] in diams:
    pipe["diameter_mm"] = diams[pipe["id"]]
p.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
PY
