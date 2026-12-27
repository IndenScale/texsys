"""Attach a closed, two-port water solution to complete PFD runs.

A reported outlet station precedes any header mixing. Never substitute the
mixed header temperature just because both are at the same pressure node.
"""

from collections import defaultdict
import csv
from io import StringIO
from math import fsum, isclose, prod

from texsys.evidence import canonical_digest, canonical_json_digest

from .graph import Invalid, Network, finite, require


def _check(test, tag, reason):
  require(test, "PFD.HEAT", tag, reason)


def _near(a, b, tol=1e-7):
  return finite(a) and finite(b) and isclose(a, b, abs_tol=tol, rel_tol=1e-9)


def _thermodynamics(data, answer):
  nodes, legs = data["nodes"], data["legs"]
  values = answer["node_c"]
  results = answer["legs"]
  _check(
    answer["kind"] == "closed-water-balance"
    and not answer["capacity_exceeded"]
    and answer["input_digest"] == canonical_json_digest(data)
    and answer["engineering_acceptance"] == "indeterminate"
    and results.keys() == legs.keys()
    and values.keys() == nodes.keys(),
    "book",
    "stale, unavailable or partial water balance",
  )
  cp, rho = data["cp_kj_kg_k"], data["density_kg_m3"]
  _check(finite(cp) and cp > 0 and finite(rho) and rho > 0, "water", "properties")
  mass = defaultdict(float)
  energy = defaultdict(float)
  for tag, leg in legs.items():
    a, b = leg["from"], leg["to"]
    q = leg["flow_lpm"]
    row = results[tag]
    if q == 0:
      _check(
        row["status"] == "stagnant"
        and row["inlet_c"] is row["outlet_c"] is None
        and row["mass_kg_s"] == 0
        and leg["kind"] == "pipe"
        and not leg.get("heat_kw", 0)
        and "cooler_out_c" not in leg,
        tag,
        "stagnant",
      )
      continue
    if q < 0:
      a, b = b, a
    m = row["mass_kg_s"]
    _check(
      row["status"] == "active"
      and (a, b) == (row["inlet"], row["outlet"])
      and m > 0
      and _near(abs(q) * rho / 60000, m, 5e-6)
      and _near(row["inlet_c"], values[a]),
      tag,
      "flow or inlet",
    )
    dp = (
      nodes[b]["pressure_kpa_g"]
      - nodes[a]["pressure_kpa_g"]
      + rho * 0.00980665 * (nodes[b]["elevation_m"] - nodes[a]["elevation_m"])
    )
    _check(
      leg["dp_kpa"] >= 0 and _near(dp, leg["dp_kpa"] if leg["kind"] == "pump" else -leg["dp_kpa"], 0.0016),
      tag,
      "pressure and sense",
    )
    mechanical = leg["dp_kpa"] * m / rho
    pump = leg["kind"] == "pump"
    heat = (leg["input_kw"] - mechanical) * leg["loss_fraction_to_water"] if pump else mechanical
    load = row["external_kw"]
    _check(
      _near(row["mechanical_kw"], mechanical if pump else -mechanical)
      and _near(row["dissipation_to_water_kw"], heat, 1e-6)
      and _near(m * cp * (row["outlet_c"] - row["inlet_c"]), heat + load, 1e-6),
      tag,
      "energy",
    )
    if "cooler_out_c" in leg:
      _check(
        _near(row["outlet_c"], leg["cooler_out_c"]) and load <= 1e-8 and -load <= leg.get("capacity_kw", -load) + 1e-8,
        tag,
        "cooler duty",
      )
    else:
      _check(_near(load, leg.get("heat_kw", 0)), tag, "heat load")
    mass[a] -= m
    mass[b] += m
    energy[b] += m * cp * (row["outlet_c"] - values[b])
  _check(
    set(mass) == nodes.keys()
    and all(abs(v) < 1e-7 for v in mass.values())
    and all(abs(v) < 1e-6 for v in energy.values()),
    "water",
    "junction mixing",
  )
  for field, terms in [
    ("water_losses_kw", [r.get("dissipation_to_water_kw", 0) for r in results.values()]),
    ("load_kw", [max(0, r.get("external_kw", 0)) for r in results.values()]),
    ("removed_kw", [max(0, -r.get("external_kw", 0)) for r in results.values()]),
  ]:
    _check(_near(answer[field], fsum(terms)), "water", field)


