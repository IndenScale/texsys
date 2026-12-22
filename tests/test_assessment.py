"""Exercise both locked assessment providers and independently re-read issued documents."""

import csv
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from xml.etree import ElementTree as ET

import pytest

from texsys.assessment import Review, scope
from texsys.evidence import canonical_json_digest
from texsys.project import ProjectError

ROOT = Path(__file__).resolve().parents[1]
CASES = ("aidc-service", "keyboard-matrix")


def run_cli(project, *args, code=0):
  result = subprocess.run(
    ["uv", "run", "--locked", "texsys", "assess", project, "--json", *args],
    cwd=ROOT,
    capture_output=True,
    text=True,
    timeout=120,
  )
  assert result.returncode == code, (result.stderr, result.stdout[:450])
  return json.loads(result.stdout)


@pytest.mark.parametrize("name", CASES)
def test_same_source_issues_all_outputs_and_replay_does_not_trust_manifest(name, tmp_path):
  project = ROOT / "examples" / name
  bundle = tmp_path / "published"
  report = run_cli(project, "--output", bundle)
  issued = json.loads((bundle / "report.json").read_bytes())
  assert issued == {k: v for k, v in report.items() if k != "delivery"}
  assert report["eligible_for_ranking"] and report["product"]["released"] is False
  assert report["product"]["status"] == "indeterminate" and report["product"]["pending"]
  assert report["observed"] == report["required"] == len(report["checks"]) > 0
  assert report["digest"] == canonical_json_digest({k: v for k, v in issued.items() if k != "digest"})
  idx = json.loads((bundle / "objects.json").read_bytes())
  assert idx["report"] == report["digest"]
  for key in ("bom", "checks"):
    with (bundle / (key + ".csv")).open(encoding="utf-8-sig") as f:
      rows = list(csv.DictReader(f))
    assert len(rows) == len(report[key]) > 0
    for i, row in enumerate(rows):
      target = report[key][i]["target"]
      assert row["target"] == target and int(row["index"]) == i
      assert i in idx["targets"][target][key]
  shapes = {
    p.name: {n.attrib["data-target"] for n in ET.parse(p).iter() if "data-target" in n.attrib}
    for p in bundle.glob("*.svg")
  }
  for obj, refs in idx["targets"].items():
    assert sorted(refs["sheets"]) == sorted(s for s, objects in shapes.items() if obj in objects)
    for i in refs["geometry"]:
      assert obj == report["geometry"][i]["target"] and refs["sheets"]
  replay = run_cli(project, "--verify", bundle)
  assert replay == report
  # A forged file and a matching, attacker-supplied hash must not turn into a new authority.
  path = bundle / "bom.csv"
  raw = path.read_bytes() + b"\n"
  path.write_bytes(raw)
  receipt = bundle / "manifest.json"
  data = json.loads(receipt.read_bytes())
  data["files"][path.name] = {"sha256": "sha256:" + sha256(raw).hexdigest(), "bytes": len(raw)}
  receipt.write_text(json.dumps(data))
  (bundle / "extra.csv").write_text("override")
  tampered = run_cli(project, "--verify", bundle, code=3)
  assert tampered["status"] == "pass"
  assert tampered["delivery"]["status"] == "indeterminate"
  assert tampered["delivery"]["changed"] == ["bom.csv", "extra.csv", "manifest.json"]
  assert run_cli(project, "--output", bundle, code=2)["status"] == "error"
  assert path.read_bytes() == raw


@pytest.mark.parametrize("name", CASES)
def test_design_mutation_missing_or_ambiguous_submission(name, tmp_path):
  project = ROOT / "examples" / name
  output = tmp_path / "failed"
  original = project / "src/original.json"
  negative = run_cli(project, "--candidate", original, "--output", output, code=1)
  assert negative["status"] == "fail" and not negative["eligible_for_ranking"]
  assert any(item["status"] == "fail" for item in negative["checks"])
  positive = run_cli(project, "--verify", output, code=3)
  assert positive["input_digest"] != negative["input_digest"] and positive["basis"] == negative["basis"]
  assert {"report.json", "inputs/design.json", "checks.csv", "manifest.json"} <= set(positive["delivery"]["changed"])
  candidate = tmp_path / "candidate.json"
  for raw, code, status in [
    (None, 3, "indeterminate"),
    ('{"a":1,"a":2}', 2, "error"),
    ('{"result": "pass"}', 1, "fail"),
  ]:
    if raw:
      candidate.write_text(raw)
    reply = run_cli(project, "--candidate", candidate, code=code)
    assert reply["status"] == status
    assert not reply["eligible_for_ranking"] and not reply["product"]["released"]
  design = json.loads((project / "src/design.json").read_bytes())
  candidate.write_text(json.dumps(dict(reversed(list(design.items())))))
  assert run_cli(project, "--candidate", candidate)["digest"] == positive["digest"]


def test_coverage_and_uncertainty_are_independent_of_pricing():
  contract = json.loads((ROOT / "examples" / CASES[0] / "src/brief.json").read_bytes())
  expected = scope(contract)
  key = next(key for key, value in expected.items() if value["op"] == "<=")
  for value, classification in ((8, "pass"), (9, "pass"), (10, "indeterminate"), (11, "indeterminate"), (12, "fail")):
    review = Review(expected)
    review.item("free", "prototype", 1, "ea", 0)
    review.measure(*key, value, 10, uncertainty=1)
    assert review.entries[key]["status"] == classification
    with pytest.raises(ProjectError):
      review.measure(*key, 9, 10)
    result = review.finish()
    assert not result["eligible_for_ranking"] and result["observed"] == 1 < result["required"]
    assert result["status"] == ("fail" if classification == "fail" else "indeterminate")
  review = Review(expected)
  with pytest.raises(ArithmeticError):
    review.measure(*key, float("nan"), 10)
  with pytest.raises(ProjectError):
    review.measure(*key, None, 10)
