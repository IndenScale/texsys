"""Independent linear formulation, evidence of infeasibility and decision equivalence for a heat service."""

from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "finite")]
import annual_rows  # noqa:E402
from annual_rows import check, fingerprint, require  # noqa:E402
import heat_limit as kernel  # noqa:E402
import heat_bound as proof  # noqa:E402
import choices  # noqa:E402

lib = annual_rows.lib
ABLATED = ("reject", "connection", "added_load", "plant", "source_flow", "sink_flow", "hot", "warm")


def formulation(rule, *, pue_margin=True, pump_effect=True):
  s = rule["study"]
  o = rule["observed"]
  availability = s["spare"]
  limit = s["max_active"]
  year = s["year_h"]
  hours = s["period_h"]
  upper = (limit + availability,) * 3 + (limit,) * 4
  labels = ("machines", "source", "sink", "a55", "a70", "b55", "b70")
  dp = sum(r * p for r, p in zip(o["rate_lh"], o["pressure_pa"], strict=True))
  motor = (dp - 1) // (36000 * s["pump_efficiency_pct"]) + 1 if pump_effect else 0
  draw = [p + motor for _, _, p, _ in o["point"]]
  heated = [q for _, _, _, q in o["point"]]
  taken = [q - p for _, _, p, q in o["point"]]
  tariff = (*s["charges"], *(x * hours // 1000 for x in draw))
  constraints = []
  for i in (0, 1):

    def terms(policy):
      return tuple(policy(k) if k // 2 == i else 0 for k in range(4))

    sources = (1, *o["rate_lh"])
    banks = (1, *s["skid_lh"])
    for j, kind in enumerate(("plant", "source_flow", "sink_flow")):
      quantity = sources[j]
      bound = banks[j]
      vector = tuple(-bound if k == j else 0 for k in range(3)) + terms(lambda _: quantity)
      constraints.append(choices.Limit(f"{kind}/{i}", "L/h" if j else "unit", vector, -availability * bound))
    constraints.extend(
      [
        choices.Limit(f"reject/{i}", "Wh", (0, 0, 0) + terms(lambda k: year * taken[k]), 1000 * o["released_kwh"]),
        choices.Limit(
          f"connection/{i}",
          "Wh",
          (0, 0, 0) + terms(lambda k: year * draw[k]),
          1000 * (year * o["facility_kw"] - o["energy_kwh"]),
        ),
      ]
    )
  for j, (kind, goal) in enumerate(zip(("warm", "hot"), s["fractions_pct"], strict=True)):
    vector = (0, 0, 0) + tuple(-hours * x if i % 2 == j else 0 for i, x in enumerate(heated))
    constraints.append(choices.Limit(kind, "Wh", vector, -10 * o["released_kwh"] * goal))
  ratio = o["pue_centi"] * 2 + int(pue_margin)
  constraints.append(
    choices.Limit(
      "added_load",
      "Wh/200",
      (0, 0, 0) + tuple(ratio * hours * x for x in draw),
      2000 * s["max_extra_pue_centi"] * o["energy_kwh"],
    )
  )
  return choices.Study(labels, upper, tariff, tuple(constraints))


def inspected(rule):
  kernel.validate(rule)
  primary = formulation(rule)
  value, witness = primary.cheapest()
  ticket, solution = proof.solve(rule)
  check(value == ticket["value"] and bool(solution) == bool(witness), "Independent optimization disagrees")
  trace = primary.image(3)
  check(bool(witness) == bool(trace["dispatches"]), "Interval scan disagrees on existence")
  return primary, trace, ticket, solution, witness


def solve(rule):
  model, scan, ticket, reference, other = inspected(rule)
  require(reference, "no_feasible_configuration")
  value = proof.prove(rule, ticket)
  cp = dict(plan=other)
  check(value == proof.calculate(rule, cp) and model.admits(reference["plan"]), "Unverified witness")
  plan = reference["plan"]
  extra = plan.copy()
  extra[1] += 1
  alternative = dict(plan=extra)
  higher = proof.calculate(rule, alternative)
  check(higher and higher > value and model.admits(extra), "No independent quality alternative")
  required = dict(
    reference=reference,
    conservation=cp,
    alternative=alternative,
    initial=dict(plan=[0] * 7),
    absent=None,
    missing={},
    invalid=[],
    short=dict(plan=plan[:-1]),
    negative=dict(plan=[-1, *plan[1:]]),
    boolean=dict(plan=[True, *plan[1:]]),
    fraction=dict(plan=[float(plan[0]), *plan[1:]]),
    excess=dict(plan=[66, *plan[1:]]),
    claim=dict(plan=plan, passed=True),
    compound=dict(plan=[False] * 7, quality=value),
    no_spare=dict(plan=[plan[0] - 1, *plan[1:]]),
    lost_hot=dict(plan=[*plan[:4], 0, plan[5], 0]),
  )
  drops = {}
  models = {name: model.omit(name) for name in ABLATED}
  models["rounding"] = formulation(rule, pue_margin=False)
  models["motor"] = formulation(rule, pump_effect=False)
  for k, smaller in models.items():
    cheap, proposal = smaller.cheapest()
    check(proposal and cheap <= value, "Relaxation loses a feasible configuration")
    rejected = not model.admits(proposal)
    cost = choices.dot(model.tariff, proposal)
    choice = dict(plan=proposal)
    check(proof.calculate(rule, choice) == (None if rejected else cost), "Disputed control")
    if rejected:
      required["ignore_" + k] = choice
    drops[k] = dict(value=cheap, resource=cost, discount=value - cheap, rejected=rejected, choice=fingerprint(choice))
  stats = dict(
    value=value,
    alternative=higher,
    considered=ticket["considered"],
    optimal=ticket["optimal"],
    prefixes=ticket["feasible_prefixes"],
    ablations=drops,
    **scan,
  )
  return stats, ticket, required


def equivalence(rule, metrics, ticket):
  check(ticket["contract"] == fingerprint(rule) and ticket["value"] == metrics["value"], "Unbound class")
  return metrics["form"]
