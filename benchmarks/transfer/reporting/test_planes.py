"""Small integrity regressions, with no dataset reads, model or native engine."""

from copy import deepcopy
from pathlib import Path
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import planes as p  # noqa:E402


def control():
  h = "sha256:" + "a" * 64
  return dict(
    reference=dict(ends=4, sheet=h, index=800, digest=h),
    alternative=dict(ends=5, sheet=h, index=1000, digest=h),
    normal_only=dict(status="fail", breaches=["A/after_loss_1"], delta=400, digest=h),
    single_end=dict(status="pass", breaches=[], delta=0, digest=h),
  )


def test_loss_and_quality():
  entry = dict(controls=18, metrics=dict(value=800, next=1000))
  p.confirm(entry, control(), False)
  for label, edits in [
    ("reference", dict(index=400)),
    ("normal_only", dict(status="pass")),
    ("single_end", dict(delta=50)),
    ("normal_only", dict(breaches=["A/ends"])),
    ("alternative", dict(ends=100)),
  ]:
    c = control()
    c[label].update(**edits)
    with pytest.raises(ValueError):
      p.confirm(entry, c, True)
  c = control()
  c["single_end"] = c["normal_only"]
  p.confirm(entry, c, True)
  with pytest.raises(ValueError):
    p.confirm(entry, c, False)


def test_count_repeated_templates_and_sources_once():
  rows = [
    dict(
      kind="declaration",
      task="t",
      read="pass",
      source="a",
      entity="x",
      form="z",
      view="template",
      id=["f", "m"],
      keyboard=False,
      reason=None,
      existing=False,
      shared=False,
      old_tasks=0,
    )
  ] * 2
  data = dict(a=dict(facts=dict(classes=[[[100], 9]])))
  detail = p.summarize(rows, dict(x=2), dict(a=control()), data, {"z"})
  assert detail["issued"] == 2 and detail["unique_sources"] == 1 and detail["controls"] == 18
  assert detail["novel_classes"] == detail["new_named"] == 0
  assert detail["decisions"]["normal_only"]["refused"] == 1


def test_invalidation_keeps_unrelated_contracts():
  rows = dict(a=dict(kind="declaration", task="task", source="a"), b=dict(kind="declaration", task="other", source="b"))
  links = {"set/a": dict(task="task"), "set/b": dict(task="other")}
  a = dict(links=links, read=1, shared=1, cached=1, issued=2, identity="new")
  b = dict(
    links={"set/a": dict(task="task"), "set/b": dict(status="indeterminate")},
    read=1,
    cached=1,
    issued=1,
    identity="after",
  )
  trial = dict(source="b", original="b", added=a, cold=deepcopy(a), changed=b, fresh=deepcopy(b))
  groups = dict(
    declaration=dict(chosen=[["a", "a"], ["b", "b"]], measurements=[trial]), ports=dict(chosen=[], measurements=[])
  )
  report = dict(phase="first", rows=rows)
  doc = dict(phase="first", report="pin", manual_seconds=None, groups=groups)
  assert p.cost(doc, report, "pin")["declaration"] == [trial]
  b["links"]["set/a"]["task"] = "modified"
  with pytest.raises(ValueError):
    p.cost(doc, report, "pin")
