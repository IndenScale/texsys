"""Force, energy, simultaneous-duty, status, evidence and adversarial controls."""

from pathlib import Path
import sys
import zipfile
from io import BytesIO
from fractions import Fraction
import pytest
import numpy as np
import openpyxl

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rig  # noqa: E402
import joint  # noqa: E402
from travel_paths import lib, Outside, source_batch  # noqa: E402
from rig import reader, stroke, kernel, proof  # noqa: E402
from joint import lots  # noqa: E402


def values(load=600):
  return [(i * 20, i * load) for i in range(201)] + [(i * 20, i * (load - 120)) for i in reversed(range(200))]


def raw(load=600, origin=0):
  series = values(load)
  fields = [
    f"MAX FORCE = {load / 5:.3f},{4 + origin:.3f}",
    f"MIN FORCE = 0.000,{origin:.3f}",
    "UNIT = gf,mm",
    "DATA COUNT = 401,",
  ]
  rows = [f"{v / 1000:.3f},{x / 1000 + origin:.3f}" for x, v in series]
  return ("\r\n".join(fields + rows) + "\r\n").encode()


def observe(data):
  return stroke.supports(stroke.convert(reader.read(data)))


def shadow(load=600):
  w = openpyxl.Workbook()
  sheet = w.active
  sheet.title = "RawData"
  sheet.append(["No.", "Force", "Unit", "Displacement", "Unit", "Judge"])
  for i, (x, f) in enumerate(values(load), 1):
    sheet.append([i, f / 1000, "gf", x / 1000, "mm", "OK"])
  out = BytesIO()
  w.save(out)
  return out.getvalue()


def test_scale_energy_and_exact_endpoints():
  signal = reader.read(raw())
  loop = stroke.convert(signal)
  assert loop.travel == 4000 and loop.meta["input_2"] == 480000000
  assert loop.meta["returned_2"] == 384480000
  assert loop.work[-1] == 95520000
  assert Fraction(*kernel.STUDY["mn_factor"]) * 1000 == Fraction(980665, 100000)
  facts = stroke.supports(loop)
  assert max(a for a, b in facts["energy"]) == 480000000
  assert facts == observe(raw(origin=-0.175)) == observe(raw(origin=4.0))
  assert reader.checksum(signal.positions, signal.forces) == joint.companion(shadow())


@pytest.mark.parametrize(
  "defect",
  [
    (b"gf,mm", b"N,mm"),
    (b"gf,mm", b"gf,m"),
    (b"401,", b"400,"),
    (b"120.000,4.000", b"120.000,3.000"),
    (b"120.000,4.000", b"119.000,4.000"),
    (b"UNIT = gf,mm", b"UNIT = gf,mm\nUNIT = gf,mm"),
    (b"0.600,0.020", b"=1,0.020"),
    (b"0.600,0.020", b"0.6001,0.020"),
    (b"0.600,0.020", b"NaN,0.020"),
  ],
)
def test_no_authority_for_ambiguous_data(defect):
  original = raw()
  assert defect[0] in original
  with pytest.raises(Outside):
    observe(original.replace(*defect, 1))


def test_irregular_conditions():
  signal = reader.read(raw())
  for x, f in (
    ([0] * 401, signal.forces),
    (signal.positions[::-1].copy(), signal.forces[::-1].copy()),
    (signal.positions, np.zeros(401, dtype=int)),
  ):
    with pytest.raises(Outside):
      stroke.convert(reader.sweep(x, f, {}))
  for field, position, value in (
    ("forces", -1, 8000),
    ("positions", 99, 1950),
    ("forces", 30, -2100),
    ("positions", 12, 7000),
  ):
    bad = reader.read(raw())
    getattr(bad, field)[position] = value
    with pytest.raises(Outside):
      stroke.convert(bad)


def test_plain_branch_support_preserves_extrema():
  rand = np.random.default_rng(114)
  for n in (5, 40, 90):
    x = rand.integers(0, 201, n)
    f = rand.integers(0, 395000, n)
    x[:2] = [0, 100]
    observed = stroke.declines(x, f)
    for a, b in ((4, 2), (13, 20), (500, 2), (5000, 1), (10**7, 3)):
      full = max(
        (int(y1) - int(y2)) * b - (int(x2) - int(x1)) * a
        for x1, y1 in zip(x, f, strict=True)
        for x2, y2 in zip(x, f, strict=True)
        if x2 - x1 >= 25
      )
      assert full == max(drop * b - dx * a for dx, drop in observed)


