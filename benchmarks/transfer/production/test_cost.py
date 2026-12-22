"""Regression for extracted observations that never became verified tasks."""

from pathlib import Path
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from paired_cost import rebuild_counts  # noqa: E402


def fixture():
  blocked = dict(admission="indeterminate", stage="compiled", task=None, form=None)
  job = dict(admission="pass", stage="verified", task="work", form="feasible")
  facts = {
    key: dict(admission="pass", status="pass" if key == "c" else "indeterminate", objects=[item])
    for key, item in zip("abc", [blocked, blocked, job], strict=True)
  }
  groups = {
    k: dict(
      inputs=1, members=[k], admitted=int(k == "c"), added_designs=int(k != "b"), added_decision_classes=int(k != "b")
    )
    for k in facts
  }
  return facts, dict(groups=groups, order=list(groups))


def test_no_empty_task_or_equivalence():
  data, old = fixture()
  result, history = rebuild_counts(data, old)
  assert history["historic_nonempty_additions"] == 2 and history["verified_nonempty_additions"] == 1
  assert history["blocked_objects"] == 2 and set(history["reconciled"]) == {"a"}
  assert result["b"] == result["a"] == dict(tasks=0, classes=0)
  assert result["c"] == dict(tasks=1, classes=1)


@pytest.mark.parametrize("damage", ["omission", "forged", "false_task", "growth"])
def test_unexplained_difference_raises(damage):
  data, old = fixture()
  if damage == "omission":
    old["order"].pop()
  if damage == "forged":
    data["c"]["objects"][0]["stage"] = "solved"
  if damage == "false_task":
    data["a"]["objects"][0]["task"] = "unexpected"
  if damage == "growth":
    old["groups"]["a"]["added_designs"] = 2
  with pytest.raises(ValueError):
    rebuild_counts(data, old)
