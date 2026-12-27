"""Independent first-law and mixing examples, including bypass reversal and loss of cooling."""

from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys

import pytest

from texsys_datacenter.water_balance import evaluate_balance


def leg(a, b, q, dp, kind="pipe", **attributes):
  return {"from": a, "to": b, "flow_lpm": q * 60, "dp_kpa": dp, "kind": kind, **attributes}


def case():
  # 4 kg/s through the cooler, 3 through the load, 1 through a bypass.
  return dict(
    schema_version=1,
    density_kg_m3=1000,
    cp_kj_kg_k=4,
    nodes={key: dict(pressure_kpa_g=p, elevation_m=0) for key, p in zip("abcd", [100, 200, 120, 180], strict=True)},
    legs=dict(
      pump=leg("a", "b", 4, 100, "pump", input_kw=0.6, loss_fraction_to_water=0.25),
      sink=leg("b", "c", 4, 80, cooler_out_c=10),
      bypass=leg("c", "a", 1, 20),
      booster=leg("c", "d", 3, 60, "pump", input_kw=0.2, loss_fraction_to_water=1),
      load=leg("d", "a", 3, 80, heat_kw=36),
    ),
  )


def test_closed_circuit_mass_and_energy_and_header_mixing():
  data = case()
  original = deepcopy(data)
  s = evaluate_balance(data)
  assert data == original
  assert s["node_c"]["c"] == pytest.approx(10)
  assert s["water_losses_kw"] == pytest.approx(0.4 + 0.18 + 0.05 + 0.02)
  assert s["legs"]["pump"]["to_ambient_kw"] == pytest.approx(0.15)
  assert s["removed_kw"] == pytest.approx(36.65)
  assert s["node_c"]["a"] == pytest.approx(10 + (36 + 0.2 + 0.08) / 16)
  assert s["node_c"]["b"] == pytest.approx(s["node_c"]["a"] + 0.05 / 16)
  assert s["legs"]["bypass"]["outlet_c"] == pytest.approx(10 + 0.02 / 4)
  assert abs(s["mechanical_residual_kw"]) + abs(s["thermal_residual_kw"]) < 1e-10
  data["legs"]["sink"]["capacity_kw"] = 36.4
  s = evaluate_balance(data)
  assert s["capacity_exceeded"] == ["sink"]
  assert s["legs"]["sink"]["capacity_margin_kw"] == pytest.approx(-0.25)


def test_reverse_branch_needs_a_mixed_supply_and_can_be_declared_either_way():
  d = case()
  d["nodes"]["c"]["pressure_kpa_g"] = 80
  d["legs"].update(
    bypass=leg("c", "a", -1, 20),
    sink=leg("b", "c", 4, 120, cooler_out_c=10),
    booster=leg("c", "d", 5, 100, "pump", input_kw=0.6, loss_fraction_to_water=0.5),
    load=leg("d", "a", 5, 80, heat_kw=36),
  )
  r = evaluate_balance(d)
  assert r["legs"]["bypass"]["inlet"] == "a"
  assert r["node_c"]["c"] == pytest.approx((4 * 10 + r["node_c"]["a"] + 0.02 / 4) / 5)
  assert r["node_c"]["c"] > 10
  assert r["removed_kw"] == pytest.approx(37)
  d["legs"]["bypass"] = leg("a", "c", 1, 20)
  assert evaluate_balance(d)["node_c"] == r["node_c"]


def test_two_coolers_gravity_roundoff_and_stagnant_branch():
  d = case()
  d["nodes"]["b"].update(elevation_m=4, pressure_kpa_g=200 - 4 * 9.80665)
  d["legs"]["sink"]["flow_lpm"] = 120
  d["legs"]["second"] = leg("b", "c", 2, 80, cooler_out_c=11)
  d["legs"]["load"]["flow_lpm"] += 0.00002
  d["legs"]["cold"] = leg("c", "a", 0, 20)
  r = evaluate_balance(d)
  assert r["legs"]["cold"]["outlet_c"] is None
  assert r["node_c"]["c"] == pytest.approx(10.5)
  assert 0 < r["peak_raw_mass_residual_kg_s"] < 1e-6
  assert r["removed_kw"] == pytest.approx(36.65)


