"""Retain all eligible configurations and bind the existing indexed-head task to independently witnessed sites."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
import sys
from time import monotonic

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import pairing  # noqa:E402
from pairing import signed, check, firmware, PHASES, file_sha  # noqa:E402
import registered_study as study  # noqa:E402
import cluster  # noqa:E402
from cluster import seal, traced, fingerprint  # noqa:E402


METHOD = "sha256:26c6a81cda265fb4c624b412ac24306c8f50aa5fade7f8330ae3faf394a2b926"
DEV = "sha256:e7d58f90ee414483543f42be0ed01193b2c8ca7cd4e4893785072c78d4d912a7"


def policy(w):
  check(signed(w / "pairing.json", METHOD) == pairing.program(), "Identity rules changed")
  return dict(
    format="texsys.registered.tasks/1",
    pairing=METHOD,
    program=file_sha(Path(__file__)),
    packaging=file_sha(Path(cluster.__file__)),
    development=DEV,
    tests=file_sha(pairing.APP / "test_registered_study.py"),
    engine=cluster.Group(study, {}, w / "empty").engine,
  )


def examples(phase, records, bindings, configs, links, positions, paths, source):
  check(records.keys() == configs.keys(), "Lost configuration")
  items = {}
  joins = {}
  for q, m in configs.items():
    r = records[q]
    docs = links[m["guide"]]["documents"]
    raw = {board for uid in docs for board in paths.get(uid, {}).values()}
    check(r["available"] == len(raw) and m["phase"] == phase, "Candidate pool drift")
    errors = sorted(k for k in raw if positions[k]["status"] == "error")
    if r["status"] != "pass" or errors:
      joins[q] = dict(
        status="error" if errors else r["status"],
        reason="candidate_read_error" if errors else r["reason"],
        errors=errors,
      )
      continue
    k = r["selected"]
    check(
      k in raw
      and len(r["matches"]) == 1
      and k == r["matches"][0]["source"]
      and r["binding"]["source"] == positions[k]["source"]
      and r["binding"]["firmware"] == m["source"]["view"],
      "Selection changed",
    )
    origins = sorted(uid for uid in docs if k in paths.get(uid, {}).values())
    entry = dict(
      guide=links[m["guide"]]["source"],
      physical=k,
      firmware=m["source"]["raw"],
      evidence=r["binding"],
      sources=origins,
      segment=bindings,
    )
    slot = fingerprint([q, k, entry["firmware"]])
    check(slot not in items, "Configuration collision")
    items[slot] = traced.material(study.SCOPE["family"], slot, "registration", r["facts"], source, entry)
    joins[q] = dict(status="pass", key=slot, choice=k, projects=origins, transforms=r["matches"][0]["transforms"])
  return items, joins


def stats(joins, configs, stamp):
  rows = stamp["entries"]
  check({r["key"] for r in joins.values() if "key" in r} == rows.keys(), "Lost compilation")
  tasks = {k for k, z in joins.items() if "key" in z and rows[z["key"]].get("task")}

  def products(keys):
    return {tuple(configs[k]["name"]) for k in keys if configs[k]["name"]}

  prior = {k for k, x in configs.items() if x["prior"]}
  by_name = products(tasks)
  earlier = products(prior)
  counts = Counter()
  probes = Counter()
  for k, z in joins.items():
    r = rows[z["key"]] if "key" in z else z
    if k in tasks:
      probes.update(r["metrics"]["tests"])
      counts["issued"] += 1
    else:
      counts[r.get("blocker") or r.get("reason") or "unknown"] += 1
  return dict(
    total=len(joins),
    products=len(products(joins)),
    eligible=len(rows),
    verified=len(tasks),
    earlier_configurations=len(prior),
    incremental_configurations=len(tasks - prior),
    earlier_products=len(earlier),
    matched_products=len(by_name),
    new_products=len(by_name - earlier),
    union_products=len(earlier | by_name),
    boards=len({joins[k]["choice"] for k in tasks}),
    projects=len({a for k in tasks for a in joins[k]["projects"]}),
    rotations=dict(Counter(str(joins[k]["transforms"]) for k in tasks)),
    declared={c: dict(Counter(configs[k]["declared"][c] for k in tasks)) for c in ("split", "pins", "diode")},
    reasons=dict(counts),
    checks=dict(probes),
  )


def observe(w, phase, source, again=True):
  check(phase != "dev" or source == DEV, "Unknown development release")
  d = signed(w / "joined" / (phase + ".json"), source)
  check(d["plan"] == METHOD and d["phase"] == phase, "Unrecognized association")
  links, configs = firmware.cohort(w, pairing.POOL, phase)
  table = signed(w / "boards" / (phase + ".json"), d["views"])
  paths, boards = table["links"], d["positions"]
  if again:
    new_paths, new_data = pairing.recover(w, phase, d["views"])
    check(paths == new_paths and boards == new_data, "Different sources")
    for name, config in configs.items():
      check(
        fingerprint(pairing.attach(w, config, paths, boards, links)) == fingerprint(d["records"][name]),
        "Different coupling",
      )
  items, joins = examples(phase, d["records"], d["views"], configs, links, boards, paths, METHOD)
  return items, joins, configs


def issue(w, phase, source, program, snapshot=None):
  control = signed(w / "issuer.json", program)
  check(policy(w) == control, "Changed evaluator")
  t = monotonic()
  items, joins, configs = observe(w, phase, source, not snapshot)
  read_time = monotonic() - t
  root = w / "release"
  g = cluster.Group(study, items, root / phase, control["engine"])
  path = root / (phase + ".json")
  if snapshot:
    card = signed(path, snapshot)
    check(card["policy"] == program and source == card["inputs"] and card["joins"] == joins, "Different registration")
    stamp = card["group"]
    g.restored(stamp)
    check(stats(joins, configs, stamp) == card["coverage"], "Wrong cohort counts")
    return g, card
  result = g.assemble()
  out = dict(
    format="texsys.registered.release/1",
    phase=phase,
    inputs=source,
    policy=program,
    joins=joins,
    group=result,
    coverage=stats(joins, configs, result),
  )
  token = seal(path, out)
  clock = root / (phase + "-time.json")
  if not clock.exists():
    seal(clock, dict(release=token, confirmation=round(read_time, 5), elapsed=round(monotonic() - t, 5)))
  print(token, result["summary"], out["coverage"], flush=True)
  check(not result["summary"].get("admission", {}).get("error"), "Compilation errors")
  return g, out


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("phase", choices=["freeze", *PHASES])
  p.add_argument("--inputs")
  p.add_argument("--issuer")
  args = p.parse_args()
  home = args.home.resolve()
  if args.phase == "freeze":
    print(seal(home / "issuer.json", policy(home)))
  else:
    issue(home, args.phase, args.inputs, args.issuer)
