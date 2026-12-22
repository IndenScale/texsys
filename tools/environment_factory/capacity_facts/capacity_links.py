"""Turn an explicit local duty into a provenance-bound planning question. No filename selectors."""

from __future__ import annotations
from collections import defaultdict
from fractions import Fraction
from math import ceil, floor
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "collection"), str(HERE.parent / "scoped")]
import assemble as full  # noqa:E402
from file_policy import BENCH, check, read, file_sha, fingerprint, power, traced, cluster, selective, dump  # noqa:E402
import cabinet_study as layout  # noqa:E402
import scope_scan as scanner  # noqa:E402
import scope_power as rules  # noqa:E402
import trial_set  # noqa:E402

MODELS = {**power.STUDIES, "joint": full.MODELS["joint"], "cabinet": layout}
BASE = "sha256:2d8b52141d667ead8ae3492b5dc0abffd0cc9e4409c8d0da6500a71338e326ce"
COLLECTION = "sha256:14f36fbeab12caf58a9daa95c7c789c551c19776556a56eb1f62a020d48604ad"
__all__ = [
  "check",
  "dump",
  "read",
  "file_sha",
  "fingerprint",
  "full",
  "MODELS",
  "scanner",
  "cluster",
  "traced",
  "trial_set",
]


def checked(path, pin):
  check(not path.is_symlink() and file_sha(path) == pin, "Historical assignment changed")
  return read(path)


def fixtures():
  root = BENCH / "evidence/transfer-38/run"
  first = checked(root / "dev.json", BASE)
  eligible = {}
  for page, tok in first["shards"].items():
    if not page.startswith("archives-"):
      continue
    cohort = checked(root / ("shards/" + page + ".json"), tok)
    for row in cohort["rows"].values():
      for k, v in row["claims"].items():
        if v["fact"]["kind"] != "equipment" or "dualfeed" not in v["tasks"]:
          continue
        old = cohort["tasks"][v["tasks"]["dualfeed"]]
        facts = v["fact"]
        check(
          facts["stress_w"] == ceil(Fraction(*facts["rated_w"]) + Fraction(*facts["half_step_w"])), "Not a bound demand"
        )
        item = dict(witness=k, fact=facts, source=v["source"], evidence=v["trace"], contract=old["contract"])
        check(eligible.setdefault(k, item) == item, "Conflicting peak")
  ranks = sorted(eligible, key=lambda k: (eligible[k]["fact"]["stress_w"], k))
  check(len(ranks) > 1, "Missing reference population")
  points = [len(ranks) - 1, (len(ranks) - 1) * 4 // 5]
  return dict(release=BASE, n=len(ranks), ranks=points, anchors=[eligible[ranks[i]] for i in points])


def freeze():
  old = full.freeze()
  check(fingerprint(old) == COLLECTION, "Earlier engine changed")
  files = [
    HERE / p for p in ("scope_power.py", "scope_scan.py", "scope_rules.toml", "capacity_links.py", "capacity.py")
  ]
  return dict(
    format="texsys.capacity.compiler/1",
    base=COLLECTION,
    programs=trial_set.programs(files),
    fixtures=fixtures(),
    joint=old["joint"],
    delivery=old["delivery"],
    engines={k: traced.policy(traced.Driver(m, [])) for k, m in MODELS.items()},
  )


def service(v, control):
  step = Fraction(*v["half_step_w"])
  w = v["watts"]
  if v["role"] == "it":
    duty = dict(kind="facility", rated_w=[w, 1], half_step_w=v["half_step_w"], stress_w=ceil(w + step))
    return {k: power.bind(k, duty) for k in power.STUDIES}
  check(v["role"] == "rack" and v["unit"] == "kw" and v["relation"] == "ceiling", "Not a cabinet ceiling")
  return {
    "cabinet": dict(
      ceiling_w=w,
      half_step_w=v["half_step_w"],
      budget_w=floor(w - step),
      draw_w=[r["fact"]["stress_w"] for r in control["anchors"]],
    )
  }


def evidence(result, item):
  r = result["record"]
  v = item["values"]
  observations = [r["observations"][i] for i in item["observations"]]
  check(
    observations and item["scope"] == list(rules.group(v)) and observations[0]["values"] == v, "Unbound power statement"
  )
  for m in observations:
    other = m["values"]
    check(
      m["status"] == "pass"
      and m["reason"] is None
      and m["optical"]["match"] is True
      and m["optical"]["text"] == m["primary"]["text"] == m["secondary"]["text"]
      and m["printed"]
      and 1 <= m["page"] <= r["pages"]
      and rules.group(other) == rules.group(v)
      and all(other[n] == v[n] for n in ("watts", "half_step_w", "relation")),
      "Invalid local evidence",
    )
  return dict(source=result["sha"], scope=item["scope"], condition=v, locations=observations)


def project(plan, scans, policy):
  groups = defaultdict(list)
  for name, entry in sorted(plan["groups"].items()):
    for h in entry["read"].get("schedule", {}):
      groups[h].append(name)
  check(groups.keys() == scans.keys(), "Lost or foreign scan")
  items = {s: {} for s in MODELS}
  attached = {s: {} for s in MODELS}
  claims = {}
  method = fingerprint(policy)
  for token, addresses in sorted(groups.items()):
    scan = scans[token]
    r = scan["record"]
    check(token == scan["sha"] and (scan["status"] == "pass") == bool(r["facts"]), "Broken measurement")
    if scan["status"] != "pass":
      continue
    check(rules.combine(r["observations"]) == (r["facts"], r["blocked"]), "Overridden ambiguity")
    for row in r["facts"]:
      origin = evidence(scan, row)
      roles = service(row["values"], policy["fixtures"])
      if "cabinet" in roles:
        origin["loads"] = fingerprint(policy["fixtures"])
      marker = fingerprint(origin)
      label = "P" + token[7:] + "-" + marker[7:31]
      check(label not in claims, "Overlapping evidence")
      for n, obs in roles.items():
        family = MODELS[n].SCOPE["family"]
        items[n][label] = traced.material(family, token, n + "/" + marker, obs, method, origin)
        attached[n][label] = addresses
      claims[label] = dict(
        trace=marker,
        source=token,
        groups=addresses,
        scope=row["scope"],
        values=row["values"],
        observations=row["observations"],
        roles=sorted(roles),
      )
  return items, attached, claims


def deliver(folder, name, items, policy, previous):
  if name != "cabinet":
    return full.release_index.deliver(folder, name, items, policy, previous)
  home = folder / name
  g = cluster.Group(layout, items, home, policy["engines"][name])
  old = None
  if previous:
    ref = read(previous / name / "record.json")["release"]
    if ref:
      old = previous / name / "batch", ref
  run = selective.build(g.driver, g.src, g.result, g.engine, policy["delivery"], old) if items else {}
  stamp = g.assemble(False)
  check(run.get("content") == stamp["release"], "Cabinet release drift")
  dump(home / "record.json", stamp)
  return stamp, run
