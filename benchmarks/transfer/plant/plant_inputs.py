"""Materialize a peak reserve problem for each eligible, nonduplicated and independently read duty scope."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from time import monotonic
import sys

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parents[2] / "tools/environment_factory"
sys.path[:0] = [str(HERE), str(TOOLS / "plant"), str(TOOLS / "scoped")]
import read_scopes as sensor  # noqa:E402
import plant_study as study  # noqa:E402
import cluster  # noqa:E402
from cluster import seal, read, check, file_sha, traced, fingerprint  # noqa:E402

STAGES = sensor.STAGES
DEV = "sha256:761dee7a7c084d6934adf2fd4c9b9ba11d7933ede62b23a873e3dda93b9b88f8"
ENGINE = "sha256:19a6d07b5b32f1763599e9f4ce26100110988f0e50449c88d270e4dbfb613a57"


def bind(w, phase, observed):
  path = w / "duties" / (phase + ".json")
  check(phase in STAGES and file_sha(path) == observed and (phase != "dev" or observed == DEV), "Unregistered reading")
  s = read(path)
  check(
    s["phase"] == phase
    and s["engine"] == ENGINE == fingerprint(s["method"])
    and s["method"] == sensor.locked()
    and s["previous"] == sensor.BEFORE,
    "Reader drift",
  )
  meta, prior = sensor.inputs(w, phase)
  check(meta.keys() == s["records"].keys() and s["summary"] == sensor.stats(s["records"]), "Missing paper")
  items = {}
  docs = {}
  for k, r in s["records"].items():
    a = meta[k]
    check(a["digest"] == r["source"] and r["status"] in {"pass", "indeterminate", "error"}, "Bad media")
    labels = []
    for scope, t in r.get("scopes", {}).items():
      if t["status"] != "pass":
        continue
      sub = t["requires"]
      check(
        r["source"]
        and r["status"] == "pass"
        and sub
        and all(
          u not in r["blocked"]
          and r["visual"][u]["match"]
          and r["cells"][u]["primary"]["text"] == r["cells"][u]["shadow"]["text"]
          for u in sub
        ),
        "Insufficient evidence for branch rating",
      )
      if a["canonical"] != k:
        continue
      tag = k + "-" + scope
      witness = {u: {f: r[f].get(u) for f in ("cells", "visual", "quantities")} for u in sub}
      items[tag] = traced.material(study.SCOPE["family"], r["source"], scope, t["values"], ENGINE, witness)
      labels.append(tag)
    docs[k] = dict(**a, prior=bool(prior["records"][k]["tasks"]), reading=r["status"], scopes=labels)
  return items, docs


def make(w, phase, root, observed, engine=None):
  items, docs = bind(w, phase, observed)
  return cluster.Group(study, items, root / phase, engine), docs


def coverage(docs, entries):
  def count(keys):
    rows = [docs[k] for k in keys]

    def attribute(f):
      selected = [r for r in rows if f(r)]
      return dict(media=len(selected), publications=len({r["publication"] for r in selected}))

    def task(r):
      return any(entries[u].get("task") for u in r["scopes"])

    return dict(
      attempted=attribute(lambda r: True),
      received=attribute(lambda r: r["digest"]),
      unique=sum(docs[k]["canonical"] == k for k in keys),
      prior=attribute(lambda r: r["prior"]),
      observed=attribute(lambda r: r["reading"] == "pass"),
      issued=attribute(task),
      gained=attribute(lambda r: not r["prior"] and task(r)),
      union=attribute(lambda r: r["prior"] or task(r)),
    )

  return dict(all=count(docs), novel=count([k for k, r in docs.items() if not r["old"]]), sources=docs)


def issue(w, root, phase, observed, policy, engine):
  start = monotonic()
  group, docs = make(w, phase, root, observed, engine)
  print("begin", phase, group.engine, len(group.items), flush=True)
  stamp = group.assemble()
  bound = coverage(docs, stamp["entries"])
  stats = [e["metrics"] for e in stamp["entries"].values() if e["admission"] == "pass"]
  outcomes = dict(
    optimum_modes=dict(Counter(str(m["plan"][4]) for m in stats)),
    failure_cheaper=sum(m["attacks"].get("outage", [m["value"]])[0] < m["value"] for m in stats),
    feeder_exclusions=sum("feeder" in m["attacks"] for m in stats),
    feasible=sum(m["count"] for m in stats),
  )
  record = dict(
    format="texsys.coldreserve.release/1",
    phase=phase,
    previous=sensor.BEFORE,
    engine=ENGINE,
    observed=observed,
    program=file_sha(Path(__file__)),
    policy=policy,
    group=stamp,
    coverage=bound,
    outcomes=outcomes,
  )
  print(
    seal(root / (phase + ".json"), record),
    stamp["summary"],
    bound["all"],
    outcomes,
    round(monotonic() - start, 4),
    flush=True,
  )
  return record


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("dest", type=Path)
  a = p.parse_args()
  issue(a.home.resolve(), a.dest.resolve(), "dev", DEV, None, None)
