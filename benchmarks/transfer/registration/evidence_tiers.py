"""Produce separate, versioned assessments for declarations, full paired hardware and individual hands."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from time import monotonic
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import registered_inputs as strict  # noqa:E402
from registered_inputs import (  # noqa:E402
  PHASES,
  file_sha,
  signed,
  firmware,
  check,
  seal,
  study,
  traced,
  cluster,
  pairing,
  fingerprint,
)
import handed  # noqa:E402

OLD = "sha256:2a58d5f06432d8090ca45405e5263be9e7200ba7f61788442985893fc465e7dc"
FIRST = "sha256:2fc130bee27eea9503ae3f8b8e5c4272390d740b46f3cdc66f1ae2430aad001c"
SCOPES = ("declared", "paired")


def policy(w):
  core = signed(w / "issuer.json", OLD)
  check(strict.policy(w) == core, "Changed task compiler")
  return dict(
    version="37.1.0",
    engine=core["engine"],
    strict=OLD,
    dev=FIRST,
    files={
      p.name: file_sha(p)
      for p in (
        Path(__file__),
        HERE / "tiers.md",
        Path(handed.__file__),
        pairing.APP / "test_handed.py",
        HERE / "test_tiers.py",
      )
    },
    pitches=list(map(list, handed.PITCHES)),
  )


def collect(meta, boards, errors):
  try:
    dims, options, issues = handed.v.layouts(meta)
  except handed.Missing as err:
    return dict(issues=dict(layout=str(err)), skipped={}, declared=None, paired=None)
  total = sum(map(len, options))
  declared = None
  notes = {}
  if issues or not options:
    notes["declared"] = "unreadable_variant"
  elif total > 4096 or len(options) > 32:
    notes["declared"] = "variant_limit"
  else:
    declared = handed.compress(sorted(options), dims)
  if errors:
    notes["paired"] = "candidate_read_error"
    physical = None
  elif not boards:
    notes["paired"] = "no_registered_origins"
    physical = None
  else:
    physical = handed.admitted(meta, options, boards, dims)
    if not physical["items"]:
      notes["paired"] = "ambiguous" if physical["withheld"] else "no_supported_correspondence"
  return dict(issues=notes, skipped=issues, declared=declared, paired=physical)


def project(w, phase, base, plan):
  check(phase != "dev" or base == FIRST, "Unregistered calibration")
  previous = signed(w / "release" / (phase + ".json"), base)
  check(previous["phase"] == phase and previous["policy"] == OLD, "Wrong source")
  d = signed(w / "joined" / (phase + ".json"), previous["inputs"])
  check(d["phase"] == phase and d["plan"] == strict.METHOD, "Wrong earlier projection")
  links, configs = firmware.cohort(w, pairing.POOL, phase)
  paths, info = pairing.recover(w, phase, d["views"])
  check(info == d["positions"] and configs.keys() == d["records"].keys(), "Source or membership drift")

  def load_source(key):
    return signed(w / "boards" / phase / key[7:] / "layout.json", info[key]["source"])

  contacts = handed.attach(info, load_source)
  tasks = {x: {} for x in SCOPES}
  log = {}
  elapsed = {}
  for k, c in configs.items():
    start = monotonic()
    refs = links[c["guide"]]["documents"]
    files = sorted({v for i in refs for v in paths.get(i, {}).values()})
    plates = {key: contacts[key] for key in files if key in contacts}
    errors = [k for k in files if info[k]["status"] == "error"]
    m = firmware.view(w, c["source"]).get("metadata", {})
    result = collect(m, plates, errors)
    slots = {}
    for side, scope, asset in [("all", "declared", dict(facts=result["declared"]))] + [
      (row["role"], "paired", row) for row in (result["paired"] or {}).get("items", [])
    ]:
      if not asset["facts"]:
        continue
      key = fingerprint([k, scope, side, c["source"]["raw"], asset.get("source")])
      check(key not in tasks[scope] and side not in slots, "Duplicate role")
      trace = dict(configuration=c["source"], expressions=fingerprint(m.get("layouts")))
      if scope == "paired":
        selected = asset["source"]
        trace.update(
          witness=fingerprint(asset),
          evidence=contacts[selected]["source"],
          physical=selected,
          guide=links[c["guide"]]["source"],
          views=d["views"],
        )
      slots[side] = key
      tasks[scope][key] = traced.material(study.SCOPE["family"], key, scope + "_" + side, asset["facts"], plan, trace)
    log[k] = dict(slots=slots, errors=errors, **result)
    elapsed[k] = round((monotonic() - start) * 1000, 5)
  return tasks, log, configs, previous, elapsed


def metrics(configs, previous, log, releases):
  cases = {}
  before = previous["group"]["entries"]
  by = {scope: r["entries"] for scope, r in releases.items()}
  for k, record in log.items():
    earlier = previous["joins"][k]
    prior = bool(earlier.get("key") in before and before[earlier["key"]].get("task"))
    usable = {
      role for role, slot in record["slots"].items() if by["declared" if role == "all" else "paired"][slot].get("task")
    }
    coupled = usable - {"all"}
    complete = "full" in coupled or {"left", "right"} <= coupled
    check(not complete or record["paired"]["compatible"], "Invalid complete assembly")
    cases[k] = dict(
      via=bool(configs[k]["prior"]),
      strict=prior,
      nominal="all" in usable,
      registered=complete,
      partial=bool(coupled) and not complete,
      roles=sorted(coupled),
    )
  layers = {}
  indices = {}

  def names(rows):
    return {tuple(configs[k]["name"]) for k in rows if configs[k]["name"]}

  for label in ("total", "via", "strict", "nominal", "registered", "partial"):
    rows = {k for k, row in cases.items() if label == "total" or row[label]}
    indices[label] = names(rows)
    layers[label] = dict(
      configurations=len(rows),
      products=len(indices[label]),
      architecture={
        axis: dict(Counter(configs[k]["declared"][axis] for k in rows)) for axis in ("split", "pins", "diode")
      },
    )
  v, s, n, a = map(indices.get, ("via", "strict", "nominal", "registered"))
  changes = dict(
    registered_only=len(a - s),
    lost=len(s - a),
    retained=len(a & s),
    new_to_via=len(a - v),
    combined=len(v | a),
    declared_only=len(n - (v | a)),
    paired_not_declared=len(a - n),
  )
  return dict(
    cases=cases,
    layers=layers,
    products=changes,
    blockers={k: dict(Counter(d["issues"][k] for d in log.values() if k in d["issues"])) for k in ("layout", *SCOPES)},
  )


def process(w, phase, pin, base, issued=None):
  plan = signed(w / "tiers.json", pin)
  check(policy(w) == plan, "Changed support rules")
  start = monotonic()
  items, ledger, configs, previous, elapsed = project(w, phase, base, pin)
  read = monotonic() - start
  root = w / "tiers"
  file = root / (phase + ".json")
  receipt = signed(file, issued) if issued else None
  forms = {}
  groups = {}
  costs = {}
  for scope in SCOPES:
    t = monotonic()
    g = cluster.Group(study, items[scope], root / scope / phase, plan["engine"])
    if issued:
      forms[scope] = receipt["releases"][scope]
      g.restored(forms[scope])
    else:
      forms[scope] = g.assemble()
    costs[scope] = round(monotonic() - t, 6)
    groups[scope] = g
    print(scope, forms[scope]["summary"], flush=True)
  summary = metrics(configs, previous, ledger, forms)
  out = dict(
    format="texsys.keyboard.scopes/1",
    phase=phase,
    previous=base,
    method=pin,
    records=ledger,
    releases=forms,
    coverage=summary,
  )
  if issued:
    check(fingerprint(out) == fingerprint(receipt), "Changed re-evaluation")
    return groups, out
  token = seal(file, out)
  clock = root / (phase + "-time.json")
  if not clock.exists():
    seal(
      clock,
      dict(
        receipt=token, seconds=round(monotonic() - start, 5), measurement=round(read, 5), compilation=costs, ms=elapsed
      ),
    )
  print(token, summary["layers"], summary["products"], flush=True)
  check(not any(r["summary"].get("admission", {}).get("error") for r in forms.values()), "Compilation error")
  return groups, out


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("phase", choices=["freeze", *PHASES])
  p.add_argument("--method")
  p.add_argument("--base")
  args = p.parse_args()
  root = args.home.resolve()
  if args.phase == "freeze":
    print(seal(root / "tiers.json", policy(root)))
  else:
    process(root, args.phase, args.method, args.base)
