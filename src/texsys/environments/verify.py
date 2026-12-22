"""Recompute a design from untrusted data. A recipe never supplies executable code or an expected design."""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from fractions import Fraction
import math
import stat

from texsys.environments.contracts import Outside, current
from texsys.evidence import canonical_json_digest
from texsys.strict_json import loads


class Rejected(ValueError):
  pass


def need(truth, why):
  if not truth:
    raise Rejected(why)


def nonnegative(x, limit):
  return type(x) is int and 0 <= x <= limit


def rows(values, width, length, maximum):
  need(isinstance(values, list) and len(values) == length, "inventory count")
  need(
    all(isinstance(row, list) and len(row) == width and all(nonnegative(n, maximum) for n in row) for row in values),
    "invalid row",
  )


def fixture(f, o, plan, add):
  sites = f["sites"]
  need(isinstance(plan, list) and len(plan) == len(sites), "one frame per logical contact")
  need(all(nonnegative(x, o["frame_limit"] - 1) for x in plan), "frame outside owner limit")
  for axis, label in enumerate(("row", "column")):
    occupied = Counter((slot, rc[axis]) for slot, rc in zip(plan, sites, strict=True))
    for (frame, pin), quantity in sorted(occupied.items()):
      add("one_per_" + label, f"{label} {pin}", f"frame {frame}", quantity, 1, "contact")
  add("all_contacts", "matrix", "cycle", len(sites) - len(plan), 0, "missing")
  return {"frames": len(set(plan)), "contacts": len(plan)}


def fabric(f, o, plan, add):
  need(isinstance(plan, list) and 1 <= len(plan) <= o["max_pod_types"], "pod type count")
  rows(plan, 4, len(plan), 100000)
  demand = f["packages_per_node"] * o["links_per_package"]
  installed, devices, cables, spare = 0, 0, 0, []
  for idx, (repeat, n, leaves, s) in enumerate(plan):
    need(min(repeat, n, leaves, s) > 0 and max(leaves, s) <= o["ports"], "positive quantities and port limits")
    installed += n * repeat
    down = n * demand
    highest = (down + leaves - 1) // leaves
    t = f"pod {idx}"
    add("package_separation", t, "normal", demand, leaves, "ports")
    add("no_empty_leaf", t, "normal", leaves, down, "links")
    add("leaf_ports", t, "normal", highest + s, o["ports"], "ports")
    add("spine_ports", t, "normal", leaves, o["ports"], "ports")
    # All spines have identical adjacency. One lost link on each leaf per failed spine.
    add("surviving_cut", t, "spine out", highest, s - o["spine_out"], "links")
    devices += repeat * (leaves + s)
    cables += repeat * (down + leaves * s)
    spare.append(s - o["spine_out"] - highest)
  add("node_balance", "all pods", "normal", abs(installed - f["nodes"]), 0, "nodes")
  return {
    "cost_index": devices * o["unit_switch"] + cables * o["unit_cable"],
    "switches": devices,
    "cables": cables,
    "min_spare_links": min(spare),
    "nodes": installed,
  }


def transfer(f, o, plan, add):
  load = [t["kw"] for t in f["distribution"] for _ in range(t["count"])]
  n = f["active"] + f["reserve"]
  rows(plan, 2, len(load), n - 1)
  need(all(primary != backup for primary, backup in plan), "a rack needs two distinct feeds")
  peak = 0
  for lost in [None, *range(n)]:
    case = "normal" if lost is None else f"loss {lost}"
    use = [0] * n
    for kw, (primary, backup) in zip(load, plan, strict=True):
      rail = primary if primary != lost else backup
      use[rail] += kw
    add("power_balance", "plant", case, abs(sum(use) - f["it_kw"]), 0, "kW")
    for rail, p in enumerate(use):
      add("train_capacity", f"train {rail}", case, p, 0 if rail == lost else f["ups_kw"], "kW")
    peak = max(peak, max(use))
  return {"peak_kw": peak, "headroom_kw": f["ups_kw"] - peak, "states": n + 1}


def thermal(f, o, plan, add):
  rows(plan, 3, 2, o["max_units_per_bank"])
  cost = 0
  total = 0
  for name, qty in zip(("liquid", "air"), plan, strict=True):
    sizes = o[name + "_kw"]
    cost += sum(x * y for x, y in zip(o[name + "_cost"], qty, strict=True))
    capacity = sum(k * c for k, c in zip(sizes, qty, strict=True))
    total += capacity
    demand = f["it_kw"] * f[name + "_pct"] * 10
    add("bay_count", name, "normal", sum(qty), o["max_units_per_bank"], "modules")
    add("heat_duty", name, "normal", demand, capacity * 1000, "W")
    for idx, n in enumerate(qty):
      if n:
        add("heat_duty", name, f"loss {sizes[idx]} kW", demand, (capacity - sizes[idx]) * 1000, "W")
  w = f["it_kw"] * f["liquid_pct"] * 10
  return {
    "cost_index": cost,
    "nameplate_kw": total,
    "water_flow_kg_s": w / (o["water_cp_J_kgK"] * o["temperature_lift_K"]),
  }


