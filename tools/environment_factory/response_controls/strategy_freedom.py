"""What can change if a single variable moves, or if the other choices are reoptimized?"""

from collections import Counter
from functools import lru_cache
from math import gcd
import strategy_actions as actions
from strategy_space import bits, ordinal, require

RIG = ("head_arm", "specimen_arm", "head", "stage", "readout")
SUPPLY = ("plants", "stores", "u0", "u1", "u2", "u3", "u4", "u5")


@lru_cache(maxsize=4)
def projections(catalogue, domain):
  labels = RIG if domain == "rig" else SUPPLY
  levels = {k: {} for k in labels}
  switches = {k: {} for k in labels}
  multiple = {}
  for i, (_, p) in enumerate(catalogue):
    require(len(p) == len(labels), "Wrong space")
    for j, name in enumerate(labels):
      values = levels[name]
      values[p[j]] = values.get(p[j], 0) | (1 << i)
      sub = p[:j] + p[j + 1 :]
      switches[name][sub] = switches[name].get(sub, 0) | (1 << i)
    if domain == "rig":
      a, b = p[:2]
      g = gcd(a, b)
      extras = {"ratio": (a // g, b // g), "arms": (a, b), "sensors": p[2:]}
    else:
      extras = {"schedule": p[2:], "equipment": p[:2]}
    for k, code in extras.items():
      m = multiple.setdefault(k, {})
      m[code] = m.get(code, 0) | (1 << i)
  for k, v in multiple.items():
    levels[k] = v
  for k, v in switches.items():
    require(all(m.bit_count() == len(levels[k]) for m in v.values()), "Nonrectangular decision domain")
  return {k: dict(sorted(v.items())) for k, v in levels.items()}, {k: tuple(v.values()) for k, v in switches.items()}


@lru_cache(maxsize=4)
def price_masks(catalogue):
  options = {}
  for i, (c, _) in enumerate(catalogue):
    options[c] = options.get(c, 0) | (1 << i)
  return dict(sorted(options.items()))


def best_value(prices, mask):
  return next((c for c, selected in prices.items() if selected & mask), None)


def single_effect(problem, blocks):
  """Witness a switch to rejection or to a strictly different qualified cost."""
  feasible = problem.accepted
  cells = problem.catalogue
  changed = None
  rejected = None
  for block in blocks:
    valid = block & feasible
    if not valid:
      continue
    a = (valid & -valid).bit_length() - 1
    if rejected is None and valid != block:
      rejected = (a, next(bits(block ^ valid)))
    if changed is None and valid.bit_count() > 1:
      b = next((i for i in bits(valid) if cells[i][0] != cells[a][0]), None)
      if b is not None:
        changed = (a, b)
    if changed and rejected:
      break
  return dict(eligibility=rejected, price=changed)


def option_masks(problem, domain):
  choices, _ = projections(problem.catalogue, domain)
  prices = price_masks(problem.catalogue)
  optimum = prices[problem.best] & problem.accepted
  return {k: sum(1 << j for j, m in enumerate(v.values()) if optimum & m) for k, v in choices.items()}


def explain(problem, domain, short=None):
  levels, blocks = projections(problem.catalogue, domain)
  prices = price_masks(problem.catalogue)
  mask = problem.accepted
  optimum = prices[problem.best] & mask
  fixed = {}
  for name, items in levels.items():
    values = [best_value(prices, m & mask) for m in items.values()]
    fixed[name] = dict(
      feasible=sum(c is not None for c in values),
      optimal=values.count(problem.best),
      ranking=ordinal(values),
      affects_minimum=len({v for v in values if v is not None}) > 1,
    )
  effects = {k: single_effect(problem, parts) for k, parts in blocks.items()}
  if domain == "rig":
    require(short in levels["specimen_arm"], "Missing stroke constraint")
    restricted = dict(
      short=levels["specimen_arm"][short],
      equal=levels["ratio"][(1, 1)],
      head_arm_longer=sum(m for (a, b), m in levels["ratio"].items() if a > b),
      specimen_arm_longer=sum(m for (a, b), m in levels["ratio"].items() if a < b),
    )
  else:
    restricted = dict(
      no_storage=levels["stores"][0],
      off=levels["schedule"][(0,) * 6],
      on=levels["schedule"][(1,) * 6],
      constant=sum(m for f, m in levels["schedule"].items() if len(set(f)) == 1),
      continuous=sum(m for f, m in levels["schedule"].items() if actions.contiguous(f)),
    )
  limits = {k: best_value(prices, m & mask) for k, m in restricted.items()}
  return dict(limits=limits, order=ordinal(list(limits.values())), one=effects, fixed=fixed, optima=optimum.bit_count())


def aggregate(records, problems):
  if not records:
    return {}
  first = records[0]
  units = [problems[x["key"]] for x in records]
  domain = first["domain"]
  levels, _ = projections(units[0].catalogue, domain)
  facts = [r["restrictions"] for r in records]
  response = {}
  options = [option_masks(p, domain) for p in units]
  for k, choices in levels.items():
    data = [f["fixed"][k] for f in facts]
    tradeoffs = Counter(t["optimal"] for t in data)
    upper = max(sum(bool(z[k] & (1 << i)) for z in options) for i in range(len(choices)))
    response[k] = dict(
      options=len(choices),
      best_shared_value_hits=upper,
      alters_reoptimized_cost=sum(t["affects_minimum"] for t in data),
      multiple_feasible=sum(t["feasible"] > 1 for t in data),
      optimal_option_counts=dict(tradeoffs),
      distinct_ranks=len({tuple(t["ranking"]) for t in data}),
    )
    if k in facts[0]["one"]:
      response[k]["one_change"] = {t: sum(f["one"][k][t] is not None for f in facts) for t in ("eligibility", "price")}
  limits = {}
  for label in facts[0]["limits"]:
    vals = [f["limits"][label] for f in facts]
    limits[label] = dict(
      infeasible=vals.count(None),
      optimal=sum(v == p.best for v, p in zip(vals, units, strict=True)),
      higher=sum(v is not None and v > p.best for v, p in zip(vals, units, strict=True)),
    )
  return dict(
    choices=response,
    limits=limits,
    orders=len({tuple(f["order"]) for f in facts}),
    cost_ties=sum(f["optima"] > 1 for f in facts),
  )
