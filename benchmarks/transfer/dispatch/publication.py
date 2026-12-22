"""Collect one authenticated Harbor task per decision class outside the earlier comparison register."""

from argparse import ArgumentParser
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[2] / "tools/environment_factory/dispatch")]
import admit as a  # noqa:E402
import distinct  # noqa:E402

METHOD = "sha256:8f52055f3064d23c9a931be19ec7852d03e9d02370340ea34030b0b17f5f5525"
PHASES = {
  "dev": "sha256:7ea99a88e6cd32df619219188e7ae6b12f9ce8691880dc2b12eda16e2d574376",
  "first": "sha256:3f839bb44488269f7b552e23e101399442cf3dfa2db6b2416affb616394283b9",
  "second": "sha256:491174355a219ea3f9c75962ecaf0108a866daf3346ae76f995c0ac37a821fe8",
}


def earlier(get):
  history = {"declared": set(), "planes": set()}
  for p in PHASES:
    q = get("transfer-21/indexed-" + p + "/study.json")["groups"]
    r = get("transfer-37/release/" + p + ".json")["group"]["entries"]
    bands = get("transfer-37/tiers/" + p + ".json")["releases"]
    for members in [q, r, *(e["entries"] for e in bands.values())]:
      history["declared"].update(v["form"] for v in members.values() if v.get("task"))
    history["planes"].update(
      v["form"] for v in get("transfer-43/results/" + p + "/stamp.json")["entries"].values() if v.get("task")
    )
  return history


def prior():
  paths = {}

  def get(name):
    f = HERE.parent / "evidence" / name
    paths[name] = a.file_sha(f)
    return a.pinned(f, paths[name])

  return earlier(get), paths


def register(w):
  a.setup(w, METHOD)
  history, paths = prior()
  return dict(
    method=METHOD,
    phases=PHASES,
    references=paths,
    count={k: len(v) for k, v in history.items()},
    code={p.name: a.file_sha(p) for p in [Path(__file__), Path(distinct.__file__)]},
  )


def publish(w, phase, identity):
  expected = a.pinned(w / "register.json", identity)
  a.check(register(w) == expected, "Different comparison register")
  pool, method = a.setup(w, METHOD)
  seen, _ = prior()
  sources = {}
  for p, ref in PHASES.items():
    result = a.pinned(w / "results" / (p + ".json"), ref)
    a.check(result["method"] == METHOD and result["phase"] == p, "Unregistered cohort")
    for shard, pin in result["shards"].items():
      d = a.pinned(w / "results" / (shard + ".json"), pin)
      if p == phase:
        sources[shard] = (w / "results" / shard, d["receipt"], a.inputs(w, pool, shard))
      else:
        for row in d["groups"].values():
          if row["task"]:
            seen[row["scope"]].add(row["form"])
    if p == phase:
      break
  tag = "v44-" + phase
  dest = w / "packages"
  out = distinct.publish(sources, seen, dest, tag, method)
  a.check(register(w) == expected, "Changed register")
  print({k: r["emitted"] for k, r in out.items()})
  print(a.dump(dest / (phase + ".json"), dict(phase=phase, register=identity, by_scope=out)))


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("action", choices=["freeze", *PHASES])
  p.add_argument("register", nargs="?")
  args = p.parse_args()
  w = args.home.resolve()
  if args.action == "freeze":
    print(a.dump(w / "register.json", register(w)))
  else:
    publish(w, args.action, args.register)
