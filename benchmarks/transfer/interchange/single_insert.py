"""Matched, single-source additions. Every cold and incremental build starts a fresh locked process."""

from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
import os
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parent))
import experiment as x  # noqa:E402
from experiment import study, factory, check, read, file_sha, fingerprint  # noqa:E402


def sample(report):
  members = report["members"]
  buckets = {"device": [], "rack": [], "keyboard": []}
  for key, row in members.items():
    kind = row["kind"] if row["kind"] in ("device", "rack") else "keyboard"
    buckets[kind].append(key)
  return {k: sorted(g)[:4] for k, g in buckets.items()}


def compile_fresh(roots, home, target, before=None):
  args = [
    "uv",
    "run",
    "--locked",
    "--offline",
    "--project",
    str(study.lib.HOME),
    "python",
    "-B",
    "-I",
    str(Path(factory.__file__)),
    "build",
    *map(str, roots),
    "--out",
    str(target),
    "--reference",
    str(x.fixtures(home)[0]),
    "--reference-pin",
    x.fixtures(home)[1],
    "--expect",
    x.ENGINE,
  ]
  if before:
    args.extend(["--reuse", str(before), "--reuse-pin", file_sha(before / "receipt.json")])
  env = {
    k: v
    for k, v in os.environ.items()
    if k not in {"PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT"}
  }
  start = perf_counter()
  r = subprocess.run(args, env=env, cwd=study.lib.ROOT, capture_output=True, text=True, timeout=1800)
  took = perf_counter() - start
  check(r.returncode in (0, 3), r.stderr[-220:] + r.stdout[-320:])
  d = study.lib.qualified.loads(r.stdout)
  check(file_sha(target / "receipt.json") == d["pin"], "Unconfirmed addition")
  return dict(
    wall_s=took,
    receipt=d["pin"],
    semantic=d["semantic"],
    clock=read(target / "run/clock.json"),
    records=d["records"],
    products={k: s["records"] for k, s in d["batches"].items()},
  )


def fold(roots, home, step, record, base):
  src = next(r / step for r in roots if (r / step).is_dir())
  start = perf_counter()
  with TemporaryDirectory(dir=base) as tmp:
    scratch = Path(tmp)
    removed = scratch / "excluded"
    src.rename(removed)
    try:
      previous = scratch / "prior"
      cost = compile_fresh(roots, home, previous)
    finally:
      removed.rename(src)
    order = ["cold", "reuse"]
    if int(step[-1], 16) % 2:
      order.reverse()
    times = {}
    for name in order:
      target = scratch / name
      times[name] = compile_fresh(roots, home, target, previous if name == "reuse" else None)
      check(times[name]["semantic"] == record["inventory"]["semantic"], "Different rehydrated result")
    check(cost["semantic"] != record["inventory"]["semantic"], "Removed material had no effect")
    return dict(order=order, prior=cost, **times, cycle_s=perf_counter() - start)


def main(home, phase, pin):
  path = home / ("group-" + phase + ".json")
  check(pin and file_sha(path) == pin, "Not a frozen group")
  group = read(path)
  x.confirmed(home, group["policy"])
  record = group["replays"]["run-" + phase]
  x.checked(home, phase, record["pin"])
  batches = sample(group)
  outputs = {}
  destination = home / "additions" / phase
  destination.mkdir(exist_ok=True, parents=True)
  with TemporaryDirectory(dir=home) as tmp:
    base = Path(tmp)
    roots = []
    for src in x.sources(home, phase):
      folder = base / src.name
      shutil.copytree(src, folder)
      roots.append(folder)
    for family, keys in batches.items():
      for k in keys:
        path = destination / (k + ".json")
        if not path.exists():
          result = fold(roots, home, k, record, base)
          status = group["members"][k]["decision"]["status"]
          x.roster.compact(path, dict(group=pin, entry=k, kind=family, status=status, result=result))
        row = read(path)
        check(
          row["entry"] == k
          and row["group"] == pin
          and row["result"]["cold"]["semantic"]
          == row["result"]["reuse"]["semantic"]
          == record["inventory"]["semantic"],
          "Different fold",
        )
        outputs[k] = row
        print(
          phase,
          family,
          k,
          row["status"],
          *[round(row["result"][n]["wall_s"], 3) for n in ("cold", "reuse")],
          flush=True,
        )
  x.checked(home, phase, record["pin"])
  out = dict(
    policy=group["policy"],
    cohort=pin,
    selection=batches,
    entries=outputs,
    version=file_sha(Path(__file__)),
    manual_time_s=None,
    stages=dict(Counter(v["status"] for v in outputs.values())),
  )
  print(x.roster.compact(home / ("increment-" + phase + ".json"), out), fingerprint(batches))


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("part", choices=x.STAGES)
  p.add_argument("pin")
  a = p.parse_args()
  main(a.home.resolve(), a.part, a.pin)
