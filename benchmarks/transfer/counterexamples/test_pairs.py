from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import replay as pairs  # noqa:E402


@pytest.mark.parametrize("case", ["time_only", "no_change_cost", "normal_only", "ignore_auxiliary", "single_end"])
def test_trace(case):
  item = pairs.read_pair(case)
  r = pairs.review(item)
  assert r["positive"]["decision"] != r["negative"]["decision"]
  assert r["negative"]["comparison"]["weakened"]
  assert r["negative"]["violations"] and r["negative"]["value"] is None


def test_drift_does_not_mask_a_different_failure():
  d = pairs.read_pair("single_end")
  d["negative"]["design"]["plan"] = []
  with pytest.raises(ValueError, match="Changed decision"):
    pairs.review(d)
  with pytest.raises(ValueError):
    pairs.review(d, rebind=True)
  d = pairs.read_pair("normal_only")
  d["profile"]["recipe"]["observed"]["stress_w"] += 1
  with pytest.raises(ValueError, match="evidence binding"):
    pairs.review(d, rebind=True)


def test_ticket_drift(monkeypatch):
  d = pairs.read_pair("single_end")
  original = d["profile"]["digest"]
  monkeypatch.setattr(pairs.qualified, "VERSION", "future/1")
  with pytest.raises(ValueError, match="Evaluator differs"):
    pairs.review(d)
  report = pairs.review(d, rebind=True)
  assert report["contract"] != original == report["archived_contract"] == d["profile"]["digest"]
  assert report["certificate"] != report["archived_certificate"]
  assert report["negative"]["decision"] != report["negative"]["archived_decision"]


def test_seal(tmp_path):
  (tmp_path / "manifest.json").write_bytes((pairs.DATA / "manifest.json").read_bytes())
  with pytest.raises(ValueError, match="Missing"):
    pairs.read_pair("single_end", tmp_path)
  (tmp_path / "single_end.json").write_bytes((pairs.DATA / "single_end.json").read_bytes() + b" ")
  with pytest.raises(ValueError, match="Untrusted"):
    pairs.read_pair("single_end", tmp_path)
  with pytest.raises(ValueError, match="Unknown"):
    pairs.read_pair("../arbitrary", tmp_path)
