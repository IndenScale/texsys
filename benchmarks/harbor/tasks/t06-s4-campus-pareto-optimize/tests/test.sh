#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOG_DIR="${HARBOR_VERIFIER_LOG_DIR:-/logs/verifier}"
WORKSPACE_DIR="${HARBOR_WORKSPACE_DIR:-/workspace}"
PYTHON_BIN="${HARBOR_PYTHON_BIN:-python}"

"${PYTHON_BIN}" -m texsys.harbor_grader \
  --workspace "${WORKSPACE_DIR}" \
  --spec "${SCRIPT_DIR}/grader_spec.json" \
  --log-dir "${LOG_DIR}"
