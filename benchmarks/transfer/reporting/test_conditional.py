"""Small, local attacks against partial-choice attribution. Never invoke an inference client."""

from pathlib import Path
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from trials import Evidence  # noqa:E402
import conditional  # noqa:E402


@pytest.fixture
def one():
  t = Evidence()
  d = t.read("transfer-41/joint/dev.json")
  audit = t.read("transfer-39/release/trial-dev/audit/review.json", d["audit"])
  raw = t.read("transfer-39/release/trial-dev/responses.json", d["responses"])
  k, task = next(
    (k, v) for k, v in d["tasks"].items() if any(e["status"] == "protocol" for e in v["episodes"]["direct"])
  )
  acts = {(q["role"], q["index"]): q for q in raw["requests"] if q["task"] == k}
  return task, audit["groups"]["dev"]["actions"][k], acts


@pytest.mark.parametrize("attack", ["invent", "change", "omit"])
def test_pair(one, attack):
  task, old, messages = one
  conditional.validate_task(*one)
  if attack == "invent":
    next(e for e in task["episodes"]["direct"] if e["status"] == "protocol")["attempt"] = task["controls"]["oracle"]
  elif attack == "change":
    task["bank"][task["controls"]["oracle"]]["fixed"][0] += 1
  else:
    messages.popitem()
  with pytest.raises((KeyError, ValueError)):
    conditional.validate_task(task, old, messages)
