"""Metric units, conservative clocks, quantity invalidation, energy and finite coverage controls."""

from __future__ import annotations
from datetime import datetime, timedelta
from pathlib import Path
from random import Random
import sys
import io
import zipfile

import pytest
import openpyxl
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import periodic as driver  # noqa: E402
import single  # noqa: E402
import separation  # noqa: E402
import robust_set as robust  # noqa: E402
import native_time as grid  # noqa: E402

local = driver.local
Outside = local.Outside
start = datetime(2020, 1, 1)


def data(n=36, name="Heat load [W]", v="100", minutes=10):
  return ("Time," + name + "\n" + "".join(f"{start + timedelta(minutes=i * minutes)},{v}\n" for i in range(n))).encode()


def test_precision_regression():
  raw = data(v="100.0000000000000000000000000001")
  prior, _ = driver.envelope.observe(raw)
  current, _ = driver.observe(raw)
  plan = [7, 0] + [0] * 6
  assert prior["scenarios"] == [[100] * 36]
  assert current["scenarios"] == [[101] * 36]
  assert driver.proof.calculate(driver.recipe(prior), dict(plan=plan))
  assert driver.proof.calculate(driver.recipe(current), dict(plan=plan)) is None


def test_sheet_sees_missing_and_compares_totals():
  wb = openpyxl.Workbook()
  tab = wb.active
  tab.append(["Time", "X Waste Heat", "Total Waste Heat", "Y Waste Heat"])
  tab.append(["Timestamp", "(kW)", "(W)", "(MW)"])
  for i in range(36):
    tab.append([start + timedelta(minutes=10 * i), 0.1, 300, 0.0002])
  out = io.BytesIO()
  wb.save(out)
  facts, record = driver.observe(out.getvalue())
  assert facts["scenarios"] == [[300] * 36]
  assert record["prior"]["balance"][0]["compared"] == 36
  tab["D25"] = None
  out = io.BytesIO()
  wb.save(out)
  with pytest.raises(Outside, match="missing_constituent"):
    driver.observe(out.getvalue())


def test_opaque_archive_and_macros():
  for name in ["vbaProject.bin", "../data.xml", "xl/externalLinks/u.xml"]:
    content = io.BytesIO()
    with zipfile.ZipFile(content, "w") as z:
      z.writestr("[Content_Types].xml", "a")
      z.writestr("xl/workbook.xml", "a")
      z.writestr(name, "b")
    with pytest.raises(Outside):
      driver.observe(content.getvalue())


def test_clock_uncertainty():
  for d in (".100", ".999"):
    assert grid.lattice([f"{start + timedelta(minutes=i)}{d}" for i in range(60)])[3]["missing"] == 0
  with pytest.raises(Outside, match="off_grid"):
    grid.lattice([start + timedelta(minutes=i, seconds=2) for i in range(60)])
  with pytest.raises(Outside, match="ambiguous"):
    grid.clocks(["01/02/2016 13:04", "02/01/2016 00:00"])
  with pytest.raises(Outside, match="time_reversal"):
    grid.lattice([start - timedelta(minutes=i) for i in range(60)])
  assert grid.clocks(["01/20/16 00:00"])[1] == "mdy"
  assert grid.clocks(["24/12/2021 01:04"])[1] == "dmy"


def test_no_fill_or_false_power():
  rows = data().splitlines(keepends=True)
  broken = rows[0:8] + rows[9:]
  doubled = rows[0:9] + [rows[8].replace(b",100", b",998")] + rows[9:]
  for raw in (
    data(name="Heat load [mW]"),
    data(name="Heat load [MWh]"),
    data(name="Time"),
    data(name="Air temperature [W]"),
    data(name="Power [kWh]"),
    data(name="Heat load [W],Heat load [W]", v="100,100"),
    data(v="inf"),
    data(v="-1"),
    data(v="0"),
    data(v="NaN"),
    data(v="1e+13"),
    b"".join(broken),
    b"".join(doubled),
    data().replace(b",100", b",", 1),
    data().replace(b",100", b",=SUM(A1)", 1),
    data(35),
    data(minutes=30),
    data(name="A Wasteheat [W],B Wasteheat [W],Total Wasteheat [W]", v="10,30,39"),
  ):
    with pytest.raises(Outside):
      driver.observe(raw)


def test_dimension_and_scope():
  a, sa = driver.observe(data(v="1300"))
  b, sb = driver.observe(data(v="1.3", name="Heat load (kW)"))
  c, sc = driver.observe(data(v="1.3", name="Active power [kW]"))
  assert a == b and sa["source"] != sb["source"] and sa["facts"] == sb["facts"]
  assert c["kind"] == "electrical_load" and sc["facts"] != sa["facts"]
  n, na = driver.observe(data(name='"Q_flow,in,one [W]","Q_flow,in,two [W]"', v="100,900"))
  assert n["scenarios"] == [[900] * 36]
  assert len(na["prior"]["eligible"]) == 2


