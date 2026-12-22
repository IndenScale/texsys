"""Independent exact certificate for two complementary service periods. No solver in the judge."""

from functools import lru_cache
from texsys.evidence import canonical_json_digest as digest


def rounded_up(n, d):
  return (n + d - 1) // d


def electrical(o, s):
  hydraulic = sum(o["rate_lh"][i] * o["pressure_pa"][i] for i in (0, 1))
  return rounded_up(hydraulic, 36000 * s["pump_efficiency_pct"])


def calculate(rule, candidate):
  if type(candidate) is not dict or set(candidate) != {"plan"}:
    return None
  values = candidate["plan"]
  s = rule["study"]
  o = rule["observed"]
  limit = s["max_active"]
  if (
    type(values) is not list
    or len(values) != 7
    or any(type(v) is not int or not 0 <= v <= limit + (s["spare"] if i < 3 else 0) for i, v in enumerate(values))
  ):
    return None
  installed, flows = values[:3], values[3:]
  aux = electrical(o, s)
  needs = max(sum(flows[:2]), sum(flows[2:]))
  required = [needs] + [rounded_up(needs * r, k) for r, k in zip(o["rate_lh"], s["skid_lh"], strict=True)]
  if any(a + b > c for a, b, c in zip(required, [s["spare"]] * 3, installed, strict=True)):
    return None
  heating = [p[3] * n for p, n in zip(o["point"], flows, strict=True)]
  draw = [p[2] * n for p, n in zip(o["point"], flows, strict=True)]
  year = s["year_h"]
  for a in (0, 2):
    load = sum(draw[a : a + 2])
    if (sum(heating[a : a + 2]) - load) * year > 1000 * o["released_kwh"]:
      return None
    if year * (1000 * o["facility_kw"] - load - sum(flows[a : a + 2]) * aux) < 1000 * o["energy_kwh"]:
      return None
  for j, frac in enumerate(s["fractions_pct"]):
    if (heating[j] + heating[j + 2]) * s["period_h"] < 10 * frac * o["released_kwh"]:
      return None
  energy = (sum(draw) + sum(flows) * aux) * s["period_h"]
  if energy * (2 * o["pue_centi"] + 1) > 2000 * s["max_extra_pue_centi"] * o["energy_kwh"]:
    return None
  if energy % 1000:
    raise ValueError("Outside integral duration")
  return energy // 1000 + sum(n * c for n, c in zip(installed, s["charges"], strict=True))


@lru_cache(maxsize=256)
def search(limit, spare, powers, source, heat, capacity, feed, goal, extra, hours, flow, bank, charges):
  # For fixed first dispatch, each positive second-period output has
  # a separate lower bound. All remaining constraints except reserve
  # and capacity are monotone upper bounds. More plant cannot cost less.
  best = None
  ties = usable = 0
  witness = ()
  for x in range(limit + 1):
    for y in range(limit + 1 - x):
      power1 = x * powers[0] + y * powers[1]
      if power1 > feed or x * source[0] + y * source[1] > capacity:
        continue
      u = max(0, rounded_up(goal[0] - x * heat[0], heat[2]))
      v = max(0, rounded_up(goal[1] - y * heat[1], heat[3]))
      power2 = u * powers[2] + v * powers[3]
      if u + v > limit or power2 > feed or u * source[2] + v * source[3] > capacity or power1 + power2 > extra:
        continue
      n = max(x + y, u + v)
      plant = (n + spare, rounded_up(flow[0] * n, bank[0]) + spare, rounded_up(flow[1] * n, bank[1]) + spare)
      if max(plant) > limit + spare:
        continue
      usable += 1
      value = sum(i * j for i, j in zip(charges, plant, strict=True)) + (power1 + power2) * hours // 1000
      if best is None or value < best:
        best = value
        witness = (*plant, x, y, u, v)
        ties = 1
      elif value == best:
        ties += 1
  return best, ties, usable, witness


def solve(rule):
  s = rule["study"]
  o = rule["observed"]
  h = s["period_h"]
  year = s["year_h"]
  aux = electrical(o, s)
  limit = s["max_active"]
  room = (year * o["facility_kw"] - o["energy_kwh"]) * 1000 // year
  cap = o["released_kwh"] * 1000 // year
  target = tuple(rounded_up(o["released_kwh"] * 10 * frac, h) for frac in s["fractions_pct"])
  ceiling = 2000 * o["energy_kwh"] * s["max_extra_pue_centi"] // ((2 * o["pue_centi"] + 1) * h)
  powers = tuple(p + aux for _, _, p, q in o["point"])
  source = tuple(q - p for _, _, p, q in o["point"])
  heat = tuple(q for _, _, p, q in o["point"])
  value, ties, usable, witness = search(
    limit,
    s["spare"],
    powers,
    source,
    heat,
    cap,
    room,
    target,
    ceiling,
    h,
    tuple(o["rate_lh"]),
    tuple(s["skid_lh"]),
    tuple(s["charges"]),
  )
  design = dict(plan=list(witness)) if usable else None
  return dict(
    value=value,
    optimal=ties,
    feasible_prefixes=usable,
    considered=(limit + 1) * (limit + 2) // 2,
    witness=digest(design),
    contract=digest(rule),
  ), design


def prove(rule, ticket):
  proof, design = solve(rule)
  if not design or digest(proof) != digest(ticket) or calculate(rule, design) != proof["value"]:
    raise ValueError("Unattained minimum or altered proof")
  return proof["value"]
