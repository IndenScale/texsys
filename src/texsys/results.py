"""Shared engineering assessment envelopes; domain packages own the physics."""

from collections.abc import Iterable, Mapping
from typing import Any


def assess_checks(checks: Iterable[Mapping[str, Any]], *, execution_status: str | None = None) -> str:
  from texsys.status import combine_statuses

  statuses = {str(check["status"]) for check in checks}
  if execution_status is not None:
    statuses.add(execution_status)
  return combine_statuses(statuses)


def engineering_result(*, checks: Iterable[Mapping[str, Any]], execution: str,
                       verification: str | None = None, execution_status: str | None = None,
                       **details: Any) -> dict[str, Any]:
  check_list = list(checks)
  result = {"assessment": assess_checks(check_list, execution_status=execution_status),
            "execution": execution, "checks": check_list, **details}
  if verification is not None:
    result["verification"] = verification
  return result
