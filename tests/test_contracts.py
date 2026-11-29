import json
import math
import subprocess
import sys

import pytest
import typer
from typer.testing import CliRunner

from texsys.cli import _exit_for_status
from texsys.evidence import canonical_digest, canonical_json_digest
from texsys.status import (
  ERROR,
  FAIL,
  INDETERMINATE,
  PASS,
  combine_statuses,
  status_exit_code,
  validate_status,
)


@pytest.mark.parametrize(
  ("statuses", "expected"),
  [
    (set(), INDETERMINATE),
    ({PASS}, PASS),
    ({PASS, INDETERMINATE}, INDETERMINATE),
    ({PASS, FAIL}, FAIL),
    ({PASS, INDETERMINATE, FAIL}, FAIL),
    ({PASS, INDETERMINATE, FAIL, ERROR}, ERROR),
  ],
)
def test_combine_statuses_priority_and_empty_default(statuses, expected) -> None:
  assert combine_statuses(statuses) == expected


def test_combine_statuses_allows_explicit_empty_pass() -> None:
  assert combine_statuses(set(), empty=PASS) == PASS
  with pytest.raises(ValueError, match="Unsupported engineering status"):
    combine_statuses(set(), empty="warning")


@pytest.mark.parametrize("status", ["passed", "warning", "", "PASS", None, 1])
def test_invalid_statuses_are_rejected(status) -> None:
  with pytest.raises(ValueError, match="Unsupported engineering status"):
    validate_status(status)
  with pytest.raises(ValueError, match="Unsupported engineering status"):
    combine_statuses({PASS, status})
  with pytest.raises(ValueError, match="Unsupported engineering status"):
    status_exit_code(status)


@pytest.mark.parametrize(
  ("status", "code"),
  [(PASS, 0), (FAIL, 1), (ERROR, 2), (INDETERMINATE, 3)],
)
def test_cli_status_exit_codes_are_stable(status, code) -> None:
  app = typer.Typer()

  @app.command()
  def gate(status: str) -> None:
    _exit_for_status(status)

  result = CliRunner().invoke(app, [status])

  assert result.exit_code == code, result.output
  assert status_exit_code(status) == code


def test_legacy_evidence_and_diagram_digest_bytes_are_unchanged() -> None:
  script = """
import json
from texsys_diagram import digest
print(json.dumps(digest({"z": "中文", "a": [1, True, None]})))
"""
  completed = subprocess.run([sys.executable, "-c", script], check=True, capture_output=True, text=True)

  assert json.loads(completed.stdout) == "sha256:df3561382de24b4ad95e92ad5f3f0219934b87e3f2fe8914f8a381949ee711a1"


def test_legacy_bom_digest_bytes_and_nonfinite_compatibility_are_unchanged() -> None:
  script = """
import json
from texsys_bom.contracts import canonical_digest
print(json.dumps([
  canonical_digest({"z": "中文", "a": [1, True, None]}),
  canonical_digest({"value": float("nan")}),
]))
"""
  completed = subprocess.run([sys.executable, "-c", script], check=True, capture_output=True, text=True)

  assert json.loads(completed.stdout) == [
    "sha256:db6a0f2ebe94b34e63a8bbcc767de7852280476696e69e1152bdbb07a6f3cf32",
    "sha256:159f99e03ec6dfb7edcad87bac613ac97a235493ad8b79b33cfa4002fb4477f8",
  ]


def test_canonical_json_v2_is_explicit_compact_and_rejects_nonfinite_values() -> None:
  value = {"z": "中文", "a": [1, True, None]}

  assert canonical_json_digest(value) == (
    "sha256:db6a0f2ebe94b34e63a8bbcc767de7852280476696e69e1152bdbb07a6f3cf32"
  )
  assert canonical_json_digest(value, version=2, compact=False) == canonical_digest(value)
  for nonfinite in (math.nan, math.inf, -math.inf):
    with pytest.raises(ValueError):
      canonical_json_digest({"value": nonfinite})
  with pytest.raises(ValueError, match="Unsupported canonical JSON digest version"):
    canonical_json_digest(value, version=1)
