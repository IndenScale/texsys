"""Exercise the file-only boundary with no pre-registered study, locator, title or solution."""

from __future__ import annotations
import json
from pathlib import Path
import shutil
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pipeline import build, verify, score, read_receipt, freeze, fingerprint  # noqa: E402
from material import discover  # noqa: E402
from sensing import extract  # noqa: E402


def raw(d):
  return json.dumps(d, separators=(",", ":")).encode()


def grid(order=None):
  p = order or [[0, 0], [0, 1], [1, 0], [1, 1], [1, 2]]
  return {
    "keyboard_name": "independent",
    "matrix_size": {"rows": 2, "cols": 3},
    "layouts": {"LAYOUT": {"layout": [dict(matrix=k) for k in p]}},
  }


def pool():
  return dict(
    number_of_nodes="8",
    accelerators_per_node=4,
    host_processors_per_node=2,
    host_processor_model_name="CPU 1211",
    accelerator_model_name="GPU543",
    submitter="testing",
    system_name="public system",
    status="available",
    division="closed",
    system_type="datacenter",
  )


def via():
  return dict(
    name="logical",
    vendorId="0x0123",
    productId="0x000F",
    matrix={"rows": 2, "cols": 3},
    layouts={"keymap": [["0,0", "0,1"], ["1,0", "1,1", "1,2"]]},
  )


def sample(out):
  folder = out / "materials"
  folder.mkdir()
  (folder / "text.bin").write_bytes(raw(grid()))
  (folder / "vendor.py").write_bytes(raw(via()))
  (folder / "a").write_bytes(raw(pool()))
  (folder / "unknown.json").write_text("not a recognized medium")
  return folder


def test_dispatch():
  assert extract(raw(grid())).facts["matrix"]["sites"] == extract(raw(via())).facts["matrix"]["sites"]
  assert extract(raw(pool())).facts["compute_pool"]["nodes"] == 8
  assert extract(raw(dict(pool(), status="Available on-premise"))).medium == "training"
  assert extract(raw(dict(pool(), division="legacy"))).issues == ["outside_division"]
  assert extract(raw(dict(pool(), number_of_nodes="1"))).issues == ["no_multi_node_problem"]
  assert extract(raw(dict(pool(), total_gpus=321))).stage == "quarantine"
  assert extract(raw(dict(grid(), **pool()))).stage == "quarantine"
  assert extract(raw(dict(via(), vendorId="false"))).stage == "unsupported"
  assert extract(raw(grid()), b":::SYSJSON {}\n").stage == "quarantine"
  assert extract(raw(pool()), b":::SYSJSON invalid\n").stage == "quarantine"
  assert extract(raw(pool()), b"This log has no observation").issues == ["no_observation"]
  assert extract(b'{"number_of_nodes":2,"number_of_nodes":42}').stage == "quarantine"
  assert extract(b"").issues == ["empty_source"]
  assert extract(b"{").issues == ["malformed_json"]
  assert extract(raw({"status": "pass", "plan": [1, 2]})).medium == "unrecognized"
  assert extract(raw({"layouts": {}})).medium == "unrecognized"
  assert (
    extract(
      b'example: matrix { compatible = "zmk,matrix-transform"; rows = <2>; columns = <2>; map = <RC(0,0) RC(0,1) RC(1,1)>; };'
    ).medium
    == "zmk"
  )


@pytest.mark.parametrize("v", [[True, 0], [-1, 1], [0, 3], [128, 2], [0, 0], [1, 0, 2], [0.5, 1], "0,1", None])
def test_overlap_and_bounds(v):
  assert not extract(raw(grid([[0, 0], [0, 1], [1, 0], v]))).facts


def test_ambiguities():
  assert extract(raw(dict(grid(), matrix_pins={"rows": ["A"], "cols": ["C"]}))).stage == "quarantine"
  assert extract(raw(dict(grid(), matrix_pins={"direct": [["A", "B", None], ["C", "D", None]]}))).issues == [
    "direct_contact_missing_pin"
  ]
  x = grid()
  x["layouts"]["LAYOUT_split"] = {"layout": [{"matrix": [0, 1]}]}
  y = dict(x, layouts=dict(reversed(list(x["layouts"].items()))))
  assert extract(raw(x)).facts == extract(raw(y)).facts


