"""Known support reactions, shape failures, mutations and a full raw-to-package reconstruction."""

from copy import deepcopy
from io import BytesIO
from itertools import permutations, combinations
from pathlib import Path
from random import Random
import sys

import ezdxf
from PIL import Image, ImageDraw
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fixture_lab as lab  # noqa: E402
from fixture_paths import Outside, encode, fingerprint  # noqa: E402
from texsys.strict_json import load  # noqa: E402
from tripod_proof import calculate, enumerate_valid  # noqa: E402
import qualified  # noqa: E402
import statics  # noqa: E402
import planar  # noqa: E402
import webs  # noqa: E402
import tripod as model  # noqa: E402


def problem():
  s = [
    [-100000, -50000, 2300],
    [100000, -50000, 2300],
    [0, 50000, 2300],
    [0, 40000, 2400],
    [0, 49000, 1000],
    [0, -49000, 2000],
  ]
  return dict(
    family="support",
    field="fixture",
    study=deepcopy(model.CONDITION),
    observed=dict(units="declared_mm", span_um=[220000, 120000], apertures=28, pitch_um=19000, sites=s),
  )


def profile(r):
  mark = "sha256:" + "1" * 64
  return qualified.bind(
    r, dict(origin="urn:" + mark, seal=mark, extractor="test", evidence=mark, facts=fingerprint(r["observed"])), model
  )


def test_exact_kinematic_support():
  r = problem()
  model.validate(r)
  t = model.bounds([p[:2] for p in r["observed"]["sites"][:3]], 0, 0, 0)
  _, low, high = t
  # The vertical line of action at the origin gives exactly 50 N, 50 N, 100 N.
  for i, (n, d, _) in enumerate(low):
    assert n * [4, 4, 2][i] == d and low[i] == high[i]
  for ids in permutations((0, 1, 2)):
    k = list(ids)
    scores, q = model.assess(r, [k])
    assert q["value"] == calculate(r, dict(plan=[k]))
    assert q["value"] > 600000 and all(a["status"] == "pass" for a in scores)
  for ids, why in (
    ([0, 1, 4], "edge_clearance_um"),
    ([0, 1, 5], "reaction_preload_n"),
    ([2, 3, 1], "stem_separation_um"),
  ):
    results, quality = model.assess(r, [ids])
    assert not quality and any(t["rule"] == why and t["status"] == "fail" for t in results)
  assert model.bounds([[-100, 0], [100, 0], [0, 1]], 0, 0, 2) is None


def test_exact_offset_boundary_and_translation():
  p = problem()
  edge = model.clearance(p["study"])
  assert edge == 1842
  for c in (edge - 1, edge, edge + 1):
    p["observed"]["sites"][2][2] = c
    doc = {"plan": [[0, 1, 2]]}
    hard = qualified.judge(profile(p), model, encode(doc))
    assert bool(hard["reward"]) == (c >= edge) == (calculate(p, doc) is not None)
  p["study"]["offset_um"] = 800
  assert not qualified.judge(profile(p), model, encode(doc))["reward"]


def test_missing_and_bad_actions(tmp_path):
  r = problem()
  p = profile(r)
  original = dict(plan=[[0, 1, 2]])
  assert qualified.judge(p, model, encode(original))["reward"] == 1
  for raw, status in [
    (None, "indeterminate"),
    (b"{}", "indeterminate"),
    (b'{"plan":[[false,1,2]]}', "fail"),
    (b'{"plan":[[0,1,2]],"reward":1}', "fail"),
    (b'{"plan":[[0,1,2]],"plan":[]}', "error"),
    (b'{"plan":[[NaN,1,2]]}', "error"),
    (b'{"plan":[[0,1,2.0]]}', "fail"),
    (b"x" * 300000, "fail"),
    (b'{"plan":[[0,1,6]]}', "fail"),
    (b'{"plan":[[-1,0,2]]}', "fail"),
    (b'{"plan":[[2,2,0]]}', "fail"),
  ]:
    trial = qualified.judge(p, model, raw)
    assert trial["status"] == status and trial["reward"] == 0 and trial["quality"] is None
  a = tmp_path / "proposal"
  a.write_bytes(encode(original))
  assert qualified.candidate(a) == encode(original)
  b = tmp_path / "other"
  b.symlink_to(a)
  assert qualified.candidate(b) is None
  (tmp_path / "alias").hardlink_to(a)
  assert qualified.candidate(a) is None
  p["recipe"]["observed"]["sites"][0][2] -= 100
  assert qualified.judge(p, model, encode(original))["status"] == "indeterminate"


def test_numeric_force_crosscheck_and_hypergraph():
  rng = Random(14782)
  p = problem()
  for _ in range(32):
    r = deepcopy(p)
    r["observed"]["sites"].extend(
      [[rng.randrange(-102000, 102000), rng.randrange(-55000, 55000), rng.randint(1000, 2600)] for _ in range(3)]
    )
    r["study"]["offset_um"] = rng.randrange(5, 230)
    choices = enumerate_valid(r)
    linear, _ = statics.linear_system(r)
    assert choices.keys() == linear.keys()
    for ids in combinations(range(9), 3):
      _, q = model.assess(r, [list(ids)])
      assert (q["value"] if q else None) == choices.get(ids)
      if q:
        assert 0 <= q["value"] - linear[ids] + 1e-7 <= 1.00001
    for key in ("feasibility", "rank", "exact"):
      assert statics.equivalent(9, choices, key) == statics.equivalent(
        9, {tuple(8 - i for i in ids): v for ids, v in choices.items()}, key
      )
  valid = {(0, 1, 2): 5, (0, 1, 3): 9, (0, 2, 3): 20}
  altered = {k: v + 1 for k, v in valid.items()}
  assert statics.equivalent(5, valid, "rank") == statics.equivalent(5, altered, "rank")
  assert statics.equivalent(5, valid, "exact") != statics.equivalent(5, altered, "exact")


