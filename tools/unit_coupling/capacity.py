"""离散容量复核。只替换蓄冷有效冷量，保留原候选和每个独立判据。"""

from copy import deepcopy

from texsys.evidence import canonical_digest
from .audit import assess
from .simulation import simulate
from .network import Loop


def explore(ctx):
  scenarios = {s["id"]: s for s in ctx["e10"]["scenarios"]}
  tests = []

  def probe(name, kwh, step=0.25, mesh=1):
    model = deepcopy(ctx["model"])
    model["store"]["useful_kwh"] = kwh
    local = {**ctx, "model": model}
    case = scenarios[name]
    active = case.get("active", "XDU-01")
    loop = Loop(local, active, mesh)
    run = simulate(local, case, step=step, mesh=mesh, loop=loop)
    check = assess(
      local,
      case,
      run,
      simulate(local, case, step=2 * step, mesh=mesh, loop=loop),
      simulate(local, case, step=step, mesh=mesh * 2),
    )
    tests.append(
      {
        "id": name,
        "useful_kwh": kwh,
        "step_s": step,
        "mesh": mesh,
        "candidate_digest": canonical_digest(model),
        "scenario_digest": canonical_digest(case),
        "physics_s": check["recovery_confirmed_s"],
        "reading_s": check["meter_confirmed_s"],
        "peak_c": check["peak_c"],
        "used_kwh": run["balance"]["discharged_kj"] / 3600,
        "failures": check["problems"],
        "missing": check["gaps"],
        "status": check["status"],
        "gates": check["gates"],
      }
    )

  for size in (25, 30, 34, 34.5, 34.625, 34.75, 34.875, 35, 36, 40):
    probe("late", size)
  for size in (34.5, 34.875, 35):
    probe("late", size, 0.125, 2)
  for name in ("hidden", "locked", "ups", "retrip"):
    probe(name, 40)
  return {
    "input_digest": ctx["digest"],
    "reference_kwh": ctx["model"]["store"]["useful_kwh"],
    "field": "store.useful_kwh",
    "criteria_digest": canonical_digest(ctx["e10"]),
    "samples": tests,
    "scope": "离散试算只改有效冷量，不更换放冷功率、时序、控制或判据。候选未回写，不能据此确定水罐容积或保证值。",
    "adopted": False,
    "engineering_release": False,
  }