def test_separation_independent_replay():
  rng = Random(981)
  data = np.array([[rng.randrange(20, 900) for _ in range(24)] for _ in range(8)], dtype=np.int64)
  p = single.kernel.rating(int(data.max()))
  state = separation.reduce(data, 900, p, 0)
  idx = state["cases"]
  assert len(idx) == len(set(idx)) and state["rechecked"] == len(state["minimal"]) * len(data)
  sol = driver.recipe(dict(kind="incident_heat", step_s=900, scenarios=data[idx].tolist()))
  assert sol["study"]["rating_w"] == p
  metrics, cert, answers = driver.solve(sol)
  assert cert["masks"] == state["masks"] and state["passing"] == metrics["feasible"]
  selected, _ = driver.proof.feasible(sol)
  accepted = {tuple(row[1:]) for row in selected}
  for point in separation.plans().points:
    trial = list(point)
    ok = not separation.simulate(data, 900, p, trial).any()
    assert ok == (point in accepted)
    assert ok == (driver.proof.calculate(sol, dict(plan=trial)) is not None)
    assert ok == (driver.kernel.assess(sol, trial)[1] is not None)
  assert answers["reference"]["plan"] in [list(x) for x in accepted]


def test_equivalence_requires_monotonicity():
  lattice = robust.Lattice(range(3), range(3))

  def ok(i):
    return {j for j, v in enumerate(lattice.points) if v[i] >= 1}

  def oracle(d):
    return [i for i, v in enumerate(d) if not v]

  record, keep = robust.reduce_cases(lattice, 2, 0, ok, oracle)
  assert keep == {4, 5, 7, 8} and record["minimal"] == [4]
  with pytest.raises(ValueError):
    robust.reduce_cases(lattice, 2, 0, lambda _: {0, 3}, oracle)
  with pytest.raises(ValueError):
    robust.reduce_cases(lattice, 2, 0, ok, lambda _: [2])
  with pytest.raises(OverflowError):
    robust.reduce_cases(lattice, 2, 0, ok, oracle, budget=1)


def test_change_cache_and_untrusted_answer(tmp_path):
  incoming = tmp_path / "input"
  incoming.mkdir()
  for i in (200, 300):
    (incoming / str(i)).write_bytes(data(v=str(i)))
  path = tmp_path / "release"
  report = local.batches.build(driver, incoming, path)
  assert report["records"] == 2
  pin = report["content"]
  tasks = local.load(path / "release/report.json")["tasks"]
  task = next(iter(tasks))
  cand = tmp_path / "answer.json"
  pkt = local.load(path / "release/parts" / tasks[task]["source"] / "packet.json")
  local.write(cand, pkt["choices"]["reference"])
  assert local.batches.score(driver, incoming, path, pin, task, cand)["efficiency"]["rewards"]["at_bound"] == 1
  cand.write_text('{"plan":[],"plan":[8,0,0,0,0,0,0,0]}')
  assert local.batches.score(driver, incoming, path, pin, task, cand)["status"] == "error"
  (incoming / "200").write_bytes(data(v="519"))
  with pytest.raises(ValueError):
    local.batches.score(driver, incoming, path, pin, task, cand)
  result = local.batches.build(driver, incoming, tmp_path / "next", prior=(path, pin))
  assert result["cached"] == 1 and result["content"] != pin
  assert local.batches.build(driver, incoming, tmp_path / "fresh")["content"] == result["content"]
  (path / "release/report.json").write_text("{}")
  with pytest.raises(ValueError):
    local.batches.trusted(driver, path, pin)


def test_partition_isolation_and_invalidation(tmp_path, monkeypatch):
  import partition

  source = tmp_path / "input"
  source.mkdir()
  target = tmp_path / "screened"
  (source / "survey").write_bytes(b"7")
  (source / "survey.observation").write_bytes(b"1234567")
  (source / "long").write_bytes(b"123456")
  (source / "small").write_bytes(b"1234")
  monkeypatch.setitem(partition.LIMITS, "max_bytes", 4)
  rec = partition.stage(source, target)
  assert rec["counts"] == {"file_size": 2, "paired_size": 1}
  assert rec["ready"] == ["small"]
  assert (partition.verify(source, target, rec) / "small").read_bytes() == b"1234"
  (source / "long").write_bytes(b"654321")
  with pytest.raises(ValueError):
    partition.verify(source, target, rec)
  (source / "long").write_bytes(b"123456")
  (target / "data" / "small").write_bytes(b"0000")
  with pytest.raises(ValueError):
    partition.verify(source, target, rec)
  (source / "linked").symlink_to(source / "small")
  with pytest.raises(ValueError):
    partition.inventory(source)


def test_resolution_change_broken_seam_and_period():
  # A run ending at period boundary and one starting there can share a single storage budget.
  series = [190, 190, 100, 100] + [10] * 16 + [100, 100, 190, 190]
  r = driver.recipe(dict(kind="electrical_load", step_s=900, scenarios=[series]))
  assert r["study"]["rating_w"] == 50
  price = None
  for index, x in enumerate(separation.plans().points):
    rate, merit = driver.kernel.assess(r, list(x))
    if merit is not None:
      price = min(price or merit["value"], merit["value"])
      assert driver.proof.calculate(r, dict(plan=list(x))) == merit["value"]
  assert price == driver.solve(r)[0]["value"]


def test_contract_change_and_invalid_budget():
  f, _ = driver.observe(data(v="900"))
  r = driver.recipe(f)
  driver.kernel.validate(r)
  for invalid in [
    dict(r, study=dict(r["study"], rating_w=True)),
    dict(r, observed=dict(f, step_s=61)),
    dict(r, observed=dict(f, scenarios=f["scenarios"] * 2)),
    dict(r, observed=dict(f, scenarios=[[1, 2, 3]])),
    dict(r, observed=dict(f, scenarios=[[True] * 36])),
    dict(r, study=dict(r["study"], capacity_s=950)),
  ]:
    with pytest.raises(Outside):
      driver.kernel.validate(invalid)
