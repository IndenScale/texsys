"""Class duplication, denominators, interface attrition, and compact replay integrity."""

from copy import deepcopy
from pathlib import Path
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import decision_examples as cases  # noqa:E402
from decision_archive import sealed, loads  # noqa:E402
from decision_scores import unique, scoreboard, freedom  # noqa:E402
from decision_report import record, STORE  # noqa:E402

PIN = "sha256:6b307439d27c7b014d17e64ecca21df69ba46338a09307990cfed118c18d337c"


def sample():
  return loads(sealed(STORE / "examples.json", PIN).decode())


def test_reduced_counterfactuals():
  real = cases.verify(sample())
  assert real["placement-first"]["observations"]["program"] == real["placement-first"]["best"]
  assert real["placement-second"]["observations"]["program"] == "fail"
  assert real["wiring"]["observations"]["lost"] == "fail"


@pytest.mark.parametrize("key", ("score", "candidate", "bound", "observation", "missing"))
def test_changed_evidence_cannot_be_reused(key):
  payload = sample()
  first = payload["examples"]["placement-first"]
  if key == "score":
    first["scores"]["program"]["optimal"] = True
  elif key == "candidate":
    first["scores"]["axis"]["choice"]["plan"][0] += 1
  elif key == "bound":
    first["ticket"]["proof"]["value"] += 1
  elif key == "observation":
    first["profile"]["recipe"]["observed"]["frame"][0] += 1
  else:
    del payload["examples"]["ranking-2"]
  with pytest.raises(ValueError):
    cases.verify(payload)


def test_no_model_delivery_is_not_an_infeasible_design():
  rows = record("clearcut/first.json")["tasks"]
  failed = next(t for t in rows.values() if not t["traces"]["program"]["last"])
  ok = next(t for t in rows.values() if t["traces"]["program"]["final"]["optimal"])
  not_tested = deepcopy(ok)
  not_tested["traces"] = {}
  x = scoreboard([failed, ok, not_tested])
  assert x["interfaces"]["program"]["no_submission"] == 1
  assert x["interfaces"]["program"]["unmeasured"] == 1
  assert x["outcomes"]["program"]["status"] == {"pass": 1, "no_proposal": 1}
  assert x["outcomes"]["program"]["efficiency"] == 1
  assert x["outcomes"]["program_first"]["efficiency"] is None
  assert x["pairs"]["informed_to_program"]["both_pass"] == 1


def test_equivalence_before_means_and_reject_changes():
  d = record("clearcut/first.json")["tasks"]
  row = dict(key="one", **next(iter(d.values())))
  duplicate = dict(row, key="two")
  records, later = unique([row, duplicate])
  assert records == [row] and later[0]["first"] == "one"
  altered = dict(duplicate, best=row["best"] + 1)
  with pytest.raises(ValueError):
    unique([row, altered])
  assert "requires_rotation" in freedom(records, "clearcut")
