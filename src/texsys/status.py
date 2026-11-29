"""Shared engineering status vocabulary, aggregation and process exit codes."""

from collections.abc import Iterable

PASS = "pass"
FAIL = "fail"
INDETERMINATE = "indeterminate"
ERROR = "error"

STATUSES = frozenset({PASS, FAIL, INDETERMINATE, ERROR})
_STATUS_PRIORITY = {PASS: 0, INDETERMINATE: 1, FAIL: 2, ERROR: 3}


def validate_status(status: str) -> str:
  """Return a recognized status, rejecting misspellings and foreign verdicts."""
  if not isinstance(status, str) or status not in STATUSES:
    raise ValueError(f"Unsupported engineering status: {status!r}")
  return status


def combine_statuses(statuses: Iterable[str], *, empty: str = INDETERMINATE) -> str:
  """Combine statuses by severity; an empty gate set is indeterminate by default."""
  selected: set[str] = set()
  for status in statuses:
    selected.add(validate_status(status))
  validate_status(empty)
  if not selected:
    return empty
  return max(selected, key=_STATUS_PRIORITY.__getitem__)


def status_exit_code(status: str) -> int:
  """Map a validated engineering status to its stable CLI exit code."""
  validate_status(status)
  return {PASS: 0, FAIL: 1, ERROR: 2, INDETERMINATE: 3}[status]
