"""Connect an anonymous board to a reproducible release and retain the complete original denominator."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from time import monotonic
import sys

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parents[2] / "tools/environment_factory"
sys.path[:0] = [str(HERE), str(TOOLS / "linkage"), str(TOOLS / "scoped")]
import panel_study as study  # noqa:E402
import cluster  # noqa:E402
import native_profiles as pcb  # noqa:E402
from cluster import seal, read, check, file_sha, traced, fingerprint  # noqa:E402

CONTROL = "sha256:8b7795824a1983ba930bf6835cb7531d51caac7a7effda38e0fe7603ec501d4f"
DEV = "sha256:385bbd18026a2dfc32dead861af6dcd3f7a6008eefb058425953ba66617e68f6"
DEV_NATIVE = "sha256:233ee849f36b0c4cf8150887ea0f6d2da6555e34ab7bf563c7e41345422c50e9"
STAGES = ("dev", "first", "second")


def binding(w, phase, native, observed, *, recheck=True):
  check(phase in STAGES, "Unknown batch")
  base = w / "geometry"
  g = base / (phase + ".json")
  q = w / "profiles" / (phase + ".json")
  check(
    file_sha(g) == observed and file_sha(q) == native and file_sha(base / "controls.json") == CONTROL,
    "Unregistered profile",
  )
  data = read(g)
  raw = read(q)
  cal = read(base / "controls.json")["tools"]
  check(
    data["phase"] == raw["phase"] == phase
    and data["native"] == native
    and data["control"] == CONTROL
    and data["previous"] == pcb.PREVIOUS
    and data["records"].keys() == raw["records"].keys(),
    "Changed observations",
  )
  check(
    raw["tool"] == cal["native"]
    and raw["engine"] == cal["reader"]
    and all(file_sha(TOOLS.parents[1] / k) == v for k, v in cal["files"].items()),
    "Unrecognised supplier",
  )
  if recheck:
    check(pcb.closure() == raw["tool"], "Changed reader")
    pool, old = pcb.baseline.confirmed(w, pcb.PREVIOUS, phase)
    paths, views = pcb.listing(w, pool, phase)
    check(paths == raw["paths"] and views.keys() == raw["records"].keys(), "Source mismatch")
    for key in views:
      folder = w / "profiles" / phase / key[7:]
      check(read(folder / "observed.json") == raw["records"][key], "Substituted trace")
      pcb.observation(folder, key, raw["engine"])
  else:
    check(file_sha(w / "before.json") == pcb.PREVIOUS, "Prior replaced")
    previous = read(w / "before.json")
    check(
      file_sha(w / "pool.json") == previous["pool"]
      and file_sha(w / "before" / (phase + ".json")) == previous["phases"][phase],
      "Changed registry",
    )
    pool = read(w / "pool.json")
    old = read(w / "before" / (phase + ".json"))
  raw_items = {}
  for k, row in data["records"].items():
    if row["status"] != "pass":
      continue
    check(row["audit"]["contract"] == fingerprint(row["facts"]), "Different envelope")
    raw_items[k] = traced.material(
      study.SCOPE["family"],
      k,
      "board_outline",
      row["facts"],
      CONTROL,
      dict(drawing=raw["records"][k]["record"], comparison=row["audit"]),
    )
  projects = {k: r for k, r in pool["entries"].items() if r["kind"] == "projects" and r["phase"] == phase}
  return raw_items, raw["paths"], projects, old, data


def projects_summary(paths, projects, old, data, entries):
  members = {}
  for k, v in projects.items():
    boards = set(paths.get(k, {}).values())
    ok = sorted(t for t in boards if t in entries and entries[t].get("task"))
    members[k] = dict(
      acquired=v["download"] == "acquired",
      has_media=bool(v["files"]),
      known_owner_or_file=v["prior_component"],
      group=v["component"],
      prior=bool(old["records"][k]["tasks"]),
      prior_status=old["records"][k]["admission"],
      profiles=len(boards),
      projected=sum("warning" in data["records"][b] for b in boards),
      read=len(boards & entries.keys()),
      issued=ok,
    )

  def cohort(items):
    return dict(
      projects=len(items),
      **{
        key: sum(bool(k[field]) for k in items)
        for key, field in [
          ("acquired", "acquired"),
          ("has_media", "has_media"),
          ("with_board", "profiles"),
          ("native", "projected"),
          ("read", "read"),
          ("with_task", "issued"),
          ("prior", "prior"),
        ]
      },
      newly=sum(bool(k["issued"]) and not k["prior"] for k in items),
      including_prior=sum(bool(k["issued"]) or k["prior"] for k in items),
      groups=len({k["group"] for k in items}),
      groups_issued=len({k["group"] for k in items if k["issued"]}),
      prior_error_issued=sum(k["prior_status"] == "error" and bool(k["issued"]) for k in items),
    )

  return dict(
    all=cohort(list(members.values())),
    novel=cohort([r for r in members.values() if not r["known_owner_or_file"]]),
    members=members,
  )


def make(w, phase, root, native, observed, engine=None, recheck=True):
  contents, paths, cohort, before, shapes = binding(w, phase, native, observed, recheck=recheck)
  group = cluster.Group(study, contents, root / phase, engine)
  return group, (paths, cohort, before, shapes)


def issue(w, root, phase, native, observed, policy, engine):
  t = monotonic()
  group, joins = make(w, phase, root, native, observed, engine)
  print("begin", phase, group.engine, len(group.items), flush=True)
  signature = group.assemble()
  admission = projects_summary(*joins, signature["entries"])
  metrics = [e["metrics"] for e in signature["entries"].values() if e["admission"] == "pass"]
  extras = dict(
    rectangular_impossible=sum(r["box"] is None for r in metrics),
    nesting_gain=sum(r["box"] is not None and r["box"][0] > r["value"] for r in metrics),
    turns=dict(Counter(str(r["plan"][0]) for r in metrics)),
  )
  response = dict(
    format="texsys.twinpanel.release/1",
    phase=phase,
    control=CONTROL,
    program=file_sha(Path(__file__)),
    policy=policy,
    native=native,
    geometry=observed,
    prior=pcb.PREVIOUS,
    group=signature,
    coverage=admission,
    geometry_outcomes=extras,
  )
  dest = root / (phase + ".json")
  print(seal(dest, response), signature["summary"], admission["all"], extras, round(monotonic() - t, 3), flush=True)
  return response


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("dest", type=Path)
  a = p.parse_args()
  issue(a.home.resolve(), a.dest.resolve(), "dev", DEV_NATIVE, DEV, None, None)
