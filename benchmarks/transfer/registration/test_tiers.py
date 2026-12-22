from pathlib import Path
from copy import deepcopy
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import evidence_tiers as tiers  # noqa:E402


def test_unsupported_variant_halts_nominal_and_preserves_boundaries():
  keys = [dict(matrix=[r, c], x=c, y=r) for r in range(4) for c in range(5)]
  good = dict(layout=keys)
  metadata = dict(matrix_size=dict(rows=4, cols=5), layouts=dict(base=good, alias=good))
  r = tiers.collect(metadata, {}, [])
  assert len(r["declared"]["variants"]) == 1 and not r["paired"]
  bad = deepcopy(good)
  bad["layout"][0]["r"] = 20
  both = dict(metadata, layouts=dict(base=good, extra=bad))
  p = tiers.collect(both, {}, [])
  assert not p["declared"] and p["skipped"] == {"extra": "rotated_key"}
  q = tiers.collect(metadata, {}, ["failed"])
  assert q["declared"] == r["declared"] and q["issues"]["paired"] == "candidate_read_error"


def test_no_aggregation_of_partial_roles_or_nominal_evidence():
  configs = {
    k: dict(name=["m", k.lower()], prior=[], declared=dict(pins="direct", diode="unknown", split="enabled"))
    for k in "AaBC"
  }
  old = dict(group=dict(entries={}), joins={k: {} for k in configs})
  ledger = dict(
    A=dict(slots=dict(left="a"), issues={}),
    a=dict(slots=dict(right="b"), issues={}),
    B=dict(slots=dict(all="z"), issues={}),
    C=dict(slots=dict(left="c", right="d"), issues={}, paired=dict(compatible=True)),
  )
  data = dict(declared=dict(entries=dict(z={"task": "z"})), paired=dict(entries={k: {"task": k} for k in "abcd"}))
  result = tiers.metrics(configs, old, ledger, data)
  assert result["layers"]["registered"]["products"] == 1 and result["products"]["paired_not_declared"] == 1
  assert result["layers"]["partial"]["products"] == 1 and result["layers"]["partial"]["configurations"] == 2
  assert result["products"]["declared_only"] == 1