def test_output_independence(tmp_path):
  src = sample(tmp_path)
  out = tmp_path / "run"
  (src / "copy.xml").write_bytes(raw(via()))
  ans = build(src, out)
  assert (ans["documents"], ans["materials"], ans["eligible"]) == (5, 4, 3)
  assert ans["variants"] > ans["classes"] >= 2
  release = read_receipt(out, ans["content"])
  inventory = json.loads((release / "inputs.json").read_text())["entries"]
  assert inventory["vendor.py"]["subject"] == inventory["copy.xml"]["subject"]
  key = inventory["text.bin"]["subject"] + "/fixture"
  target = release / "compiled" / key
  for name, status in [
    ("reference", "pass"),
    ("initial", "fail"),
    ("alternative", "pass"),
    ("missing", "indeterminate"),
  ]:
    verdict = score(src, out, ans["content"], key, target / (name + ".json"))
    assert verdict["status"] == status
    assert verdict["reward"] == int(status == "pass")
    if status != "pass":
      assert not verdict.get("quality")
  bad = tmp_path / "bad.json"
  bad.write_text("[]")
  assert score(src, out, ans["content"], key, bad)["status"] == "error"
  with pytest.raises(ValueError):
    score(src, out, ans["content"], "../unexpected", bad)
  assert verify(src, out, ans["content"])["content"] == ans["content"]
  with pytest.raises(ValueError):
    build(src, out)
  with pytest.raises(ValueError):
    build(src, src / "extra")
  with pytest.raises(ValueError):
    build(src, tmp_path / "revision", require_engine="wrong")
  assert not (tmp_path / "revision").exists()


def test_cache_and_recompute(tmp_path):
  src = sample(tmp_path)
  old = tmp_path / "old"
  moved = tmp_path / "moved"
  new = tmp_path / "new"
  stamp = build(src, old, package=False)
  assert stamp["engine"] == fingerprint(freeze())
  (src / "text.bin").rename(src / "new_label.zz")
  replay = build(src, moved, package=False, previous=(old, stamp["content"]))
  assert replay["cached"] == stamp["materials"] and replay["content"] != stamp["content"]
  assert (moved / "release/tasks.json").read_bytes() == (old / "release/tasks.json").read_bytes()
  (src / "new_label.zz").write_bytes(raw(grid([[0, 1], [1, 0], [1, 1]])))
  with pytest.raises(ValueError):
    verify(src, moved, replay["content"])
  fresh = build(src, new, package=False, previous=(old, stamp["content"]))
  assert fresh["cached"] == stamp["materials"] - 1
  assert (new / "release/tasks.json").read_bytes() != (old / "release/tasks.json").read_bytes()
  assert verify(src, new, fresh["content"])["content"] == fresh["content"]
  extra = old / "release/extra"
  extra.write_text("pass")
  with pytest.raises(ValueError):
    build(src, tmp_path / "untrusted", previous=(old, stamp["content"]))
  extra.unlink()
  receipt = json.loads((old / "receipt.json").read_text())
  receipt.update(content="sha256:" + "f" * 64)
  (old / "receipt.json").write_bytes(raw(receipt))
  with pytest.raises(ValueError):
    read_receipt(old, stamp["content"])


def test_non_executable(tmp_path):
  src = sample(tmp_path)
  probe = tmp_path / "launched"
  (src / "__init__.py").write_text(f"from pathlib import Path\nPath({str(probe)!r}).touch()\n")
  (src / "bash.sh").write_text(f"touch {probe}")
  (src / "bash.sh").chmod(0o755)
  (src / "a.observation").write_bytes(b":::SYSJSON bad\n")
  res = build(src, tmp_path / "trial", package=False)
  assert not probe.exists()
  assert res["files"] == 7 and res["materials"] == 6 and res["eligible"] == 2
  (src / "outside").symlink_to(tmp_path)
  with pytest.raises(ValueError):
    discover(src)
  (src / "outside").unlink()
  (src / "a.observation.observation").write_text("x")
  with pytest.raises(ValueError):
    discover(src)
  shutil.rmtree(src)
  src.mkdir()
  with pytest.raises(ValueError):
    discover(src)


def test_changed_bytes(tmp_path):
  src = sample(tmp_path)
  seen, _ = discover(src)
  unit = next(u for u in seen.values() if u.source.relative == "text.bin")
  unit.source.path.write_bytes(raw(via()))
  with pytest.raises(ValueError):
    unit.source.read()


