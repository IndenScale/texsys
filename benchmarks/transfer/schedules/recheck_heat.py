"""Replay published upstream duties with the same unrounded equipment curves and both fluid backends."""

from pathlib import Path
from argparse import ArgumentParser
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "plant"))
import dispatch_reference as d  # noqa:E402


def review(w, phase, pin):
  f = w / "release/central" / (phase + ".json")
  root = f.parent / phase / "batch/release"
  catalogue = w.parent / "survey33/catalogue.json"
  d.check(
    d.CoolProp.__version__ == "8.1.0" and d.file_digest(catalogue) == d.CATALOGUE and d.file_digest(f) == pin,
    "Unknown plant library",
  )
  r = d.load(f, max_bytes=32 * 2**20)
  d.check(
    r["phase"] == phase
    and r["name"] == "central"
    and d.file_digest(w / "readings" / (phase + ".json")) == r["observed"],
    "Wrong release",
  )
  raw = d.load(catalogue)
  options = d.rated_slots.equipment(raw)
  result = {}
  groups = {}
  for uid, item in r["group"]["entries"].items():
    if "task" not in item:
      continue
    profile = d.load(root / "parts" / item["subject"] / "packet.json")["profile"]
    rule = profile["recipe"]
    d.check(
      profile["digest"] == item["contract"]
      and rule["study"]["options"] == options
      and rule["observed"]["shares_pct"] == [0, 100],
      "Changed equipment",
    )
    d.kernel.validate(rule)
    duty, pool = d.proof.inputs(rule)
    key = item["form"] + "/" + str(duty[-1])
    groups[uid] = key
    if key in result:
      continue
    plans = dict(d.proof.feasible(duty, pool))
    m = item["metrics"]
    choice = tuple(m["plan"])
    d.check(len(plans) == m["count"] and plans[choice] == min(plans.values()) == m["value"], "Changed solution")
    reports = {
      mode: {backend: d.report(duty, raw, backend, mode, plans, choice) for backend in d.BACKENDS}
      for mode in ("fixed_draw", "fixed_head")
    }
    result[key] = dict(demand=list(duty), count=len(plans), index=m["value"], plan=list(choice), comparisons=reports)
  return dict(
    format="texsys.heatstress.calibration/1",
    pin=pin,
    phase=phase,
    source=d.CATALOGUE,
    method={
      p.name: d.file_digest(p)
      for p in (
        Path(__file__),
        Path(d.__file__),
        d.APP / "plant_limit.py",
        d.APP / "plant_bound.py",
        d.APP / "rated_slots.py",
        HERE.parents[2] / "uv.lock",
      )
    },
    water=d.CoolProp.__version__,
    pressure_pa=d.PRESSURE,
    joins=groups,
    classes=result,
  )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("phase", choices=("dev", "first", "second"))
  p.add_argument("pin")
  a = p.parse_args()
  w = a.home.resolve()
  report = review(w, a.phase, a.pin)
  output = w / "release/central" / (a.phase + "-review.json")
  if not output.exists():
    d.write_json(output, report)
  d.check(d.digest(report) == d.digest(d.load(output, max_bytes=128 * 2**20)), "Changed calibration")
  print(d.file_digest(output), len(report["classes"]), flush=True)