@pytest.mark.parametrize(
  ("leg_id", "kwargs"),
  [
    ("pump", {"input_kw": 0.1}),
    ("pump", {"loss_fraction_to_water": 1.001}),
    ("pump", {"flow_lpm": -240}),
    ("load", {"heat_kw": -1}),
    ("load", {"heat_kw": True}),
    ("load", {"flow_lpm": 0}),
    ("load", {"flow_lpm": 181}),
    ("load", {"from": "zz"}),
    ("load", {"capacity_kw": 300}),
    ("sink", {"cooler_out_c": -274}),
    ("sink", {"heat_kw": 0}),
    ("sink", {"dp_kpa": 15}),
    ("sink", {"flow_lpm": float("inf")}),
    ("bypass", {"flow_lpm": -60}),
    ("bypass", {"k_minor": 4}),
  ],
)
def test_reject_invalid_boundaries(leg_id, kwargs):
  d = case()
  d["legs"][leg_id].update(kwargs)
  with pytest.raises(ValueError):
    evaluate_balance(d)


def test_no_temperature_anchor_even_on_one_isolated_ring():
  d = case()
  d["nodes"].update({"u": dict(pressure_kpa_g=0, elevation_m=0), "v": dict(pressure_kpa_g=0, elevation_m=0)})
  d["legs"].update(x=leg("u", "v", 0.1, 0), y=leg("v", "u", 0.1, 0))
  with pytest.raises(ValueError, match="unanchored"):
    evaluate_balance(d)


def test_target_rebuilds_on_load_change_and_limited_capacity(tmp_path):
  root = Path(__file__).resolve().parents[1]
  (tmp_path / "src").mkdir()
  (tmp_path / "assets").mkdir()
  (tmp_path / "texsys.toml").write_text(f"""schema_version = 1
[project]
name = "water-heat"
[layout]
source = "src"
assets = "assets"
build = "build"
[build]
default_targets = ["thermal"]
[build.targets.thermal]
using = "datacenter:water-balance"
scope = {{source="assets/input.json"}}
output = "build/network/water-balance.json"
[dependencies]
datacenter = {{path="{root}/packages/datacenter",version="0.1.0"}}
""")
  data = case()

  def call(command):
    (tmp_path / "assets/input.json").write_text(json.dumps(data))
    return subprocess.run(
      [sys.executable, "-m", "texsys", command, "-p", str(tmp_path)], text=True, capture_output=True
    )

  assert call("lock").returncode == 0

  def output():
    result = call("build")
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads((tmp_path / "build/network/water-balance.json").read_text())

  s0 = output()
  data["legs"]["load"]["heat_kw"] += 12
  s1 = output()
  assert s1["input_digest"] != s0["input_digest"]
  assert s1["removed_kw"] - s0["removed_kw"] == pytest.approx(12)
  data["legs"]["sink"]["capacity_kw"] = 48
  assert call("build").returncode != 0


