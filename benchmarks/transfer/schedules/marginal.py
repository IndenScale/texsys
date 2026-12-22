"""Paired cold and incremental re-addition of whole publications, including every derived scope."""

from __future__ import annotations
from argparse import ArgumentParser
from pathlib import Path
from time import monotonic
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import trials  # noqa:E402
from trials import compiler, check, seal, read, file_sha  # noqa:E402
import reintroduction  # noqa:E402


def chosen(row, prior):
  entries = row["group"]["entries"]
  bins = {}
  for k, doc in row["inputs"].items():
    if doc["canonical"] != k:
      continue
    if doc["group"] == "equipment" and row["name"] == "central":
      continue
    affected = [tag for tag in doc["claims"] if tag in entries]
    classes = {entries[t]["form"] for t in affected if entries[t].get("task")}
    category = "unread" if not affected else "unsolved" if not classes else "new" if classes - prior else "seen"
    if len(affected) > 1:
      bins.setdefault(doc["group"] + "/multiple", []).append(k)
    bins.setdefault(doc["group"] + "/" + category, []).append(k)
  return {
    label: min(keys, key=lambda k: compiler.fingerprint(["marginal/34", row["name"], label, k]))
    for label, keys in bins.items()
  }


def measure(w, phase, name, pin, policy):
  plan = trials.control(w, policy)["studies"][name]
  group, stamp = compiler.sources(w, phase, name, pin, policy, plan["engine"])
  home = group.home.parent
  row = read(home / (phase + ".json"))
  media = compiler.capture.current(w, phase)["records"]
  obs = read(w / "readings" / (phase + ".json"))
  prior = set()
  older = {}
  for prev in compiler.PHASES[: compiler.PHASES.index(phase)]:
    p = home / (prev + ".json")
    d = read(p)
    check(
      d["name"] == name
      and d["phase"] == prev
      and d["group"]["engine"] == plan["engine"]
      and d["policy"] == (None if prev == "dev" else policy),
      "Different previous cohort",
    )
    older[prev] = file_sha(p)
    prior.update(e["form"] for e in d["group"]["entries"].values() if e.get("task"))
  selection = chosen(row, prior)
  results = {}
  for k in sorted(set(selection.values())):
    r = media[k]
    t = monotonic()
    path = compiler.capture.file(w, phase, k, r)
    _, new, read_ms = compiler.capture.read_one((k, path, r["source"], r["receipt"], True))
    check(new == obs["records"][k], "Repeated measurement changed")
    items, views, blocked = compiler.routing.route(k, r, new, compiler.SENSOR, compiler.routing.path_pin())
    values = items[name]
    check(
      views == row["inputs"][k]["claims"]
      and blocked == row["inputs"][k]["withheld"]
      and all(group.items[j] == v for j, v in values.items()),
      "Different repeated binding",
    )
    elapsed = round(monotonic() - t, 5)
    impact = None
    if values and len(group.items) > len(values):
      impact = reintroduction.measure(group, stamp, values)
    results[k] = dict(original=r["source"], read_ms=read_ms, read_and_bind_s=elapsed, items=len(values), rebuild=impact)
    print(name, phase, k, len(values), elapsed, flush=True)
  return dict(
    format="texsys.duty.marginal/1", prior=older, source=pin, policy=policy, selection=selection, actual=results
  )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("phase", choices=compiler.PHASES)
  p.add_argument("study", choices=compiler.STUDIES)
  p.add_argument("release")
  p.add_argument("policy")
  a = p.parse_args()
  w = a.home.resolve()
  report = measure(w, a.phase, a.study, a.release, a.policy)
  print(seal(w / "release" / a.study / (a.phase + "-cost.json"), report), flush=True)
