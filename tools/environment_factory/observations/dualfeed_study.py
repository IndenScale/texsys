"""Compose two measured power roles with a common outage model and certify the complete choice space."""

from __future__ import annotations
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
import sys
import numpy as np
from ortools.sat.python import cp_model

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "scoped")]
import traced  # noqa:E402
from traced import check, require, fingerprint  # noqa:E402
import dualfeed_limit as kernel  # noqa:E402
import dualfeed_bound as proof  # noqa:E402
import nameplate  # noqa:E402

SCOPE = dict(project="dualfeed", family="dualfeed", title="UPS distribution under single-zone losses", version="34.0.0")


def sources():
  return [HERE / "dualfeed.txt", Path(nameplate.__file__), HERE / "nameplate.toml", HERE / "transfer.toml"]


def prompt(record):
  return sources()[0].read_text().strip()


def recipe(observed):
  kind = observed.get("kind")
  require(kind in ("equipment", "facility"), "Unknown electrical study")
  rule = dict(field="aidc", family=SCOPE["family"], observed=observed, study=nameplate.tables()[kind])
  kernel.validate(rule)
  return rule


def capacity(rule, ignore=""):
  t = rule["study"]
  f = rule["observed"]
  discrete = f["kind"] == "equipment"
  peak = f["stress_w"]
  slots = []
  mult = t["lagging_pf_pct"]
  for va, w, _ in t["options"]:
    if discrete:
      if peak * 100 > t["line_voltage"] * t["per_outlet_a"] * mult:
        slots.append(0)
        continue
      counts = {"watts": w // peak, "va": va * mult // (100 * peak), "outlets": t["outlets"]}
    else:
      amounts = sum(t["portions"])
      counts = {"watts": amounts * w, "va": amounts * va * mult // 100}
    slots.append(min(s for k, s in counts.items() if k != ignore))
  demands = tuple(x * (1 if discrete else peak) for x in t["portions"])
  return tuple(slots), demands


@lru_cache(maxsize=1024)
def route(rates, demand, mass, maximum, mode="all"):
  """Select units using a binary disjunction per zone. Re-route all three groups in every specified state."""
  model = cp_model.CpModel()
  n = len(rates)
  zones = []
  loads = []
  costs = []
  for z in range(3):
    counts = [model.new_int_var(0, maximum, f"z{z}_m{i}") for i in range(n)]
    on = [model.new_bool_var("") for _ in range(n)]
    model.add_exactly_one(on)
    for c, b in zip(counts, on, strict=True):
      model.add(c >= b)
      model.add(c <= maximum * b)
    zones.append(counts)
    loads.append(sum(x * y for x, y in zip(counts, rates, strict=True)))
    costs.extend(x * y for x, y in zip(counts, mass, strict=True))
  for loss in [-1] if mode == "healthy" else [-1, 0, 1, 2]:
    # Every load is conserved within its supply pair, including after one loss.
    alive = [v if j != loss else 0 for j, v in enumerate(loads)]
    model.add(sum(alive) >= sum(demand))
    if mode == "pool":
      continue
    split = [model.new_int_var(0, v, "") for v in demand]
    for z, limit in enumerate(loads):
      model.add(alive[z] + alive[(z + 1) % 3] >= demand[z])
      model.add(split[z] + demand[z - 1] - split[z - 1] <= (0 if z == loss else limit))
  model.minimize(sum(costs))
  checked = model.validate()
  check(not checked, checked)
  opt = cp_model.CpSolver()
  opt.parameters.linearization_level = 2
  opt.parameters.num_workers = 1
  opt.parameters.random_seed = 0
  opt.parameters.max_deterministic_time = 3.0
  verdict = opt.solve(model)
  if verdict == cp_model.INFEASIBLE:
    return None, None
  check(verdict == cp_model.OPTIMAL, "Unproven transfer bound")
  choice = []
  for quantities in zones:
    found = [(j + 1, int(opt.value(c))) for j, c in enumerate(quantities) if opt.value(c)]
    check(len(found) == 1, "Mixed model solution")
    choice.extend(found[0])
  paid = sum(mass[u - 1] * amount for u, amount in zip(choice[::2], choice[1::2], strict=True))
  check(paid == opt.value(sum(costs)) == opt.response_proto.inner_objective_lower_bound, "Incorrect mass bound")
  return paid, choice


@lru_cache(maxsize=512)
def inspect(rates, demand, weight, maximum):
  """Independently build the smallest third-zone count by explicit redistribution of the flexible load."""
  ab, bc, ca = demand
  vals = np.arange(1, maximum + 1, dtype=np.int64)
  cap = np.multiply.outer(rates, vals).ravel()
  cost = np.multiply.outer(weight, vals).ravel()
  x = cap[:, None]
  y = cap[None, :]
  # C disconnected. A and B settle their forced loads, then AB. A disconnected and B disconnected set separate limits.
  ok = (x >= ca) & (y >= bc) & (x - ca + y - bc >= ab) & (x >= ab) & (y >= ab)
  need_c = np.maximum(ca + np.maximum(bc - (y - ab), 0), bc + np.maximum(ca - (x - ab), 0))
  third = np.array(rates, dtype=np.int64)
  low = (need_c[:, :, None] + third - 1) // np.maximum(third, 1)
  cut = np.where(ok[:, :, None] & (third > 0) & (low <= maximum), low, 0)
  h = sha256(bytes([len(rates), maximum]))
  h.update(cut.astype(np.uint8).tobytes())
  value = cost[:, None, None] + cost[None, :, None] + cut * np.array(weight, dtype=np.int64)
  selected = value[cut != 0]
  count = int(np.where(cut > 0, maximum + 1 - cut, 0).sum())
  best = int(selected.min()) if count else None
  ties = int((selected == best).sum()) if count else 0
  return best, ties, count, "sha256:" + h.hexdigest()


def solve(rule):
  t = rule["study"]
  n = t["maximum_per_zone"]
  mass = tuple(v[2] for v in t["options"])
  rate, demand = capacity(rule)
  check((list(demand), list(rate)) == kernel.envelope(rule), "Power conversion changed")
  costs, proposal = route(rate, demand, mass, n)
  value, ties, count, form = inspect(rate, demand, mass, n)
  ticket, ref = proof.solve(rule)
  check(
    costs == value and (value, ties, count, form) == tuple(ticket[k] for k in ("value", "ties", "count", "form")),
    "Feasible sets disagree",
  )
  require(value is not None, "insufficient_ups_capacity")
  check(proof.calculate(rule, dict(plan=proposal)) == proof.prove(rule, ticket), "Different solved designs")
  *_, worst, expensive = proof.bound(*proof.params(rule))
  require(worst > value, "no_secondary_quality")
  controls = traced.controls(ref, dict(plan=proposal), dict(plan=list(expensive)), [0] * 6)
  controls.update(
    wrong_model=dict(plan=[len(rate) + 1, *proposal[1:]]),
    too_many=dict(plan=[proposal[0], n + 1, *proposal[2:]]),
    empty_source=dict(plan=[proposal[0], 0, *proposal[2:]]),
  )
  attacks = {}
  for change in ("healthy", "pool", "outlets", "va", "watts"):
    revised, _ = capacity(rule, change)
    if rate == revised and change not in ("healthy", "pool"):
      continue
    cheaper, design = route(revised, demand, mass, n, change if change in ("healthy", "pool") else "all")
    check(cheaper is not None and cheaper <= value, "Improper relaxation")
    if proof.calculate(rule, dict(plan=design)) is None:
      controls["skip_" + change] = dict(plan=design)
      attacks[change] = dict(plan=design, understatement=value - cheaper)
  return (
    dict(
      value=value,
      plan=ref["plan"],
      count=count,
      ties=ties,
      form=form,
      attacks=attacks,
      ceiling=worst,
      per_unit=list(rate),
    ),
    ticket,
    controls,
  )


def equivalence(rule, metrics, ticket):
  check(
    proof.prove(rule, ticket) == metrics["value"] and ticket["form"] == metrics["form"], "Changed equivalence class"
  )
  return fingerprint([rule["family"], fingerprint(rule["study"]), metrics["form"]])