def _inputs(data, bindings, instances):
  facts = {v: data[v] for v in ("density_kg_m3", "cp_kj_kg_k")}
  for tag, leg in data["legs"].items():
    for k in ("heat_kw", "cooler_out_c", "loss_fraction_to_water", "capacity_kw"):
      if k in leg:
        facts[tag + "." + k] = leg[k]
    if leg["kind"] == "pump":
      efficiency = instances[tag]["parameters"]["efficiency"]
      _check(
        efficiency["state"] == "known" and efficiency["unit"] == "1" and 0 < efficiency["value"] <= 1,
        tag,
        "pump efficiency",
      )
      _check(_near(leg["input_kw"], leg["dp_kpa"] * leg["flow_lpm"] / 60000 / efficiency["value"]), tag, "pump power")
  units = {
    "density_kg_m3": "kg/m3",
    "cp_kj_kg_k": "kJ/(kg.K)",
    "heat_kw": "kW",
    "cooler_out_c": "degC",
    "capacity_kw": "kW",
    "loss_fraction_to_water": "1",
  }
  _check(bindings.keys() == facts.keys(), "water", "missing SDL binding")
  for k, refs in bindings.items():
    params = [instances[n]["parameters"][field] for n, field in (x.rsplit(".", 1) for x in refs)]
    unit = units[k.rsplit(".", 1)[-1]]
    _check(
      params
      and len(set(refs)) == len(params)
      and params[0]["unit"] == unit
      and all(p["unit"] == "1" for p in params[1:])
      and (unit == "kW" or len(params) == 1)
      and all(p["state"] == "known" and finite(p["value"]) for p in params)
      and _near(prod(p["value"] for p in params), facts[k]),
      k,
      "boundary does not match SDL",
    )


def bind_balance(book, model):
  """This version requires direct, unaliased two-port equipment between header nodes."""
  try:
    bounds = book["water_balance"]
    data, result = bounds["input"], bounds["balance"]
    _check(bounds["model_digest"] == book["model_digest"] == canonical_digest(model), "water", "model changed")
    _inputs(data, bounds["properties"], model["components"][model["root"]]["instances"])
    _thermodynamics(data, result)
    legs, states = data["legs"], result["legs"]
    connections = model["components"][model["root"]]["connections"]
    pairs = [(row["from"].split(".")[0], row["to"].split(".")[0]) for row in connections]
    (sheet,) = [s for s in book["sheets"] if s["id"] == bounds["sheet"]]
    _check(
      sheet["profile"] == "PFD"
      and sheet.get("closed")
      and sheet["origin"]["medium"] == "water"
      and not sheet["origin"]["alias"],
      sheet["id"],
      "closed water PFD required",
    )
    consumed = set()
    for path in Network(book, sheet).runs:
      stream = sheet["streams"][path[1]]
      _check(
        "temperature" not in stream and "thermal_path" not in stream,
        path[1],
        "manual temperature competes with calculation",
      )
      chain = path[1:-1]
      _check(legs[chain[0]]["from"] == path[0] and legs[chain[-1]]["to"] == path[-1], path[1], "hydraulic boundaries")
      head = path[0]
      for tag in chain:
        leg = legs[tag]
        _check(
          tag not in consumed
          and leg["from"] == head
          and pairs.count((head, tag)) == 1
          and pairs.count((tag, leg["to"])) == 1
          and _near(leg["flow_lpm"] * 0.06, stream["flow"], 1e-5),
          tag,
          "hydraulic series mismatch",
        )
        _check(
          (leg["kind"] == "pump") == (book["objects"][tag]["kind"] in ("pump", "inline-pump")), tag, "equipment type"
        )
        head = leg["to"]
        consumed.add(tag)
      stream["thermal_path"] = chain
      first, last = (chain[0], chain[-1]) if stream["flow"] >= 0 else (chain[-1], chain[0])
      stream["temperature"] = (
        "停流" if stream["flow"] == 0 else f"{states[first]['inlet_c']:.3f} → {states[last]['outlet_c']:.3f}"
      )
    _check(consumed == legs.keys(), sheet["id"], "missing thermal equipment")
  except (KeyError, TypeError, IndexError, ValueError, AttributeError, ArithmeticError) as e:
    if isinstance(e, Invalid):
      raise
    raise Invalid("PFD.HEAT", "water", f"invalid water solution: {e}") from e


def balance_csv(book):
  data = book["water_balance"]
  source, answer = data["input"], data["balance"]
  buf = StringIO()
  writer = csv.writer(buf, lineterminator="\n")
  writer.writerow(
    [
      "图号",
      "流股",
      "位号",
      "名义流量 m³/h",
      "实际入口",
      "实际出口",
      "入口压力 kPa(g)",
      "出口压力 kPa(g)",
      "入口温度 °C",
      "混合前出口 °C",
      "出口节点混合后 °C",
      "外界入热 kW",
      "耗散入水 kW",
      "数值依据",
    ]
  )
  for s in book["sheets"]:
    if s["profile"] != "PFD":
      continue
    for st in sorted(s["streams"].values(), key=lambda v: v["id"]):
      for tag in st.get("thermal_path", []):
        row = answer["legs"][tag]
        cells = [""] * 9
        if row["status"] == "active":
          a, b = row["inlet"], row["outlet"]
          cells = [
            a,
            b,
            *[f"{source['nodes'][n]['pressure_kpa_g']:.3f}" for n in (a, b)],
            *[
              f"{v:.6f}"
              for v in [
                row["inlet_c"],
                row["outlet_c"],
                answer["node_c"][b],
                row["external_kw"],
                row["dissipation_to_water_kw"],
              ]
            ],
          ]
        writer.writerow([s["id"], st["id"], tag, f"{st['flow']:.6f}", *cells, "?"])
  return "\ufeff" + buf.getvalue()
