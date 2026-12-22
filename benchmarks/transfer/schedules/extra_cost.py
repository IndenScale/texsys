"""Re-introduce whole technical sheets, measuring both original readers before the differential release."""

from argparse import ArgumentParser
from pathlib import Path
from time import monotonic
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import augment as extra  # noqa:E402
import marginal  # noqa:E402
from augment import check, read, seal, file_sha, supplement, STUDIES  # noqa:E402


def measure(w, phase, name, pin, policy, second):
  group, stamp = extra.release(w, phase, name, second, policy if phase != "dev" else None, pin)
  home = group.home.parent
  raw = w.parent / "pages34"
  row = read(home / (phase + ".json"))
  obs = read(w / "readings" / (phase + ".json"))
  prior = set()
  older = {}
  for part in extra.STAGES[: extra.STAGES.index(phase)]:
    f = home / (part + ".json")
    d = read(f)
    check(d["name"] == name and d["phase"] == part and d["group"]["engine"] == group.engine, "Different comparator")
    older[part] = file_sha(f)
    prior.update(e["form"] for e in d["group"]["entries"].values() if e.get("task"))
  dev = raw / "release" / name / "dev.json"
  check(file_sha(dev) == extra.trials.DEV[name], "Changed comparison")
  prior.update(e["form"] for e in read(dev)["group"]["entries"].values() if e.get("task"))
  selection = marginal.chosen(row, prior)
  results = {}
  for k in sorted(set(selection.values())):
    part = row["inputs"][k]["part"]
    r = supplement.capture.current(raw, part)["records"][k]
    path = supplement.capture.file(raw, part, k, r)
    arg = (k, path, r["source"], r["receipt"])
    old = read(raw / "readings" / (part + ".json"))["records"][k]
    new = read(raw / "cp2" / (part + ".json"))["records"][k]
    t = monotonic()
    _, a, ms = supplement.capture.read_one((*arg, True))
    _, b, added_ms = supplement.parse(arg)
    check(a == old and b == new, "Repeated measurement changed")
    items, views, stats = extra.join(k, r, a, b)
    values = items[name]
    check(
      views == row["inputs"][k]["claims"]
      and all(group.items[j] == v for j, v in values.items())
      and all(obs["records"][k][key] == v for key, v in stats.items()),
      "Changed attribution",
    )
    elapsed = round(monotonic() - t, 5)
    impact = None
    if values and len(group.items) > len(values):
      impact = marginal.reintroduction.measure(group, stamp, values)
    results[k] = dict(
      original=r["source"],
      previous_ms=ms,
      additional_ms=added_ms,
      read_and_bind_s=elapsed,
      items=len(values),
      rebuild=impact,
    )
    print(name, phase, k, len(values), elapsed, flush=True)
  return dict(
    format="texsys.supplement.marginal/1", prior=older, source=pin, policy=policy, selection=selection, actual=results
  )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("phase", choices=extra.STAGES)
  p.add_argument("study", choices=STUDIES)
  p.add_argument("release")
  p.add_argument("policy")
  p.add_argument("--second")
  a = p.parse_args()
  w = a.home.resolve()
  check(file_sha(w / "method.json") == a.policy, "Unregistered method")
  report = measure(w, a.phase, a.study, a.release, a.policy, a.second)
  print(seal(w / "release" / a.study / (a.phase + "-cost.json"), report), flush=True)
