#!/usr/bin/env bash
set -euo pipefail
WORKSPACE_DIR="${HARBOR_WORKSPACE_DIR:-/workspace}"
"${HARBOR_PYTHON_BIN:-python3}" - <<PY
import json
from pathlib import Path

p = Path("${WORKSPACE_DIR}/src/frc-study.json")
doc = json.loads(p.read_text(encoding="utf-8"))
doc["branch_manifolds"][0]["isolated_branches"] = 0
p.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
PY
texsys check -p "${WORKSPACE_DIR}"
texsys build -p "${WORKSPACE_DIR}"
texsys signoff pack -p "${WORKSPACE_DIR}" --deck hall1-6domain-aidc-signoff --mode full