def test_unseen_continuous_states_stay_inside_exact_box():
  rng = Random(718)
  r = problem()
  coords = np.array(r["observed"]["sites"])[:3, :2]
  _, lo, hi = model.bounds(coords.tolist(), *model.zone(r), 100)
  for _ in range(200):
    q = coords + np.array([rng.uniform(-100, 100) for _ in range(6)]).reshape(3, 2)
    p = [rng.uniform(-x, x) for x in model.zone(r)]
    a = np.vstack([q.T, [1, 1, 1]])
    w = np.linalg.solve(a, [*p, 1])
    assert all(lo[i][0] / lo[i][1] <= v <= hi[i][0] / hi[i][1] for i, v in enumerate(w))


def drawing(folder, *, units=4, extra=None, half=False, name="part", wide=11, high=6, shift=0.0):
  folder.mkdir(exist_ok=True)
  dxf = ezdxf.new("R2010", units=units)
  layer = dxf.modelspace()
  mm = 19.05
  w, h = mm * wide, mm * high
  pic = Image.new("L", (2400, 1600), 255)
  draw = ImageDraw.Draw(pic)

  def rect(x, y, z, t, close=True):
    points = [(x, y), (z, y), (z, t), (x, t)]
    layer.add_lwpolyline([(a + shift, b - shift) for a, b in points], close=close)
    pixels = [(240 + a * 8, 200 + b * 8) for a, b in points]
    draw.line(pixels + [pixels[0]], fill=0, width=2)

  rect(0, 0, w, h, not half)
  for i in range(wide):
    for j in range(high):
      x, y = (i + 0.5) * mm, (j + 0.5) * mm
      rect(x - 7, y - 7, x + 7, y + 7)
  if extra is not None:
    extra(layer)
  path = folder / (name + ".dxf")
  dxf.saveas(path)
  pdf = BytesIO()
  pic.save(pdf, format="PDF", resolution=150, quality=98)
  (folder / (name + ".pdf")).write_bytes(pdf.getvalue())
  return path.read_bytes()


def test_scope_and_units(tmp_path):
  native = planar.extract(drawing(tmp_path))
  shifted = planar.extract(drawing(tmp_path, shift=200))
  assert native.panels[0].units == "declared_mm"
  assert len(native.panels[0].centers) == 66
  assert np.allclose(*(p.panels[0].local(p.panels[0].centers) for p in [native, shifted]))
  assert planar.extract(drawing(tmp_path, units=1)).panels[0].units == "pitch_study_only"
  for doc in (
    drawing(tmp_path, units=0),
    drawing(tmp_path, half=True),
    drawing(tmp_path, extra=lambda m: m.add_line((0, 0, 10), (1, 1, 10))),
    drawing(tmp_path, extra=lambda m: m.add_blockref("unknown", (0, 0))),
    b"no geometry",
  ):
    with pytest.raises(Outside):
      planar.extract(doc)
  with pytest.raises(Outside):
    webs.match("field", {"a": "FIELD", "b": "field-model"}, {"a": 1, "b": 2})


def test_compiler_invalidation_and_untrusted_delivery(tmp_path):
  stock = tmp_path / "input"
  stock.mkdir()
  drawing(stock / "left")
  drawing(stock / "right", name="next", wide=9, high=7)
  out = tmp_path / "before"
  before = lab.build(stock, out)
  assert before["admission"] == {"pass": 2} and before["classes"] == 2
  root = lab.trusted(out, before["content"])
  tasks = load(root / "report.json")["tasks"]
  tag = next(k for k, v in tasks.items() if v["product"] == "left")
  job = load(root / "parts" / tasks[tag]["code"] / "packet.json")
  answer = tmp_path / "design.json"
  answer.write_bytes(encode(job["choices"]["reference"]))
  assert lab.score(stock, out, before["content"], tag, answer)["efficiency"]["rewards"]["at_bound"] == 1
  (stock / "left" / "part.pdf").write_bytes(b"%PDF-broken")
  with pytest.raises(ValueError):
    lab.score(stock, out, before["content"], tag, answer)
  delta = lab.build(stock, tmp_path / "delta", prior=(out, before["content"]))
  cold = lab.build(stock, tmp_path / "cold")
  assert delta["cached"] == 1 and delta["classes"] == 1 and delta["admission"]["indeterminate"] == 1
  assert delta["content"] == cold["content"] != before["content"]
  cert = next((root / "harbor/primary/tasks").glob("*/tests/certificate.json"))
  cert.write_text("{}")
  with pytest.raises(ValueError):
    lab.trusted(out, before["content"])
