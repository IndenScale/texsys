#!/usr/bin/env bash
set -euo pipefail
WORKSPACE_DIR="${HARBOR_WORKSPACE_DIR:-/workspace}"
"${HARBOR_PYTHON_BIN:-python3}" - <<PY
import json
import subprocess
from pathlib import Path

proc = subprocess.run(
  ["texsys", "judge", "${WORKSPACE_DIR}", "--mode", "full", "--json"],
  capture_output=True,
  text=True,
  check=False,
)
report = json.loads(proc.stdout)
unsat = report.get("unsat_core") or {}
diagnosis = {
  "verdict": report["verdict"],
  "feasible": False,
  "detected_rules": sorted({v["rule"] for v in (report.get("violations") or []) if v.get("rule")}),
  "coupled_variables": list(unsat.get("coupled_variables") or []),
  "relaxation_recommendations": list(unsat.get("minimal_relaxation_hints") or []),
}
Path("${WORKSPACE_DIR}/unsat-diagnosis.json").write_text(
  json.dumps(diagnosis, indent=2, ensure_ascii=False) + "\n",
  encoding="utf-8",
)
PY
