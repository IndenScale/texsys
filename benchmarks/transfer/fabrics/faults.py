"""Seek a cheaper design by omitting correlated losses, then return it to the complete adjudicator."""

from functools import lru_cache
from pathlib import Path
import sys
from ortools.sat.python import cp_model

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "tools/environment_factory/fabrics"))
import ports as api  # noqa:E402
from ports import check, study, batch, fingerprint  # noqa:E402


@lru_cache(maxsize=2048)
def relax(catalogue, one_child):
  model = cp_model.CpModel()
  # Two-column assignment. Omitting either all losses or just their correlation
  # is the sole relaxation. No reference plan or bound is a solver input.
  u = [[model.new_int_var(0, min(n, 24), "") for _ in range(2)] for _, n in catalogue]
  for d, (_, n) in zip(u, catalogue, strict=True):
    model.add(sum(d) <= n)
  cost = 0
  for listings in zip(*u, strict=True):
    rates = sum(x * sum(row) for x, (row, _) in zip(listings, catalogue, strict=True))
    ends = sum(x * len(row) for x, (row, _) in zip(listings, catalogue, strict=True))
    model.add(rates >= 200)
    model.add(ends <= 24)
    cost += 100 * ends + rates
    if one_child:
      for x, (row, _) in zip(listings, catalogue, strict=True):
        lit = model.new_bool_var("")
        model.add(x == 0).only_enforce_if(lit.Not())
        model.add(x >= 1).only_enforce_if(lit)
        model.add(rates >= 100 + max(row)).only_enforce_if(lit)
  model.minimize(cost)
  solver = cp_model.CpSolver()
  solver.parameters.num_workers = 1
  solver.parameters.random_seed = 0
  solver.parameters.max_deterministic_time = 2
  check(
    solver.solve(model) == cp_model.OPTIMAL and solver.value(cost) == round(solver.best_objective_bound),
    "Relaxation not optimal",
  )
  return solver.value(cost), tuple(solver.value(x) for side in u for x in side)


def replay(group, entry, packet, obs):
  r = packet["profile"]["recipe"]
  check(entry["contract"] == packet["profile"]["digest"] and r["observed"] == obs["facts"], "Wrong task")
  catalogue = study.inventory(r)

  def grade(candidate):
    return group.driver.judge(packet["profile"], packet["certificate"], candidate)

  output = {}
  for label in ("reference", "alternative"):
    v = packet["choices"][label]
    hard, merit = grade(v)
    schedule = api.deliver(obs, v, hard)
    check(merit == packet["grades"][label] and hard["digest"] == packet["controls"][label]["digest"], "Control drift")
    output[label] = dict(
      candidate=v,
      digest=hard["digest"],
      sheet=fingerprint(schedule),
      index=schedule["provisioning_index"],
      ends=sum(r["ends"] for r in schedule["planes"].values()),
    )
  for name, one in (("normal_only", False), ("single_end", True)):
    cost, vector = relax(catalogue, one)
    v = dict(plan=list(vector))
    hard, merit = grade(v)
    delta = merit["bound"] - cost
    breaches = [c["rule"] for c in hard["checks"] if c["status"] == "fail"]
    check(
      hard["status"] in ("pass", "fail")
      and delta >= 0
      and all("/after_loss_" in b for b in breaches)
      and bool(breaches) == (hard["status"] == "fail")
      and (delta == 0 or breaches)
      and (breaches or hard["quality"]["value"] == cost),
      "Unexpected shortcut",
    )
    if one and all(len(links) == 1 for links, _ in catalogue):
      check(not breaches, "Single-end template has a spurious correlated loss")
    output[name] = dict(candidate=v, digest=hard["digest"], delta=delta, status=hard["status"], breaches=breaches)
  return output


def audit(g, stamp, observed):
  root = g.restored(stamp)
  result = {}
  for source, entry in stamp["entries"].items():
    if "task" not in entry:
      continue
    packet = batch.read(root / "parts" / entry["subject"] / "packet.json")
    result[source] = replay(g, entry, packet, observed[source])
  check(len(result) == stamp["summary"]["records"], "Missing exercise")
  return result
