"""Validation on generated loads. No enrolled row, actor, or model submission is used here."""

from copy import deepcopy
from fractions import Fraction
from io import BytesIO
from pathlib import Path
from random import Random
import sys

import openpyxl
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import annual_heat as a  # noqa:E402
import disputes  # noqa:E402


def row():
  return dict(
    name="plant",
    owner="Owner",
    operator="service",
    postcode="12345",
    facility_kw=2400,
    it_kw=1400,
    energy_kwh=11_000_000,
    released_kwh=9_000_000,
    reused_kwh=110_000,
    pue=1.2,
    erf=1.0,
    heat_c=27,
  )


def fixture():
  return dict(
    rows=[[low, high, p, q] for low in (18, 20) for high, p, q in [(55, 33000, 145000), (70, 42000, 125000)]],
    flows=dict(Eva=dict(rate_lh=27350, pressure_pa=40000), Con=dict(rate_lh=29070, pressure_pa=40000)),
  )


def example():
  v, bad = a.measurements(row())
  assert not bad
  return a.recipe(a.qualify(v, fixture()))


def workbook(rows, flag=None):
  book = openpyxl.Workbook()
  sheet = book.active
  sheet.append(list(a.source.FIELDS))
  for r in rows:
    sheet.append([r.get(f) for f in a.source.FIELDS.values()])
  if flag == "formula":
    sheet["M2"] = "=11000000"
  if flag == "hidden":
    sheet.row_dimensions[2].hidden = True
  if flag == "header":
    sheet["B1"] = sheet["C1"].value
  data = BytesIO()
  book.save(data)
  return data.getvalue()


def test_passive_and_drift(tmp_path):
  other = dict(row(), operator="Service ", owner="B", postcode="65432", name="other")
  last = dict(other, operator="B", owner="C")
  path = tmp_path / "source.xlsx"
  path.write_bytes(workbook([row(), other, last]))
  receipt, rows = a.source.read(path.read_bytes())
  assert receipt["info"]["numeric_variations"] == 0
  assert len({v["component"] for v in receipt["roster"].values()}) == 1
  phase = receipt["roster"]["2"]["part"]
  assert set(a.project(receipt, rows, fixture(), phase)) == {"2", "3", "4"}
  rows[3]["heat_c"] += 1
  with pytest.raises(ValueError, match="Record changed"):
    a.project(receipt, rows, fixture(), phase)
  path.write_bytes(workbook(rows.values()))
  with pytest.raises(ValueError):
    a.source.verify(path, a.fingerprint(receipt))


@pytest.mark.parametrize("defect", ["formula", "hidden", "header"])
def test_no_implicit_enrollment(defect):
  with pytest.raises(a.lib.Outside):
    a.source.read(workbook([row()], defect))


@pytest.mark.parametrize(
  ("key", "value", "code"),
  [
    ("pue", 0.93, "pue_floor"),
    ("it_kw", "n.v.", "missing_it_kw"),
    ("heat_c", 18, "source_temperature"),
    ("erf", 1.01, "reuse_ratio"),
    ("erf", 0.123, "unsupported_erf"),
    ("released_kwh", 0, "no_rejected_heat"),
    ("reused_kwh", 3_000_000, "outside_annual_balance"),
    ("energy_kwh", True, "missing_energy_kwh"),
    ("facility_kw", 1200, "facility_average"),
    ("it_kw", 900, "it_average"),
  ],
)
def test_invalid_columns(key, value, code):
  sample = row()
  sample[key] = value
  assert code in a.measurements(sample)[1]


def test_temperature_axes():
  r = example()
  a.kernel.validate(r)
  assert [p[0] for p in r["observed"]["point"]] == [20, 20, 18, 18]
  assert a.kernel.circulation(r["observed"]) == 896
  r["observed"]["point"].reverse()
  with pytest.raises(a.lib.Outside):
    a.kernel.validate(r)
  inputs = a.measurements(row())[0]
  for plant in [dict(fixture(), rows=[]), dict(fixture(), rows=fixture()["rows"] * 2)]:
    with pytest.raises(a.lib.Outside):
      a.qualify(inputs, plant)


def test_bound_and_tampering():
  r = example()
  metrics, proof, answers = a.service.solve(r)
  assert a.proof.prove(r, proof) == metrics["value"] < metrics["alternative"]
  assert metrics["value"] == a.proof.calculate(r, answers["conservation"])
  with pytest.raises(ValueError):
    a.proof.prove(r, dict(proof, value=float(proof["value"])))
  changed = deepcopy(r)
  changed["observed"]["released_kwh"] -= 1
  with pytest.raises(ValueError):
    a.proof.prove(changed, proof)
  on = a.lib.qualified
  fake = dict(seal="s", origin="urn:s", facts=a.fingerprint(r["observed"]), extractor="e", evidence="f")
  typed = on.bind(r, fake, a.kernel)
  assert on.judge(typed, a.kernel, b'{"plan":[],"plan":[]}')["status"] == "error"
  changed_profile = deepcopy(typed)
  changed_profile["recipe"] = changed
  assert on.judge(changed_profile, a.kernel, a.lib.encode(answers["reference"]))["status"] == "indeterminate"
  for k, v in answers.items():
    assert (a.proof.calculate(r, v) is not None) == (k in a.cases.ACCEPTED)
    if v is not None:
      result = on.judge(typed, a.kernel, a.lib.encode(v))
      assert (result["reward"] == 1) == (k in a.cases.ACCEPTED)


def test_infeasible_and_individual():
  r = example()
  m = a.service.formulation(r)
  hits = disputes.individual(m)
  for k, p in hits.items():
    if p:
      assert [t.code for t in m.limits if t.slack(p["plan"]) < 0] == [k]
      assert a.kernel.assess(r, p["plan"])[1] is None
  assert hits["warm"] and hits["hot"]
  r["observed"]["released_kwh"] = 1000
  assert a.service.inspected(r)[2]["value"] is None
  assert a.service.formulation(r).cheapest() == (None, None)
  assert disputes.repairs(a.service.formulation(r), a.service.ABLATED)
  with pytest.raises(a.lib.Outside):
    a.service.solve(r)


def test_integer_margins_and_costs():
  rng = Random(2800)
  r = example()
  s = r["study"]
  base = a.service.formulation(r)
  plan = a.proof.solve(r)[1]["plan"]
  for _ in range(900):
    nums = [max(0, v + rng.randint(-1, 2)) for v in plan]
    checks, rate = a.kernel.assess(r, nums)
    assert len(checks) == 13
    assert [v["status"] == "pass" for v in checks] == [row.slack(nums) >= 0 for row in base.limits]
    assert (rate is not None) == base.admits(nums)
    assert a.proof.calculate(r, dict(plan=nums)) == (rate["value"] if rate else None)
    if rate:
      assert rate["value"] == a.service.choices.dot(base.tariff, nums)
      added = sum(x * (p[2] + 896) for x, p in zip(nums[3:], r["observed"]["point"], strict=True)) * s["period_h"]
      assert Fraction(added * (2 * r["observed"]["pue_centi"] + 1), 200 * 11000000000) <= Fraction(12, 100)