def build_pfd():
  from texsys.evidence import canonical_digest

  data = case()

  def known(value, unit="1"):
    return dict(state="known", value=value, unit=unit)

  instances = {
    "a": dict(parameters=dict(cp=known(4, "kJ/(kg.K)"), rho=known(1000, "kg/m3"))),
    "pump": dict(parameters=dict(efficiency=known(0.4 / 0.6), fraction=known(0.25))),
    "booster": dict(parameters=dict(efficiency=known(0.9), fraction=known(1))),
    "sink": dict(parameters=dict(out=known(10, "degC"))),
    "load": dict(parameters=dict(power=known(40, "kW"), fraction=known(0.9))),
  }
  connections = []
  for name, part in data["legs"].items():
    connections.extend(
      [
        {"from": part["from"] + ".water", "to": name + ".inlet"},
        {"from": name + ".outlet", "to": part["to"] + ".water"},
      ]
    )
  model = dict(root="circuit", components=dict(circuit=dict(instances=instances, connections=connections)))
  binding = dict(
    input=data,
    balance=evaluate_balance(data),
    model_digest=canonical_digest(model),
    sheet="PFD-01",
    properties={
      "density_kg_m3": ["a.rho"],
      "cp_kj_kg_k": ["a.cp"],
      "pump.loss_fraction_to_water": ["pump.fraction"],
      "booster.loss_fraction_to_water": ["booster.fraction"],
      "sink.cooler_out_c": ["sink.out"],
      "load.heat_kw": ["load.power", "load.fraction"],
    },
  )
  streams = {
    k: dict(id="W" + str(i), flow=data["legs"][k]["flow_lpm"] * 0.06)
    for i, k in enumerate(["pump", "booster", "bypass"])
  }
  sheet = dict(
    id="PFD-01",
    profile="PFD",
    closed=True,
    origin=dict(medium="water", alias={}),
    streams=streams,
    links=[
      ["a", "pump", "CHWR"],
      ["pump", "sink", "CHWR"],
      ["sink", "c", "CHWS"],
      ["c", "bypass", "BP"],
      ["bypass", "a", "BP"],
      ["c", "booster", "CHWS"],
      ["booster", "load", "CHWS"],
      ["load", "a", "CHWR"],
    ],
  )
  kinds = dict(a="header", c="header", pump="pump", sink="evaporator", booster="pump", load="coil", bypass="bypass")
  return dict(
    model_digest=binding["model_digest"],
    objects={k: dict(kind=v) for k, v in kinds.items()},
    water_balance=binding,
    sheets=[sheet],
  ), model


def test_pfd_uses_upstream_and_pre_mix_temperatures():
  import csv
  import io
  from texsys_plant_drafting.thermal_projection import balance_csv, bind_balance

  book, model = build_pfd()
  bind_balance(book, model)
  rows = list(csv.DictReader(io.StringIO(balance_csv(book)[1:])))
  assert {r["位号"] for r in rows} == set(case()["legs"])
  result = book["water_balance"]["balance"]
  before = result["legs"]["load"]["outlet_c"]
  after = result["node_c"]["a"]
  assert before > after
  row = next(r for r in rows if r["位号"] == "load")
  assert row["混合前出口 °C"] == f"{before:.6f}"
  assert row["出口节点混合后 °C"] == f"{after:.6f}"
  assert book["sheets"][0]["streams"]["booster"]["temperature"] == f"10.000 → {before:.3f}"


@pytest.mark.parametrize(
  "failure",
  [
    "pressure",
    "load",
    "pre-mix",
    "unit",
    "incidence",
    "digest",
    "overload",
    "stale",
    "manual",
    "flow",
    "wrong-station",
  ],
)
def test_hydraulic_and_thermal_bindings_fail_closed(failure):
  from texsys_plant_drafting.thermal_projection import bind_balance
  from texsys_plant_drafting.graph import Invalid

  book, model = build_pfd()
  circuit = model["components"]["circuit"]
  result = book["water_balance"]["balance"]
  if failure == "pressure":
    from texsys.evidence import canonical_json_digest

    book["water_balance"]["input"]["nodes"]["a"]["pressure_kpa_g"] += 1
    result["input_digest"] = canonical_json_digest(book["water_balance"]["input"])
  if failure == "load":
    circuit["instances"]["load"]["parameters"]["power"]["value"] += 1
  if failure == "pre-mix":
    result["legs"]["load"]["outlet_c"] = result["node_c"]["a"]
  if failure == "unit":
    circuit["instances"]["sink"]["parameters"]["out"]["unit"] = "K"
  if failure == "incidence":
    circuit["connections"][0]["from"] = "c.water"
  if failure == "digest":
    book["model_digest"] = "other"
  if failure == "overload":
    result["capacity_exceeded"] = ["sink"]
  if failure == "stale":
    result["water_losses_kw"] += 1
  if failure == "manual":
    book["sheets"][0]["streams"]["pump"]["temperature"] = "12.00"
  if failure == "flow":
    book["sheets"][0]["streams"]["pump"]["flow"] += 1
    book["sheets"][0]["streams"]["booster"]["flow"] += 1
  if failure == "wrong-station":
    result["legs"]["load"]["outlet"] = "b"
  with pytest.raises(Invalid, match="PFD.HEAT"):
    bind_balance(book, model)
