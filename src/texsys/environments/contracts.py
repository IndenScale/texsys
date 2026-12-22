"""Typed facts, reusable actions and scenario parameters. No product selector is allowed here."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

from texsys.evidence import canonical_json_digest, file_digest


class Outside(ValueError):
  """Evidence absent or outside an implemented model."""


def require(ok, why):
  if not ok:
    raise Outside(why)


def count(n, maximum=1_000_000):
  return type(n) is int and 0 < n <= maximum


def matrix(f):
  rows, cols, sites = f["rows"], f["columns"], f["sites"]
  require(
    count(rows, 128) and count(cols, 128) and isinstance(sites, list) and 3 <= len(sites) <= 512, "matrix cardinality"
  )
  require(
    all(
      isinstance(x, list) and len(x) == 2 and all(type(i) is int for i in x) and 0 <= x[0] < rows and 0 <= x[1] < cols
      for x in sites
    ),
    "matrix index",
  )
  require(len(set(map(tuple, sites))) == len(sites), "duplicate contact")
  require(f.get("layout") and f.get("variant"), "unresolved variant")
  return {k: f[k] for k in ("rows", "columns", "sites", "layout", "variant", "scan")}


def pool(f):
  n, lanes = f["nodes"], f["packages_per_node"]
  require(count(n, 100000) and count(lanes, 32) and n * lanes == f["aggregate_packages"], "node-package closure")
  require(n * lanes == f.get("reconciled_total", n * lanes), "station total")
  if f.get("inventory"):
    require(
      sum(row["nodes"] for row in f["inventory"]) == n
      and all(row["accelerators"] == lanes and count(row["nodes"]) for row in f["inventory"]),
      "heterogeneous pool",
    )
  return dict(nodes=n, packages_per_node=lanes, aggregate_packages=n * lanes)


def plant(f):
  n, spare = f["active"], f["reserve"]
  require(count(n, 12) and n >= 2 and count(spare, 1) and count(f["ups_kw"]), "working + reserve")
  rows = f["distribution"]
  require(0 < len(rows) <= 128 and all(count(row["count"]) and count(row["kw"]) for row in rows), "rack kW")
  require(
    sum(row["count"] for row in rows) <= 2048
    and count(f["it_kw"])
    and sum(row["count"] * row["kw"] for row in rows) == f["it_kw"],
    "unbalanced rack schedule",
  )
  return {k: f[k] for k in ("active", "reserve", "ups_kw", "distribution", "it_kw")}


def split(f):
  a, b = f["air_pct"], f["liquid_pct"]
  require(count(a, 99) and count(b, 99) and a + b == 100 and count(f["it_kw"]), "air and liquid partition")
  return {k: f[k] for k in ("it_kw", "air_pct", "liquid_pct")}


def bind(name, facts):
  """Validate both facts and study policy at compile and replay time. Recompute derived fields."""
  if name == "fixture":
    field = "matrix"
    obj = matrix(facts[field])
    degree = max(max(Counter(x).values()) for x in zip(*obj["sites"], strict=True))
    require(degree >= 2 and degree < len(obj["sites"]), "no trade-off between distinct test frames")
    owner = dict(frame_limit=degree + 2, exclusivity=["logical-row", "logical-column"])
  elif name == "fabric":
    field = "compute_pool"
    obj = pool(facts[field])
    owner = dict(ports=64, links_per_package=1, spine_out=1, max_pod_types=12, unit_switch=100, unit_cable=1)
  elif name == "transfer":
    field = "plant"
    obj = plant(facts[field])
    owner = dict(transfer="whole-rack", single_failure=True, combinations=obj["active"] + 2)
  elif name == "thermal":
    field = "heat_split"
    obj = split(facts[field])
    owner = dict(
      liquid_kw=[50, 100, 160],
      air_kw=[20, 45, 75],
      liquid_cost=[8, 13, 22],
      air_cost=[4, 8, 12],
      water_cp_J_kgK=4180,
      temperature_lift_K=5,
      max_units_per_bank=32,
      losses_per_bank=1,
    )
    for medium in ("liquid", "air"):
      maximum = (owner["max_units_per_bank"] - owner["losses_per_bank"]) * max(owner[medium + "_kw"]) * 1000
      demand = obj["it_kw"] * obj[medium + "_pct"] * 10
      require(maximum >= demand, f"insufficient_study_bays:{medium}:{maximum}W<{demand}W")
  else:
    raise Outside("Unknown recipe.")
  if "scope" in facts[field]:
    scope = facts[field]["scope"]
    require(isinstance(scope, str) and 1 <= len(scope) <= 160, "unidentified object scope")
    obj["scope"] = scope
  return dict(family=name, field=field, observed=obj, study=owner)


FAMILIES = {"fixture": "matrix", "fabric": "compute_pool", "transfer": "plant", "thermal": "heat_split"}
SOURCE_FILES = (
  "__init__.py",
  "status.py",
  "strict_json.py",
  "evidence.py",
  "environments/__init__.py",
  "environments/contracts.py",
  "environments/verify.py",
  "environments/diagnostics.py",
  "environments/__main__.py",
)


def implementation():
  root = Path(__file__).resolve().parents[1]
  return {k: file_digest(root / k) for k in SOURCE_FILES}


def recipes(facts):
  """Each complete, named object stands alone. A partial alternative cannot disappear into a sum."""
  for family, field in FAMILIES.items():
    if field not in facts:
      continue
    observed = facts[field]
    if isinstance(observed, list):
      require(observed and all(isinstance(x, dict) and x.get("scope") for x in observed), "unbound collection")
      require(len({x["scope"] for x in observed}) == len(observed), "duplicate object scope")
      for index, item in enumerate(observed, 1):
        yield f"{family}-{index:02}", (family, {field: item})
    else:
      yield family, (family, {field: observed})


def compile_contract(family, facts, source):
  require(all(source.get(k) for k in ("origin", "seal", "facts", "evidence", "extractor")), "unbound source")
  require(source["facts"] == canonical_json_digest(facts), "changed facts")
  name, observations = dict(recipes(facts))[family]
  payload = dict(
    format="texsys.environment/2",
    source=source,
    variant=family,
    recipe=bind(name, observations),
    runtime=canonical_json_digest(implementation()),
    budget={"bytes": 262144, "cpu": 2, "wall_s": 600, "memory_mb": 1024},
  )
  return dict(payload, digest=canonical_json_digest(payload))


def current(profile):
  expected = canonical_json_digest({k: v for k, v in profile.items() if k != "digest"})
  from texsys.environments import diagnostics

  require(expected == profile["digest"], "contract digest")
  if profile["format"] == diagnostics.FORMAT:
    return diagnostics.current(profile)
  require(profile["format"] == "texsys.environment/2", "contract format")
  require(profile["runtime"] == canonical_json_digest(implementation()), "engine changed")
  recipe = profile["recipe"]
  regenerated = bind(recipe["family"], {recipe["field"]: recipe["observed"]})
  require(canonical_json_digest(recipe) == canonical_json_digest(regenerated), "study policy drift")
  return recipe
