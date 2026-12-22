from copy import deepcopy
from pathlib import Path
import sys
import pytest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import reissue as r  # noqa:E402


def sample():
  key = "normal_only"
  folder = r.EVIDENCE / "counterexamples"
  docs = r.ht.sealed(
    folder / "manifest.json", "sha256:6348e835894792492c9d3ab5aff46fb849d36c2b5232bbc3b9583cd135589de1"
  )
  data = r.ht.sealed(folder / (key + ".json"), docs[key])
  t = data["trace"]
  sub = dict(
    status=t["action"]["status"],
    index=t["action"]["index"],
    request=t["action"]["request"],
    response=t["action"]["response"],
    feedback=t["feedback"],
    move=data["negative"]["design"],
    authority=dict(**t["feedback"], digest=data["negative"]["decision"]),
  )
  obj = dict(
    profile=data["profile"],
    certificate=data["certificate"],
    link=dict(observation="fixed"),
    primary=["file", "location"],
  )
  return obj, sub


def migrated(before):
  b = deepcopy(before)
  lib = r.view.traced.lib.qualified
  m = r.MODELS["joint"]
  p = b["profile"]
  key = r.pin(p["source"]["seal"])
  source = dict(p["source"], origin="urn:" + key, seal=key)
  b["profile"] = lib.bind(p["recipe"], source, m.kernel)
  b["certificate"] = lib.certificate(b["profile"], b["certificate"]["proof"], m.proof)
  return b


def test_conservative_lineage():
  b, _ = sample()
  assert r.ht.binding("joint", b, b) == "identical"
  c = migrated(b)
  assert r.ht.binding("joint", b, c) == "same_primary"
  c["primary"][1] = "moved"
  assert r.ht.binding("joint", b, c) == "same_file"
  c["primary"][0] = "different"
  assert r.ht.binding("joint", b, c) == "other_material"
  for key in ("runtime", "budget", "recipe", "format"):
    x = deepcopy(c)
    x["profile"][key] = None
    assert r.ht.binding("joint", b, x) == "incompatible"
  c["link"]["observation"] = "new instruction"
  assert r.ht.binding("joint", b, c) == "incompatible"


def test_matching_actions_cannot_transport_ratings():
  b, x = sample()
  c = migrated(b)
  report = r.replay("joint", b, c, x)
  assert report["same"] and report["old"]["decision"] != report["new"]["decision"]
  assert report["old"]["merit"] != report["new"]["merit"]
  assert report["new"]["status"] == "fail" and report["new"]["value"] is None
  for k in ("feedback", "authority", "move"):
    a = deepcopy(x)
    a[k] = {}
    with pytest.raises(ValueError):
      r.replay("joint", b, c, a)


def test_missing_action_is_never_a_grade():
  b, x = sample()
  x.update(status="protocol", move=None, authority=None, feedback=dict(invalid_action="bad"))
  report = r.replay("joint", b, b, x)
  assert report["status"] == "protocol" and "new" not in report
  x["move"] = {}
  with pytest.raises(ValueError):
    r.replay("joint", b, b, x)


def test_stale_certificate():
  b, _ = sample()
  c = deepcopy(b)
  c["certificate"]["proof"] = {}
  with pytest.raises(ValueError):
    r.ht.binding("joint", b, c)