def test_scope_rows():
  from sensing import support_inventory

  def row(i, n):
    return dict(
      locator=f"table[{i}]", value=dict(scope="group" + str(i), nodes=n, packages_per_node=4, aggregate_packages=4 * n)
    )

  primary = [row(0, 10), row(1, 90)]
  structured = [dict(row(0, 10), locator="table[0]/column[2]")]
  known = [p["value"] for p in primary]
  assert support_inventory(known, structured, dict(partition=primary)) == "subset_of_named_partitions"
  assert support_inventory(known, [row(1, 10)], dict(partition=primary)) is None
  assert support_inventory(known, [row(0, 90)], dict(partition=primary)) is None
  group = [{"locator": v["locator"], "value": {"nodes": v["value"]["nodes"], "accelerators": 4}} for v in primary]
  pool = {"nodes": 100, "packages_per_node": 4, "inventory": [r["value"] for r in group]}
  assert support_inventory(pool, primary, dict(node_group=group)) == "row_membership_and_aggregate"
  assert support_inventory(pool, [row(0, 90), row(1, 10)], dict(node_group=group)) is None
  assert support_inventory(pool, [row(0, 10)], dict(node_group=group)) is None


def test_companion_cannot_silently_disappear(tmp_path):
  target = tmp_path / "details"
  target.write_bytes(raw(pool()))
  assert len(discover(target)[0]) == 1
  (tmp_path / "details.observation").write_bytes(b":::SYSJSON malformed")
  assert discover(target)[1]["files"] == 2
  result = build(target, tmp_path / "companion-run", package=False)
  assert result["eligible"] == 0
  assert not list((tmp_path / "companion-run").rglob("solution"))


def test_no_borrowed_package(tmp_path):
  src = sample(tmp_path)
  dest = tmp_path / "before"
  stamp = build(src, dest, package=True)
  profile = next(dest.glob("release/harbor/*/tasks/*/tests/contract.json"))
  profile.write_text("{}")
  with pytest.raises(ValueError):
    verify(src, dest, stamp["content"])
  with pytest.raises(ValueError):
    build(src, tmp_path / "unsafe", previous=(dest, stamp["content"]))


@pytest.mark.parametrize("bad", [b"{}", b"[]", b'{"number_of_nodes":null}', b"null"])
def test_no_empty_observations(bad):
  msg = b":::SYSJSON " + raw(pool()) + b"\n"
  for item in [
    b":::SYSJSON " + bad + b"\n",
    msg + b":::SYSJSON " + bad + b"\n",
    msg + b" :::SYSJSON " + bad + b"\n",
    msg + b":::SYSJSON\t" + bad,
  ]:
    assert extract(raw(pool()), item).stage != "facts"
  assert extract(raw(pool()), msg).support["observation"] == "exact"


def test_second_copy_cannot_discard_conflict(tmp_path):
  src = sample(tmp_path)
  old = tmp_path / "one"
  first = build(src, old, package=False)
  assert first["eligible"] == 3
  (src / "copy").write_bytes(raw(pool()))
  (src / "copy.observation").write_bytes(b":::SYSJSON " + raw(dict(pool(), number_of_nodes="88")) + b"\n")
  bad = tmp_path / "bad"
  result = build(src, bad, previous=(old, first["content"]), package=False)
  assert result["cached"] == 3
  assert result["eligible"] == 2
  assert not list((bad / "release").rglob("fabric/contract.json"))
  assert verify(src, bad, result["content"])["content"] == result["content"]
  (src / "a.observation").write_bytes(b":::SYSJSON " + raw(pool()) + b"\n")
  mixed = tmp_path / "mixed"
  third = build(src, mixed, previous=(bad, result["content"]), package=False)
  assert third["eligible"] == 2
  (src / "copy.observation").unlink()
  clear = tmp_path / "clear"
  last = build(src, clear, previous=(mixed, third["content"]), package=False)
  assert last["cached"] == 3
  assert last["eligible"] == 3
  assert verify(src, clear, last["content"])["content"] == last["content"]
  assert b"paired_evidence_available" in (clear / "release/compiled/report.json").read_bytes()
  (src / "a.observation").unlink()
  assert build(src, tmp_path / "again", previous=(clear, last["content"]), package=False)["eligible"] == 3
