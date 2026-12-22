"""Guard the commentary erratum, blind leakage, changed matrix readings and old aliases."""

from pathlib import Path
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dispatches as d  # noqa:E402
from trials import Evidence  # noqa:E402


def test_controls():
  t = Evidence()
  reg = t.read(d.ROOT + "register.json", d.REGISTER)
  meta = t.read(d.ROOT + "method.json", reg["method"])
  outcome = d.controls(t, meta, reg["method"])
  assert outcome == dict(n=12, prior=10, issued=3, withdrawn=7, prior_tasks=12)
  before = t.read(d.ROOT + "checks/initial/result.json", meta["initial"])
  assert [len(before[role]["groups"]["two_domains"]["tasks"]) for role in ("declared", "planes")] == [1, 0]


def test_hierarchy_and_dimensions():
  info = dict(files={"a": dict(member="a/x", sha="A"), "b": dict(member="a/b/z", sha="B")})
  source = d.mark(dict(ancestors=["A", "B"], missing=False))
  d.check_origin(info, ["a", "b"], source)
  for seq in (None, ["b", "a"]):
    with pytest.raises(ValueError):
      d.check_origin(info, seq, source)
  c = dict(relation="dimensions_only", size=[2, 6], span=[2, 5])
  item = dict(layout=dict(extent="minimum_index_span", size=[2, 5]), comparison=c, task=None)
  d.check_comparison(item)
  c["size"] = [2, 4]
  with pytest.raises(ValueError):
    d.check_comparison(item)


def test_known_forms_are_excluded():
  claim = dict(form="known", task="hello", scope="planes", metrics=dict(contract="A"))
  data = {("s", "m"): claim}
  body = dict(sources={}, excluded=["known"], forms=1, emitted=0, representatives={})
  assert d.verify_bundle(body, data, "planes", {"known"}, {}) == {"known"}
  with pytest.raises(ValueError):
    d.verify_bundle(body, data, "planes", set(), {})
  other = dict(claim, form="changed")
  with pytest.raises(ValueError):
    d.verify_bundle(body, {**data, ("s", "other"): other}, "planes", {"known"}, {})
