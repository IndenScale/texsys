"""Content dispatch, alias boundaries and cold regeneration from primary material."""

from copy import deepcopy
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import assemble as app  # noqa:E402
from assemble import read, bank, projections as project, file_sha, fingerprint  # noqa:E402


def firmware(rows=3, cols=6):
  d = [dict(matrix=[i, j], x=j, y=i) for i in range(rows) for j in range(cols)]
  return dict(
    layouts={"LAYOUT": {"layout": d}},
    matrix_pins=dict(rows=["R" + str(i) for i in range(rows)], cols=["C" + str(i) for i in range(cols)]),
  )


def measure(tmp, doc):
  x = tmp / "document.pdf"
  x.write_bytes(doc if type(doc) is bytes else json.dumps(doc).encode())
  key = file_sha(x)
  info, _ = bank.bridge.observe(("keyboard", key, x, "probe", {}))
  return info["record"]


def test_choice_no_hidden_dimensions(tmp_path):
  m = firmware()
  one = measure(tmp_path, m)
  assert one["status"] == "pass" and one["pairing"] and one["extent"] == "declared"
  del m["matrix_pins"]
  m.update(split=dict(enabled=True))
  reduced = measure(tmp_path, m)
  assert reduced["extent"] == "minimum_index_span" and not reduced["pairing"]
  alt = deepcopy(m["layouts"]["LAYOUT"])
  alt["layout"][0]["r"] = 15
  m["layouts"]["LAYOUT_ISO"] = alt
  assert measure(tmp_path, m) == dict(status="indeterminate", reason="rotated_key")


@pytest.mark.parametrize("address", [[False, 2], [3, 0], [-1, 0], [0], None, [0, 1], [1, 1.0]])
def test_no_coercion_or_repeated_address(tmp_path, address):
  m = firmware()
  m["layouts"]["LAYOUT"]["layout"][0]["matrix"] = address
  r = measure(tmp_path, m)
  assert r["status"] == "indeterminate" and "meta" not in r


def test_evidence_gaps(tmp_path):
  assert measure(tmp_path, b'{"a":null,"a":true}')["status"] == "indeterminate"
  assert measure(tmp_path, b"[]")["status"] == "indeterminate"
  doc = firmware()
  doc["matrix_pins"] = {"direct": [["NO_PIN"] * 6] * 3}
  assert measure(tmp_path, doc)["reason"] == "unassigned_direct"
  doc = firmware()
  doc["matrix_size"] = dict(rows=5, cols=6)
  assert measure(tmp_path, doc)["reason"] == "conflicting_matrix_size"
  doc = firmware()
  doc["matrix_pins"]["rows"][0] = "C0"
  assert not project.viable_bank(measure(tmp_path, doc)["meta"])
  doc = firmware()
  doc["layouts"]["LAYOUT"]["layout"][1]["x"] = 0
  assert measure(tmp_path, doc)["status"] == "indeterminate"


def test_link_only_within_group_and_invalidate_alias(tmp_path):
  a, b = tmp_path / "first", tmp_path / "second"
  a.mkdir()
  b.mkdir()
  (a / "X").write_text("(kicad_pcb")
  (b / "Y").write_text(json.dumps(firmware()))
  one, files = bank.plan(tmp_path)
  assert {n for n, k in files} == {"outline", "keyboard"}
  (b / "xyz").write_bytes((a / "X").read_bytes())
  two, requests = bank.plan(tmp_path)
  assert len(requests) == 3 and fingerprint(one) != fingerprint(two)
  assert "terminals" not in two["groups"]["first"]["read"]
  assert "terminals" in two["groups"]["second"]["read"]
  (a / "fake.txt").symlink_to(b / "Y")
  with pytest.raises(ValueError):
    bank.plan(tmp_path)


def test_contact_ambiguity_is_local(tmp_path):
  m = firmware()
  data = measure(tmp_path, m)
  obs = dict(keyboard={"source": data}, terminals={"another": dict(status="error", reason="timeout")})
  feed = project.project(dict(held={}, pairing_block=None), obs, {}, "reader")
  assert next(feed)[0] == "declared"
  with pytest.raises(StopIteration) as end:
    next(feed)
  value = end.value.value
  assert value["errors"] == ["terminals/timeout"] and "paired/candidate_read_error" in value["issues"]
  assert value["details"]["source"]["pairs"] is None


def test_input_to_score_reuse_and_corruption(tmp_path):
  raw = tmp_path / "raw"
  (raw / "set").mkdir(parents=True)
  (raw / "empty").mkdir()
  orig = raw / "set" / "image.bin"
  orig.write_text(json.dumps(firmware()))
  out = tmp_path / "one"
  first = app.build(raw, out, workers=1)
  root = out / "run"
  inventory = read(root / "index.json")
  assert inventory["groups"]["empty"]["admission"] == "indeterminate"
  scope = "declared"
  task = next(t for t in inventory["tasks"] if t.startswith(scope + "/"))
  row = inventory["tasks"][task]
  assert not inventory["product_release"]
  bundle = read(root / row["package"] / "tests/contract.json")
  assert bundle["digest"] == row["contract"]
  stamp = read(root / "scoped" / scope / "record.json")
  subject = next(iter(stamp["entries"].values()))["subject"]
  part = read(root / "scoped" / scope / "batch/release/parts" / subject / "packet.json")
  answer = tmp_path / "answer.json"
  answer.write_text(json.dumps(part["choices"]["reference"]))
  assert app.score(raw, out, first["receipt"], task, answer)["status"] == "pass"
  answer.write_text('{"reward": 1, "passed": true}')
  assert app.score(raw, out, first["receipt"], task, answer)["status"] == "fail"
  with pytest.raises(ValueError):
    app.verify(raw, out, "bogus")
  with pytest.raises(ValueError):
    app.score(raw, out, first["receipt"], task + "bad", answer)
  b = tmp_path / "two"
  two = app.build(raw, b, previous=(out, first["receipt"]), workers=1)
  assert first["content"] == two["content"] and read(b / "timing.json")["read"]["reused"] == 1
  orig.write_text(json.dumps(firmware(3, 7)))
  with pytest.raises(ValueError):
    app.verify(raw, out, first["receipt"])
  c = tmp_path / "changed"
  third = app.build(raw, c, previous=(out, first["receipt"]), workers=1)
  assert first["content"] != third["content"] and read(c / "timing.json")["read"]["reused"] == 0
  assert app.verify(raw, c, third["receipt"], workers=1, rebuild=True)["content"] == third["content"]
  extra = next((root / "bank/read/keyboard").iterdir())
  extra.write_text("{}")
  with pytest.raises(ValueError):
    app.build(raw, tmp_path / "bad", previous=(out, first["receipt"]), workers=1)
  with pytest.raises(ValueError):
    app.build(raw, tmp_path / "bad", cache=(root / "bank", file_sha(root / "bank/index.json")), workers=1)
  assert not (tmp_path / "bad").exists()
