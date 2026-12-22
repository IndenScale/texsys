"""Add every original series to the common build, checking reuse and the final cold-release identity."""

from argparse import ArgumentParser
from pathlib import Path
from statistics import median
from time import perf_counter
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[2] / "tools/environment_factory/travel"), str(HERE.parent / "recordings")]
import joint  # noqa: E402
import rig  # noqa: E402
from grouping import group, check, write, seal  # noqa: E402
from registry import load  # noqa: E402
from travel_paths import source_batch, fingerprint  # noqa: E402
import growth  # noqa: E402

ONE = "sha256:18f41f27f9ce76baf96a030201502a62cece16bf063a93b1f8aa233a459c7cb6"
MULTI = "sha256:f4a26c526915fc6b2995791cbdefaaf3e88e5d78809c655ae4356e017cd25092"
ENGINE = "sha256:a06772b0d51185c81a8a02e67e6c719191fab87127f07d001edb38c2d0a281bd"
COMMON = "sha256:872c7f19c823583cc7b5027616b27832ff82e7be8fb9889861550a8a59455d6a"


def cohort(home, split):
  _, data = group(home, split)
  return [
    (k, [p.split("/", 1)[1] for p in sorted(data) if p.startswith(k + "/")])
    for k in sorted({p.split("/")[0] for p in data})
  ]


def measure(home, split, one, multi, target):
  sets, _ = group(home, split)
  single = home / "originals" / split
  check(
    not target.exists()
    and fingerprint(source_batch.freeze(rig)) == ENGINE
    and fingerprint(source_batch.freeze(joint)) == COMMON,
    "Different version",
  )
  levels = cohort(home, split)
  t = perf_counter()
  direct = growth.simulate(rig, single, levels, ENGINE, one, target)
  elapsed = round(1000 * (perf_counter() - t), 3)
  t = perf_counter()
  with joint.lots.view(joint, sets) as (driver, view):
    ready = round(1000 * (perf_counter() - t), 3)
    joint_groups = [(k, [joint.lots.name(k)]) for k, _ in levels]
    combined = growth.simulate(driver, view, joint_groups, COMMON, multi, target)
  joinduration = round(1000 * (perf_counter() - t), 3)

  def quantiles(z):
    times = [v["total_compilation_ms"] for v in z["groups"].values()]
    positive = [v["total_compilation_ms"] for v in z["groups"].values() if v["added_designs"]]

    def stats(series):
      return (
        dict(n=len(series), median_ms=median(series), maximum_ms=max(series))
        if series
        else dict(n=0, median_ms=None, maximum_ms=None)
      )

    return dict(
      all=stats(times),
      effective=stats(positive),
      reused=sum(x["reused_projections"] for x in z["groups"].values()),
      retained=sum(x["reused_sources"] for x in z["groups"].values()),
    )

  summary = dict(
    single=quantiles(direct),
    combinations=quantiles(combined),
    elapsed_ms=elapsed,
    duty_ms=joinduration,
    duty_scan_ms=ready,
  )
  check(
    direct["order"] == combined["order"]
    and set(direct["order"]) == {k for k, z in load(home / "pool.json")["selected"].items() if z["fold"] == split},
    "Order or coverage mismatch",
  )
  record = dict(
    format="texsys.force.scaling/1",
    program=seal(Path(__file__)),
    single=direct,
    combinations=combined,
    summary=summary,
    interventions=0,
    human_time_s=None,
  )
  write(target, record)
  print(summary, seal(target))


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("fold", choices=("dev", "reserve"))
  p.add_argument("name")
  p.add_argument("--one", default=ONE)
  p.add_argument("--multi", default=MULTI)
  a = p.parse_args()
  check(a.name.isidentifier(), "Use a fresh receipt label")
  measure(a.home.resolve(), a.fold, a.one, a.multi, a.home.resolve() / (a.name + ".json"))
