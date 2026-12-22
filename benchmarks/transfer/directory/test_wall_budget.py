"""Regression for a separately identified wall-time experiment. No full board or model runs."""

import json
import sys
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import wall_budget as s  # noqa:E402


def test_equivalent_small_release_and_independent_receipts(tmp_path):
  root = tmp_path / "raw"
  for name in ("a", "b"):
    (root / name).mkdir(parents=True)
  points = [(0, 0), (0, 1), (1, 1), (1, 2), (2, 2)]
  v = dict(
    keyboard_name="net",
    matrix_size=dict(rows=3, cols=3),
    layouts={"MAP": dict(layout=[dict(matrix=p) for p in points])},
  )
  (root / "a" / "file").write_text(json.dumps(v))
  (root / "b" / "file").write_text("{}")
  cold = s.factory.build(root, tmp_path / "normal", s.before.METHOD, workers=2)
  out = tmp_path / "measured"
  trial = s.build(root, out)
  assert cold["content"] == trial["tree"] and trial["receipt"] != cold["receipt"]
  assert trial["resource_study"] == s.limits()
  verdicts = s.cohort(out, trial, ["a", "b"])
  assert verdicts["a"]["tasks"] and not verdicts["b"]["tasks"]
  with pytest.raises(ValueError):
    s.cohort(out, trial, ["a"])
  with pytest.raises(ValueError):
    s.build(root, out)


def test_only_two_linked_timeouts(tmp_path):
  shard = "guides-000"

  def store(which="timed out"):
    stamps = dict(shard=shard, method=s.file_sha(Path(s.attempts.__file__)))
    for home, turn, name, why in [
      (tmp_path, "first", "initial", "timed out"),
      (tmp_path / "retry", "second", "repeat", which),
    ]:
      log = home / "legacy" / (shard + ".error")
      log.parent.mkdir(parents=True)
      log.write_text("RuntimeError: declaration worker " + why + "\n")
      unit = stamps[turn] = dict(status="error", trace=s.file_sha(log))
      stamps[name] = s.compact(home / "prior" / (shard + ".json"), dict(run=unit))
    return s.compact(tmp_path / "retry/status" / (shard + ".json"), stamps)

  token = store()
  assert s.prerequisite(tmp_path, shard, token)["shard"] == shard
  with pytest.raises(ValueError):
    s.prerequisite(tmp_path, shard, "bad")
  (tmp_path / "legacy" / (shard + ".error")).write_text("Other interruption")
  with pytest.raises(ValueError):
    s.prerequisite(tmp_path, shard, token)
