"""Reconcile released source folders, declaration identities, claims and real marginal events.

The only accepted verdicts are the frozen releases. Products, source groups, file readings,
aliases, tasks, equivalence classes and physical scope have separate denominators.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from pathlib import PurePosixPath
from statistics import median

from trials import demand, identity, canonical, digest

SOURCE = "transfer-38/"
POLICY = "sha256:17a3cee13e949c3354f83cb5ed856e3df50db344c826e565fdf9ae85444971dd"
INPUT = "sha256:bfee7a544c6f8750c665ce4ca15bebbda3e3bc478d6f3a4d43e780dddd3f4829"
URLS = "sha256:d42dbcf313a72db370c77c548a73e4b9359ff62cd27a726a7a03a70db05a86ae"
PHASE = {"dev": ("guides", "archives", "same"), "first": ("first",), "second": ("second",)}
SCOPES = {"central", "clearance", "declared", "dualfeed", "joint", "paired"}
KINDS = ("keyboard", "publication")


def stamp(row):
  return digest(canonical(row))


def stages(rows):
  return dict(
    n=len(rows),
    routed=sum(bool(x.get("routes") or x.get("routed")) for x in rows),
    observed=sum(d["observed"] for d in rows),
    solved=sum(d["solved"] for d in rows),
    issued=sum(bool(d["tasks"]) for d in rows),
    clean=sum(d["admission"] == "pass" for d in rows),
    admission=dict(Counter(d["admission"] for d in rows)),
  )


def form(v):
  return (v["family"], identity(v["form"]))


def validate_shard(raw, prior, issued):
  rows = issued["rows"]
  tasks = issued["tasks"]
  demand(raw.keys() == rows.keys() == prior["results"].keys(), "Source omitted or added")
  demand(prior["run"]["status"] == "complete" and prior["run"]["ms"] == issued["old_wall_ms"], "Missing comparator")
  for k, r in rows.items():
    before = prior["results"][k]
    g = raw[k]
    demand(
      r["stage"] == g["stage"]
      and r["kind"] == g["kind"]
      and r["origin"] == g["key"]
      and r["notes"] == g["notes"]
      and r["files"] == len(g["files"])
      and r["labels"] == before["roles"]
      and r["labels"].keys() == g["files"].keys()
      and not r["product_release"],
      "Wrong population or scope",
    )
    demand(
      r["old"] == before["admission"]
      and {t for t in r["tasks"] if t.startswith("base/")} == {"base/" + t for t in before["tasks"]},
      "Rewritten baseline",
    )
    demand(
      r["verified"] == bool(r["tasks"])
      and (not r["tasks"] or r["routed"] and r["observed"] and r["solved"])
      and len(set(r["tasks"])) == len(r["tasks"])
      and all(k in tasks[t]["groups"] for t in r["tasks"]),
      "Broken directory link",
    )
    expected = (
      "error" if r["errors"] else "fail" if before["admission"] == "fail" else "pass" if r["tasks"] else "indeterminate"
    )
    demand(r["admission"] == expected, "Unreconciled group status")
    configs = r["configurations"]
    demand(
      configs.keys() == {n for n, f in g["files"].items() if f["name"].endswith("/keyboard.json")}, "Lost configuration"
    )
    for n, c in configs.items():
      demand(
        g["kind"] == "keyboard"
        and c["source"] == g["files"][n]["sha"]
        and c["product"] == g["notes"].get("product", c["product"])
        and set(c["prior"]) <= set(r["tasks"])
        and all(t.startswith("base/declaration/") for t in c["prior"]),
        "Unlinked configuration",
      )
      demand(
        c["roles"].keys() <= {"all", "full", "left", "right"}
        and all(
          t in r["tasks"] and tasks[t]["scope"] == ("declared" if tag == "all" else "paired")
          for tag, t in c["roles"].items()
        )
        and c["complete"] == ("full" in c["roles"] or {"left", "right"} <= c["roles"].keys()),
        "Misattributed keyboard scope",
      )
    for tag, c in r["claims"].items():
      cuts = c["tasks"]
      demand(
        g["kind"] == "publication"
        and {c["source"]} == {v["sha"] for v in g["files"].values()}
        and all(
          name in ("central", "dualfeed", "joint") and t in r["tasks"] and tasks[t]["scope"] == name
          for name, t in cuts.items()
        )
        and ("joint" not in cuts or {"dualfeed", "central"} <= cuts.keys())
        and identity(c["trace"])
        and tag,
        "Unlinked publication",
      )
    for records in r["media"].values():
      demand(records.keys() <= {v["sha"] for v in g["files"].values()}, "Reading from outside a group")
  for t, v in tasks.items():
    rep = tasks[v["representative"]]
    name = PurePosixPath(v["package"])
    demand(
      v["groups"]
      and all(t in rows[k]["tasks"] for k in v["groups"])
      and v["scope"] in SCOPES | {"base"}
      and t == v["scope"] + "/" + v["task"]
      and v["representative"] == rep["representative"]
      and v["package"] == rep["package"]
      and not name.is_absolute()
      and ".." not in name.parts
      and identity(v["contract"])
      and (v["scope"], form(v)) == (rep["scope"], form(rep)),
      "Unattested representative",
    )
  values = list(rows.values())
  after = stages(values)
  first = sum(bool(r["tasks"]) for r in prior["results"].values())
  del after["n"]
  summary = dict(
    **after,
    groups=len(raw),
    with_files=sum(bool(r["files"]) for r in values),
    originals=first,
    added=after["issued"] - first,
    packages=len({v["package"] for v in tasks.values()}),
    tasks=len(tasks),
    decisions=len({form(v) for v in tasks.values()}),
    by_scope=dict(Counter(v["scope"] for v in tasks.values())),
  )
  summary["verified"] = summary.pop("issued")
  demand(summary == issued["summary"], "Results disagree with bound source ledger")
  return rows


def flags(c):
  return dict(
    prior=bool(c["prior"]),
    effective=bool(c["prior"] or c["roles"]),
    declared="all" in c["roles"],
    full=c["complete"],
    one_side=not c["complete"] and bool(c["roles"].keys() & {"left", "right"}),
  )


def count_evidence(values):
  return dict(
    n=len(values),
    **{k: sum(r[k] for r in values) for k in ("prior", "declared", "effective", "full", "one_side")},
    added=sum(r["effective"] and not r["prior"] for r in values),
    declaration_only=sum(r["declared"] and not r["full"] for r in values),
  )


def architecture(c):
  a = c["architecture"]
  yield "pins/" + a["wiring"]
  yield "split/" + a["split"]
  if a["options"] > 1:
    yield "multiple"
  if a["rotated"]:
    yield "rotated"
  if a["counts"]:
    n = max(a["counts"])
    yield "keys/" + ("1–20" if n <= 20 else "21–49" if n < 50 else "50–79" if n < 80 else "80+")
  else:
    yield "no_layout"


def keyboard(rows, registry, prior_names=()):
  configs = []
  named = {}
  views = defaultdict(list)
  roots = defaultdict(list)
  by_source = set()
  for key, r in rows.items():
    for c in r["configurations"].values():
      f = flags(c)
      configs.append(f)
      for a in architecture(c):
        views[a].append(f)
      by_source.add(c["source"])
      name = c["product"]
      if name:
        data = named.setdefault(tuple(name), dict.fromkeys(f, False))
        for part in f:
          data[part] |= f[part]
      if "known_root" in registry[key]["notes"]:
        roots["existing_root" if registry[key]["notes"]["known_root"] else "unseen_root"].append(f)
  earlier = set(prior_names)
  creators = {n[0] for n in earlier}
  return dict(
    configurations=count_evidence(configs),
    sources=len(by_source),
    names=count_evidence(list(named.values())),
    unnamed=sum(c["product"] is None for r in rows.values() for c in r["configurations"].values()),
    prior_names=len(earlier & named.keys()),
    new_names=count_evidence([f for k, f in named.items() if k not in earlier]),
    earlier_makers=sum(k[0] in creators for k in named),
    distinct_makers=len({k[0] for k in named}),
    architecture={a: count_evidence(values) for a, values in views.items()},
    roots={a: count_evidence(values) for a, values in roots.items()},
    association=dict(
      Counter(
        name + "/" + reason
        for row in rows.values()
        for c in row["configurations"].values()
        for name, reason in c["bindings"].items()
      )
    ),
    identities=[dict(manufacturer=k[0], product=k[1], **v) for k, v in sorted(named.items())],
  )


def publication(rows, registry):
  claims = {}
  docs = defaultdict(set)
  status = Counter()
  groups = defaultdict(list)
  for k, r in rows.items():
    src = registry[k]
    status[str(src["notes"].get("status", "acquired" if src["files"] else "unavailable"))] += 1
    groups[src["notes"].get("scope", src["notes"]["group"])].append(r)
    for f in src["files"].values():
      tags = docs[f["sha"]]
      if r["tasks"]:
        tags.add("any")
      if any(t.startswith("base/") for t in r["tasks"]):
        tags.add("prior")
    for x in r["claims"].values():
      tag = (x["source"], x["trace"])
      ref = dict(fact=x["fact"], duty=x["duty"], scopes=sorted(x["tasks"]))
      demand(claims.setdefault(tag, ref) == ref, "Duplicate claim has conflicting evidence")
      docs[x["source"]].add("observed")
      docs[x["source"]].update(x["tasks"])
  kinds = Counter(c["fact"]["kind"] for c in claims.values())
  return dict(
    received=sum(bool(r["files"]) for r in rows.values()),
    statuses=dict(status),
    distinct=len(docs),
    usable={
      k: sum(k in flags for flags in docs.values())
      for k in ("prior", "any", "observed", "central", "dualfeed", "joint")
    },
    additions=sum("any" in f and "prior" not in f for f in docs.values()),
    claims=len(claims),
    kinds=dict(kinds),
    obligations={k: sum(k in row["scopes"] for row in claims.values()) for k in ("dualfeed", "central", "joint")},
    origins={name: stages(group) for name, group in groups.items()},
  )


def workload(rows, raw, tasks, prior, seen=(), names=()):
  selected = {k: r for k, r in rows.items() if k in raw}
  new = [r for r in selected.values()]
  old = [prior[k] for k in selected]
  demand(len(selected) == len(raw) and len({r["kind"] for r in new}) == 1, "Mixed denominators")
  keys = {(raw[k]["batch"], t) for k, r in selected.items() for t in r["tasks"]}
  jobs = {k: tasks[k] for k in keys}
  before = {form(v) for v in jobs.values() if v["scope"] == "base"}
  all_forms = {form(v) for v in jobs.values()}
  effective = stages(new)
  history = stages(old)
  first = sum(bool(r["tasks"]) and not prior[k]["tasks"] for k, r in selected.items())
  failures = [(k, r) for k, r in selected.items() if not r["tasks"]]
  reasons = Counter()
  for k, r in failures:
    if not r["files"]:
      reasons["no_material"] += 1
    elif r["errors"]:
      reasons["runtime"] += 1
    elif not r["routed"]:
      reasons["not_routed"] += 1
    elif not r["observed"]:
      reasons["no_observation"] += 1
    elif not r["solved"]:
      reasons["no_solution"] += 1
    else:
      reasons["not_issued"] += 1
  demand(
    first + history["issued"] == effective["issued"] and sum(reasons.values()) + effective["issued"] == len(new),
    "Unexpected regression",
  )
  reads = defaultdict(Counter)
  for r in new:
    for n, c in r["media"].items():
      reads[n].update(d["status"] for d in c.values())
  report = dict(
    total=len(new),
    files=sum(r["files"] for r in new),
    received=sum(bool(r["files"]) for r in new),
    reads={n: dict(c) for n, c in reads.items()},
    original=history,
    current=effective,
    added=first,
    lost=0,
    task_count=len(jobs),
    base_tasks=sum(v["scope"] == "base" for v in jobs.values()),
    added_clean=sum(r["admission"] == "pass" and prior[k]["admission"] != "pass" for k, r in selected.items()),
    lost_clean=sum(r["admission"] != "pass" and prior[k]["admission"] == "pass" for k, r in selected.items()),
    groups_with_errors=sum(bool(r["errors"]) for r in new),
    issued_with_errors=sum(bool(r["errors"]) and bool(r["tasks"]) for r in new),
    distinct_files=len({f["sha"] for g in raw.values() for f in g["files"].values()}),
    packages=len({(n, v["package"]) for (n, _), v in jobs.items()}),
    classes=len(all_forms),
    base_classes=len(before),
    added_classes=len(all_forms - before),
    past_classes=len(all_forms & set(seen)),
    new_classes=len(all_forms - set(seen)),
    decisions=len({v["contract"] for v in jobs.values()}),
    by_family=dict(Counter(v["family"] for v in jobs.values())),
    by_scope=dict(Counter(v["scope"] for v in jobs.values())),
    by_engine={
      s: dict(
        tasks=sum(v["scope"] == s for v in jobs.values()),
        classes=len({form(v) for v in jobs.values() if v["scope"] == s}),
        novel=len({form(v) for v in jobs.values() if v["scope"] == s} - set(seen)),
      )
      for s in sorted(SCOPES | {"base"})
    },
    blocked=dict(reasons),
    issues=dict(Counter(t for _, r in failures for t in r["issues"])),
    runtime=dict(Counter(t for r in new for t in r["errors"])),
    specific_implementations=0,
    manual_edits=0,
    expert_seconds=None,
    released_products=0,
  )
  if new[0]["kind"] == "keyboard":
    report["keyboard"] = keyboard(selected, raw, names)
  else:
    report["publication"] = publication(selected, raw)
  return report


def measured_pairs(groups, phase):
  for stage in PHASE[phase] if phase != "dev" else ("archives", "guides", "same"):
    for kind in KINDS:
      possible = sorted(
        (k for k, v in groups.items() if v["files"] and v["kind"] == kind and v["stage"] == stage),
        key=lambda k: stamp(["size/1", k]),
      )
      for j in range(0, min(len(possible) - 1, 10), 2):
        left, right = possible[j : j + 2]
        portion = min(groups[right]["files"], key=lambda n: stamp(["change/1", right, n]))
        yield f"{stage}-{kind}-{j // 2}", [left, right, portion]


def prices(events):
  answer = dict(
    n=len(events),
    status=dict(Counter(event["status"] for event in events)),
    timings={},
    with_task=0,
    with_new_class=0,
    originals_unchanged=0,
    no_error=0,
    added_equal=0,
    change_equal=0,
    retired=0,
    new_classes=0,
    events=[],
  )
  timed = []
  for r in events:
    if r["status"] == "error":
      demand(identity(r["log"]) and r["error"], "Incomplete event failure")
      continue
    a, b, n = r["inputs"]
    s = r["states"]
    demand(
      s.keys() == {"one", "cold", "change", "add", "fresh"}
      and all(
        not e["product_release"]
        and e["elapsed"] >= 0
        and identity(e["receipt"])
        and identity(e["content"])
        and e["groups"].keys() == ({a} if key == "one" else {a, b})
        for key, e in s.items()
      ),
      "Marginal event membership",
    )
    x = s["add"]
    tail = s["change"]
    comparison = dict(
      added=x["content"] == s["cold"]["content"],
      invalidated=tail["content"] == s["fresh"]["content"] and tail["content"] != x["content"],
      no_error=not any(e["summary"]["admission"].get("error") for e in s.values()),
    )
    demand(
      comparison == r["comparison"] and r["status"] == ("ok" if all(comparison.values()) else "divergent"),
      "Lost divergence",
    )
    for src, dest in (("add", "cold"), ("change", "fresh")):
      m = s[src]
      c = s[dest]
      if m["content"] == c["content"]:
        demand(
          (m["forms"], m["summary"], m["groups"]) == (c["forms"], c["summary"], c["groups"]),
          "Conflicting same-content record",
        )
    added = len(set(x["forms"]) - set(s["one"]["forms"]))
    retired = len(set(x["forms"]) - set(tail["forms"]))
    stable = all(v["groups"][a] == s["one"]["groups"][a] for v in s.values())
    info = dict(
      inputs=[a, b, n],
      status=r["status"],
      with_task=bool(x["groups"][b]["tasks"]),
      new_classes=added,
      retired=retired,
      unchanged=stable,
      add_seconds=x["elapsed"],
      cold_seconds=s["cold"]["elapsed"],
      change_seconds=tail["elapsed"],
      fresh_seconds=s["fresh"]["elapsed"],
      new_reads=x["read"]["requests"] - x["read"]["reused"],
      reused=x["read"]["reused"],
    )
    answer["events"].append(info)
    answer["with_task"] += info["with_task"]
    answer["with_new_class"] += bool(added)
    answer["new_classes"] += added
    answer["retired"] += retired
    answer["originals_unchanged"] += stable
    for key, flag in (("no_error", "no_error"), ("change_equal", "invalidated"), ("added_equal", "added")):
      answer[key] += comparison[flag]
    timed.append(s)
  for label in ("one", "add", "cold", "change", "fresh"):
    if not timed:
      break
    samples = [s[label]["elapsed"] for s in timed]
    answer["timings"][label] = dict(
      n=len(samples),
      median=round(median(samples), 6),
      largest=max(samples),
      smallest=min(samples),
      sum=round(sum(samples), 6),
      old_median=round(median(s[label]["base_seconds"] for s in timed), 6),
    )
  return answer


def measure(index, phase, groups, token, engine):
  source = SOURCE + "cost/" + phase
  info = index.read(source + ".json")
  demand(
    info["phase"] == phase and info["sources"] == (None if phase == "dev" else token) and info["method"] == POLICY,
    "Incorrect timing cohort",
  )
  pairs = dict(measured_pairs(groups, phase))
  demand(pairs.keys() == info["measurements"].keys(), "Incomplete marginal comparison")
  items = defaultdict(list)
  for key, pair in pairs.items():
    target = index.read(source + "/" + key + ".json", info["measurements"][key])
    demand(
      target["method"] == POLICY
      and target["inputs"] == pair
      and all(v["engine"] == engine for v in target.get("states", {}).values()),
      "Different event",
    )
    items[key.rsplit("-", 1)[0]].append(target)
  return dict(seconds=info["seconds"], sources={k: prices(v) for k, v in items.items()})


def partition(index, book, phase, prior, decisions, previous, cache, old):
  root = SOURCE + "run/" + phase + ".json"
  s = index.read(root)
  demand(
    s["phase"] == phase
    and s["previous"] == previous
    and s["method"] == POLICY
    and s["prior"] == old
    and s["population"] == INPUT
    and s["cache"] == cache
    and s["complete"]
    and not s["errors"],
    "Open or unregistered stage",
  )
  inputs = {k: v for k, v in book["groups"].items() if v["stage"] in PHASE[phase]}
  expected = {r["batch"] for r in inputs.values()}
  demand(s["shards"].keys() == expected, "Missing cohort shard")
  existing = set()
  elapsed = s["elapsed"]
  for token in s["probes"]:
    x = index.read(SOURCE + "partial/" + identity(token)[7:] + ".json", token)
    demand(
      x["method"] == POLICY
      and x["stage"] == phase
      and x["cache"] == cache
      and not existing & x["new"].keys()
      and all(s["shards"].get(name) == pin for name, pin in x["new"].items()),
      "Stale partial experiment",
    )
    existing.update(x["new"])
    elapsed += x["seconds"]
  sources = {}
  rows = {}
  tasks = {}
  stamps = []
  timing = {}
  for name, pin in s["shards"].items():
    shard = index.read(SOURCE + "run/shards/" + name + ".json", pin)
    ref = prior["receipts"][name]
    demand(
      shard["prior"] == ref and shard["cache"] == cache and shard["phase"] == name and shard["policy"] == POLICY,
      "Shard policy drift",
    )
    compare = index.read(SOURCE + "prior/" + name + ".json", ref)
    demand(compare["method"] == prior["deployed"] and compare["inputs"] == INPUT, "Prior uses other raw sources")
    members = {k: inputs[k] for k in book["batches"][name]}
    data = validate_shard(members, compare, shard)
    demand(not rows.keys() & data.keys(), "Repeated folder")
    rows.update(data)
    sources.update(compare["results"])
    tasks.update({(name, t): v for t, v in shard["tasks"].items()})
    clocks = shard["timing"]
    demand(
      clocks["human_seconds"] is None and clocks["base"]["mode"] == "snapshot" and clocks["read"]["prior"] == cache,
      "Unaccounted manual or cached work",
    )
    for v in shard["tasks"].values():
      if v["scope"] != "base":
        demand(v["scope"] in decisions and shard["components"][v["scope"]], "Missing component")
        stamps.append(decisions[v["scope"]])
    timing[name] = dict(
      previous_seconds=shard["old_wall_ms"] / 1000,
      with_prior_seconds=shard["elapsed"],
      read_seconds=clocks["read"]["seconds"],
      reads=clocks["read"]["requests"],
      reused=clocks["read"]["reused"],
      build_seconds=clocks["elapsed"],
      per_scope={n: v["seconds"] for n, v in clocks["scopes"].items()},
    )
  demand(rows.keys() == inputs.keys(), "Missing folder")
  pin = index.inputs[root]
  return dict(
    raw=inputs,
    rows=rows,
    tasks=tasks,
    baseline=sources,
    timing=timing,
    receipt=pin,
    source=root,
    seconds=round(elapsed, 6),
    evaluators=dict(Counter(stamps)),
  )


def slices(run, seen=(), names=()):
  reports = {}
  paid = run["timing"]
  raw = run["raw"]
  by_scope = defaultdict(dict)
  for k, r in raw.items():
    by_scope[(r["stage"], r["kind"])][k] = r
  for (stage, kind), subset in sorted(by_scope.items()):
    info = workload(run["rows"], subset, run["tasks"], run["baseline"], seen, names)
    reports[stage + "-" + kind] = dict(stage=stage, kind=kind, **info)
  return dict(
    seconds=run["seconds"],
    source=run["source"],
    receipt=run["receipt"],
    parts=reports,
    clocks=paid,
    previous_seconds=round(sum(t["previous_seconds"] for t in paid.values()), 6),
    with_prior_seconds=round(sum(t["with_prior_seconds"] for t in paid.values()), 6),
    reads=sum(t["reads"] for t in paid.values()),
    reused=sum(t["reused"] for t in paid.values()),
    evaluators=run["evaluators"],
  )


def report(index, *, phases=tuple(PHASE), cost=True):
  demand(tuple(phases) == tuple(PHASE)[: len(phases)], "Only sealed prefixes may be reported")
  meta = index.read(SOURCE + "method.json", POLICY)
  book = index.read(SOURCE + "population.json", INPUT)
  urls = index.read(SOURCE + "origins.json", URLS)
  acquisition = index.read(SOURCE + "transfer-clock.json")
  preparation = index.read(SOURCE + "intake-clock.json")
  demand(
    acquisition["receipt"] == URLS and preparation["population"] == INPUT and meta["population"] == INPUT,
    "Changed inventory",
  )
  policy = meta["compiler"]
  deployments = policy["engines"]
  demand(
    deployments.keys() == SCOPES
    and len(set(deployments.values())) == 5
    and deployments["declared"] == deployments["paired"],
    "Wrong tool set",
  )
  past = index.read(SOURCE + "prior.json")
  demand(
    past["inputs"] == INPUT
    and past["deployed"] == policy["portfolio"]
    and past["receipts"].keys() == book["batches"].keys()
    and past["code"] == meta["scripts"]["before.py"],
    "Wrong baseline cohort",
  )
  demand(
    Counter(k for keys in book["batches"].values() for k in keys) == Counter(book["groups"].keys()), "Duplicate source"
  )
  bank = index.read(SOURCE + "sample-bank/index.json")
  demand(bank["identity"] == meta["reader"] and bank["parent"] is None, "Different reader bank")
  output = dict(
    policy=POLICY,
    engine=stamp(policy),
    version=policy["version"],
    domains=KINDS,
    scope=deployments,
    population=INPUT,
    old_engine=past["deployed"],
    previous_seconds=past["elapsed"],
    workers=past["workers"],
    acquisition=acquisition,
    preparation=preparation,
    addresses=len(urls["records"]),
    initial=dict(seconds=bank["elapsed"], counts=bank["counts"], workers=bank["workers"]),
    phases={},
    specific_implementations=0,
    manual_edits=0,
    expert_seconds=None,
    released_products=0,
  )
  previous = None
  seen = set()
  names = set()
  opened = {}
  held = set()
  earlier = set()
  for phase in phases:
    run = partition(
      index,
      book,
      phase,
      past,
      deployments,
      previous,
      index.inputs[SOURCE + "sample-bank/index.json"] if phase == "dev" else None,
      index.inputs[SOURCE + "prior.json"],
    )
    current = slices(run, seen, names)
    if cost:
      current["cost"] = measure(index, phase, run["raw"], run["receipt"], output["engine"])
    output["phases"][phase] = current
    previous = run["receipt"]
    current_ids = {r["notes"]["component"] for r in run["raw"].values() if "component" in r["notes"]}
    demand(not held & current_ids, "Leaking lineage")
    held.update(current_ids)
    cohort = {g["notes"]["group"] for g in run["raw"].values() if g["kind"] == "publication" and phase != "dev"}
    demand(not earlier & cohort, "Repeated operator between blind folds")
    earlier.update(cohort)
    seen.update(form(v) for v in run["tasks"].values())
    names.update(
      tuple(c["product"]) for r in run["rows"].values() for c in r["configurations"].values() if c["product"]
    )
    opened[phase] = run
  if len(opened) == len(PHASE):
    for label, subset in (("prospective", ("first", "second")), ("overall", tuple(PHASE))):
      merged = {
        key: {n: r for p in subset for n, r in opened[p][key].items()} for key in ("raw", "tasks", "baseline", "rows")
      }
      dev = opened["dev"]
      known = {form(v) for v in dev["tasks"].values()} if label == "prospective" else set()
      identities = (
        {tuple(c["product"]) for r in dev["rows"].values() for c in r["configurations"].values() if c["product"]}
        if label == "prospective"
        else set()
      )
      output[label] = {
        kind: workload(
          merged["rows"],
          {k: g for k, g in merged["raw"].items() if g["kind"] == kind},
          merged["tasks"],
          merged["baseline"],
          known,
          identities,
        )
        for kind in KINDS
      }
  if opened and "recovery" in past:
    import directory_history

    output["recovery"] = directory_history.compare(index, book, past)
  return output
