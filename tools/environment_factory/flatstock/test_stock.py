"""Physical boundary, exact optimum, raw shape and invalidation tests for flat-stock inspection."""

from copy import deepcopy
from itertools import permutations
from pathlib import Path
from random import Random
import sys
import ezdxf
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import stock  # noqa:E402
from stock import kernel as optics, proof, batches, survey, contours, local  # noqa:E402
from texsys.strict_json import load  # noqa:E402


def trial():
  return stock.recipe(
    dict(units=4, span_um=[200000, 130000], boxes=[[-97000, -51000, -83000, -37000], [83000, 37000, 97000, 51000]])
  )


def test_axes_in_both_profile_regions():
  o = optics.STUDY
  for x, want in [(0, 0), (1, 2), (2, 3), (10000, 200), (62500, 500), (62501, 501), (100000, 650), (200000, 1050)]:
    assert optics.travel([0, 0], [x, -x], o) == proof.axis(x, o) == want
  assert optics.travel([-50000, 0], [50000, 40000], o) == 650
  g = Random(772)
  for _ in range(5000):
    x = g.randrange(700000)
    args = dict(o, accel_um_s2=g.randint(1, 5000000), speed_um_s=g.randint(1, 10**7))
    assert proof.axis(x, args) == optics.travel([0, 0], [-x, x // 2], args)


def test_robust_margin_and_no_stitching():
  r = trial()
  for offset in (-1, 0, 1):
    b = [-56500, -41500, 56500, 41500 + offset]
    data = dict(r, observed=dict(r["observed"], boxes=[b]))
    optics.validate(data)
    assert (optics.assess(data, [7])[1] is not None) == (offset <= 0)
    assert proof.inside(b, [0, 0], r["study"]) == survey.covered(b, [0, 0], r["study"]) == (offset <= 0)
  r["observed"]["boxes"] = [[-60000, -2000, 60000, 2000]]
  assert optics.assess(r, [1, 4, 7, 10, 13])[1] is None
  assert proof.solve(r) == (None, None)
  assert survey.circuit(r) is None


def test_small_optima_by_exhaustive_order():
  g = Random(191)
  successes = 0
  for _ in range(80):
    r = deepcopy(trial())
    s = r["study"]
    s["stops_um"] = g.sample(s["stops_um"], 5)
    s["capacity"] = g.randint(1, 4)
    centers = g.sample(s["stops_um"], g.randint(1, 4))
    r["observed"]["boxes"] = [[x - 5000, y - 5000, x + 5000, y + 5000] for x, y in centers]
    optics.validate(r)
    vals = []
    for n in range(1, s["capacity"] + 1):
      for ids in permutations(range(5), n):
        plan = list(ids)
        value = optics.assess(r, plan)[1]
        assert (value["value"] if value else None) == proof.calculate(r, dict(plan=plan))
        if value:
          vals.append(value["value"])
    cert, action = proof.solve(r)
    solver = survey.circuit(r)
    if not vals:
      assert not cert and not solver
    else:
      successes += 1
      assert min(vals) == cert["value"] == solver["cost"] == proof.calculate(r, action)
  assert 0 < successes < 80


def test_contract_and_missing_evidence():
  r = trial()
  for key, value in [("units", None), ("boxes", []), ("span_um", [-1, 2000]), ("boxes", [[0, 0, True, 1]])]:
    with pytest.raises(local.Outside):
      optics.validate(dict(r, observed=dict(r["observed"], **{key: value})))
  marker = "sha256:" + "0" * 64
  src = dict(
    seal=marker, origin="urn:" + marker, extractor=marker, evidence=marker, facts=local.fingerprint(r["observed"])
  )
  profile = batches.qualified.bind(r, src, optics)
  cert, selected = proof.solve(r)
  for raw, outcome in [
    (b'{"plan":[1],"plan":[2]}', "error"),
    (None, "indeterminate"),
    (b"{}", "indeterminate"),
    (b'{"plan":[false,14]}', "fail"),
    (b'{"plan":[0,14],"reward":1}', "fail"),
    (b'{"plan":[0,0]}', "fail"),
    (local.encode(selected), "pass"),
  ]:
    hard = batches.qualified.judge(profile, optics, raw)
    assert hard["status"] == outcome and not hard["product_release"]
    assert (hard["quality"] is not None) == (outcome == "pass")
  with pytest.raises(ValueError):
    proof.prove(r, dict(cert, value=1))
  broken = deepcopy(r)
  broken["study"]["capacity"] = 1
  with pytest.raises(ValueError):
    proof.prove(broken, cert)


def source(tmp_path, variation="", delta=0):
  doc = ezdxf.new("R2010", units=4)
  area = doc.modelspace()
  if variation == "unit":
    doc.header["$INSUNITS"] = 0
  if variation == "inches":
    doc.header["$INSUNITS"] = 1
  outline = [(-90, -60), (90, -60), (90, 60), (-90, 60)]
  area.add_lwpolyline(outline, close=variation != "open")
  if variation == "duplicate":
    area.add_lwpolyline(outline, close=True)
  if variation == "hidden":
    e = area.add_circle((0, 0), 3)
    e.dxf.invisible = 1
  if variation == "nested":
    area.add_circle((-65, -38), 1)
  if variation == "unused":
    area.add_line((0, 1), (0, 2))
  if variation == "zero":
    area.add_line((0, 1), (0, 1))
  if variation == "outside":
    area.add_circle((200, 0), 2)
  if variation == "depth":
    area.add_line((0, 0, 1), (2, 1, 1))
  if variation == "repeated":
    area.add_circle((0, 0), 3)
    area.add_circle((0, 0), 3)
  if variation == "note":
    area.add_text("approved")
  if variation == "insert":
    block = doc.blocks.new("plate")
    block.add_circle((0, 0), 4)
  for x in (-65, -32, 0, 32, 65):
    for y in (-38, 0, 38):
      if variation == "insert":
        area.add_blockref("plate", (x, y))
      else:
        area.add_circle((x, y), 4 + delta)
  if variation == "translated":
    for e in area:
      e.translate(101.125, -223.437, 0)
  if variation == "inches":
    for e in area:
      e.scale_uniform(1 / 25.4)
  file = tmp_path / "original.dxf"
  doc.saveas(file)
  raw = file.read_bytes()
  file.unlink()
  return raw


def test_two_reader_geometry(tmp_path, monkeypatch):
  base, record = contours.observe(source(tmp_path))
  assert len(base["boxes"]) == 15 and base["span_um"] == [180000, 120000]
  assert record["alignment"]["max_sampled_nm"] <= 50000
  for mode in ("translated", "inches", "insert"):
    value, _ = contours.observe(source(tmp_path, mode))
    assert value["span_um"] == base["span_um"] and value["boxes"] == base["boxes"]
  for mode in (
    "unit",
    "open",
    "hidden",
    "nested",
    "duplicate",
    "unused",
    "zero",
    "outside",
    "depth",
    "repeated",
    "note",
  ):
    with pytest.raises(local.Outside):
      contours.observe(source(tmp_path, mode))
  before = contours.alternative
  monkeypatch.setattr(contours, "alternative", lambda raw, scale: before(raw, scale)[:-1])
  with pytest.raises(local.Outside):
    contours.observe(source(tmp_path))


def test_batch_from_bytes_and_restart(tmp_path):
  root = tmp_path / "inputs"
  root.mkdir()
  file = root / "part.any"
  file.write_bytes(source(tmp_path))
  (root / "copy.dxf").write_bytes(file.read_bytes())
  (root / "empty").write_bytes(b"")
  out = tmp_path / "first"
  receipt = batches.build(stock, root, out)
  assert receipt["documents"] == 3 and receipt["materials"] == 2 and receipt["records"] == receipt["classes"] == 1
  seal = receipt["content"]
  home = batches.trusted(stock, out, seal)
  task = next((home / "harbor/primary/tasks").iterdir())
  candidate = task / "solution/design.json"
  assert batches.score(stock, root, out, seal, task.name, candidate)["efficiency"]["gap"] == 0
  next_run = batches.build(stock, root, tmp_path / "second", prior=(out, seal))
  assert next_run["cached"] == 2 and next_run["content"] == seal
  file.write_bytes(source(tmp_path, delta=0.1))
  with pytest.raises(ValueError):
    batches.score(stock, root, out, seal, task.name, candidate)
  altered = batches.build(stock, root, tmp_path / "changed", prior=(out, seal))
  assert altered["content"] != seal and altered["cached"] == 2 and altered["records"] == 2
  fresh = batches.build(stock, root, tmp_path / "fresh")
  assert fresh["content"] == altered["content"]
  assert load(home / "summary.json")["product_releases"] == 0
  candidate.write_text("{}")
  with pytest.raises(ValueError):
    batches.trusted(stock, out, seal)
  with pytest.raises(ValueError):
    batches.build(stock, root, tmp_path / "stale", prior=(out, seal))