def test_step_limits_work_and_qualification():
  f = observe(raw())
  r = rig.recipe(f)
  kernel.validate(r)
  cert, best = proof.solve(r)
  assert cert and cert["feasible"] > 2
  for choice in [best, {"plan": [14, 14, 0, 0, 0]}, {"plan": [32, 32, 4, 2, 2]}]:
    rows, q = kernel.assess(r, choice["plan"])
    assert (q is not None) == all(row["status"] == "pass" for row in rows)
    assert proof.calculate(r, choice) == (q["value"] if q else None)
  cap = best["plan"]
  assert proof.calculate(r, dict(plan=cap + [0])) is None
  row, price = kernel.measurements(f, kernel.STUDY, [20, 20, 1, 1, 1])
  assert row[2][0] == 132000 and row[9][0] > 6 and price == 80 + 98 + 98 + 32
  assert row[6][0] == 4000 + Fraction(120000, 1300)
  assert row[7][0] == (480000000 + Fraction(120000**2, 1300)) * Fraction(196133, 20000000) / 2000
  with pytest.raises(ValueError):
    proof.prove(r, dict(cert, value=cert["value"] - 1))


def test_bad_archive_does_not_open_external_data():
  f = BytesIO()
  with zipfile.ZipFile(f, "w") as z:
    z.writestr("../a", b"JUNK")
  with pytest.raises(Outside):
    reader.read(f.getvalue())
  with pytest.raises(Outside):
    reader.read(b"PK\x03\x04junk")
  with pytest.raises(Outside):
    reader.read(shadow())


def test_conjunction_equals_the_intersection():
  f, g, h = [observe(raw(k)) for k in (520, 580, 600)]
  combo = joint.union([f, g, h])
  assert combo == joint.union([g, h, f]) == joint.union([f, g, h, h])
  certs = [proof.solve(rig.recipe(k))[0] for k in (f, g, h)]
  solution = proof.solve(rig.recipe(combo))[0]
  assert lots.common(certs, solution) == solution["feasible"]
  with pytest.raises(ValueError):
    lots.common(certs, dict(solution, masks=[]))
  with pytest.raises(Outside):
    joint.union([g])
  assert not lots.common([{"masks": ["a"]}, {"masks": ["5"]}], None)


def test_full_group_rebuild_grade_and_tamper(tmp_path):
  base = tmp_path / "series"
  holder = base / "a"
  holder.mkdir(parents=True)
  (holder / "s").write_bytes(raw())
  (holder / "other").write_bytes(raw(550))
  (holder / "check-book").write_bytes(shadow())
  out = tmp_path / "first"
  cfg = lots.build(joint, base, out)
  assert cfg["classes"] == 1
  root = lots.trusted(joint, base, out, cfg["content"])
  item = lib.load(root / "report.json")["sources"][lots.name("a")]["objects"][0]
  packet = lib.load(out / "batch/release/parts" / item["subject"] / "packet.json")
  file = tmp_path / "action"

  def score(value):
    file.write_bytes(lib.encode(value))
    return lots.score(joint, base, out, cfg["content"], item["task"], file)

  candidate = packet["choices"]["reference"]
  assert score(candidate)["status"] == "pass" and score({})["status"] == "indeterminate"
  assert score(dict(candidate, reward=1))["status"] == "fail" and score([])["status"] == "error"
  other = base / "b"
  other.mkdir()
  (other / "only").write_bytes(raw())
  (other / "again").write_bytes(raw())
  with pytest.raises(ValueError):
    score(candidate)
  second = tmp_path / "second"
  hot = lots.build(joint, base, second, reuse=(out, cfg["content"]))
  assert hot["cached"] == 1 and hot["blocked"] == {"requires_two_distinct_cycles": 1}
  assert hot["content"] == lots.build(joint, base, tmp_path / "cold")["content"]
  (holder / "check-book").write_bytes(shadow(520))
  with pytest.raises(ValueError):
    lots.trusted(joint, base, second, hot["content"])
  new = lots.build(joint, base, tmp_path / "new", reuse=(second, hot["content"]))
  assert new["cached"] == 1 and new["classes"] == 0 and new["blocked"]["companion_conflict"] == 1
  (second / "projection/report.json").write_text("null")
  with pytest.raises(ValueError):
    lots.build(joint, base, tmp_path / "corrupt", reuse=(second, hot["content"]))


def test_single_source_rejects_unit_change(tmp_path):
  src = tmp_path / "input"
  src.mkdir()
  sample = src / "source"
  sample.write_bytes(raw())
  packet = tmp_path / "out"
  rev = source_batch.build(rig, src, packet)
  assert rev["classes"] == 1
  sample.write_bytes(raw().replace(b"gf,mm", b"gf,cm"))
  with pytest.raises(ValueError):
    source_batch.trusted(rig, packet, rev["content"], src)
  update = source_batch.build(rig, src, tmp_path / "out2", reuse=(packet, rev["content"]))
  assert update["cached"] == 0 and update["decisions"] == {"indeterminate": 1}