def diagnose(f, o, plan, add):
  pairs = o["probes"]
  names = o["endpoints"]
  need(
    isinstance(plan, list) and len(plan) <= len(pairs) and all(nonnegative(i, len(pairs) - 1) for i in plan),
    "invalid probe position",
  )
  need(len(set(plan)) == len(plan), "duplicate probe")
  codes = [0] * len(names)
  for bit, probe in enumerate(plan):
    a, b = pairs[probe]
    codes[a] |= 1 << bit
    codes[b] |= 1 << bit
  seen = {0: "healthy"}
  for label, mask in zip(names, codes, strict=True):
    add("detect_loss", label, "against healthy", int(not mask), 0, "missed")
    previous = seen.get(mask)
    add(
      "isolate_loss",
      label,
      ("same as " + previous) if previous else "other endpoint faults",
      int(bool(mask) and previous is not None),
      0,
      "ambiguous",
    )
    seen.setdefault(mask, label)
  return dict(probes=len(plan), available=len(pairs), states=len(names) + 1)


VERIFIERS = {"fixture": fixture, "fabric": fabric, "transfer": transfer, "thermal": thermal, "diagnose": diagnose}


def quality(recipe, metrics):
  """A bound is a certificate of scale, not a claim that an optimal construction was found."""
  f, o = recipe["observed"], recipe["study"]
  family = recipe["family"]
  if family == "fixture":
    lower = o["frame_limit"] - 2
    key = "frames"
  elif family == "diagnose":
    # Each selected component must have at least three vertices. A connected k-vertex component
    # uses at least k-1 edges, so no set with fewer than ceil(2*V/3) probes can distinguish all states.
    lower = (2 * len(o["endpoints"]) + 2) // 3
    key = "probes"
  elif family == "fabric":
    down = f["aggregate_packages"] * o["links_per_package"]
    ports = o["ports"]
    leaves = math.ceil(down / ((ports - o["spine_out"]) // 2))
    uplinks = down + leaves * o["spine_out"]
    lower = (leaves + math.ceil(uplinks / ports)) * o["unit_switch"] + (down + uplinks) * o["unit_cable"]
    key = "cost_index"
  elif family == "transfer":
    unit = math.gcd(*(v["kw"] for v in f["distribution"]))
    lower = unit * math.ceil(f["it_kw"] / (unit * f["active"]))
    key = "peak_kw"
  elif family == "thermal":
    lower = 0
    key = "cost_index"
    for branch in ("liquid", "air"):
      cost = o[branch + "_cost"]
      size = o[branch + "_kw"]
      demand = Fraction(f["it_kw"] * f[branch + "_pct"], 100)
      lower += min(cost) + math.ceil(demand * min(Fraction(x, y) for x, y in zip(cost, size, strict=True)))
  else:
    raise Outside("no quality bound")
  actual = metrics[key]
  if not 0 < lower <= actual:
    raise Outside("objective bound violated")
  return dict(metric=key, value=actual, lower_bound=lower, ratio=round(lower / actual, 8))


def evaluate(profile, raw):
  out = {
    "format": "texsys.environment.score/1",
    "contract": profile.get("digest") if isinstance(profile, dict) else None,
    "candidate": None,
    "metrics": {},
    "quality": None,
    "checks": [],
    "product_release": False,
    "issue": None,
    "reward": 0,
  }

  def add(rule, target, case, value, limit, unit):
    out["checks"].append(
      dict(
        rule=rule,
        target=target,
        case=case,
        value=value,
        op="<=",
        limit=limit,
        unit=unit,
        margin=limit - value,
        status="pass" if value <= limit else "fail",
      )
    )

  try:
    r = current(profile)
    if raw is None or not raw.strip():
      raise Outside("no submission")
    need(len(raw) <= profile["budget"]["bytes"], "size budget")
    data = loads(raw.decode("utf-8"))
    if not isinstance(data, dict):
      raise ValueError("expected object")
    out["candidate"] = canonical_json_digest(data)
    need(set(data) <= {"plan"}, "unexpected submission fields")
    if "plan" not in data or data["plan"] is None:
      raise Outside("missing plan")
    metrics = VERIFIERS[r["family"]](r["observed"], r["study"], data["plan"], add)
    if not out["checks"]:
      raise Outside("no observations")
    out["status"] = "pass" if all(c["status"] == "pass" for c in out["checks"]) else "fail"
    if out["status"] == "pass":
      out.update(reward=1, metrics=metrics, quality=quality(r, metrics))
  except Outside as exc:
    out.update(status="indeterminate", issue=str(exc)[:200])
  except Rejected as exc:
    out.update(status="fail", issue=str(exc)[:200])
  except (KeyError, TypeError, ValueError, AttributeError, OverflowError, IndexError, RecursionError) as exc:
    out.update(status="error", issue=str(exc)[:200])
  out["digest"] = canonical_json_digest(out)
  return out


def from_file(profile, path: Path):
  try:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
      return evaluate(profile, None)
    with path.open("rb") as stream:
      return evaluate(profile, stream.read(profile["budget"]["bytes"] + 1))
  except OSError:
    return evaluate(profile, None)
