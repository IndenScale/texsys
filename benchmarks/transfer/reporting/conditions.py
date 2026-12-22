"""Check URL cohorts, byte-level overlap, scoped decisions, independent failures and change replay."""

from collections import Counter, defaultdict
from statistics import median

import directories
from trials import digest, canonical, demand, identity

ROOT = "transfer-45/"
POLICY = "sha256:5a229710dd2e4039488cc5c7fdf86773a1e97a3818f0e0c30282593bbd311b6f"
TIMING = "sha256:ed5396a1799cc2bd6956b9ecf44f7cc1c3b3b862717a75ac2bc383baf55a7300"
SEALS = {
  "dev": "sha256:9ccace172537b078d934db3979152995e2f956ae8fe85d62b0c748019010bbd0",
  "first": "sha256:25e0bf9b86c2c256bd845f389028baa2658bd4ba3638ff051edf439bd8fe0b20",
  "second": "sha256:4e098ec235831a41260061a4044748a3d28229f6275aa40457fdcc41c35f0248",
  "review-a": "sha256:06da60a606e0b91f2cdbdbb0ee363ddfe48efff74e7ff4120d6374202696bf36",
  "review-b": "sha256:89b9019953e36a25cadc92604b6688619664efc544b113c9f097623887779e50",
}
COSTS = {
  "dev": "sha256:25f9a7aa1cf47807c452b062e75439a5c4a386871872065fb02a7d62817dd3da",
  "first": "sha256:ffa6104fad0d995f4d664ebf9e489978bbf6b32978a823cc4510a48173348759",
  "second": "sha256:3ba08aa7a1ebeb2524b3d438d8c3c42aad3a2e4d6b3eb6c48699ed801db89dd8",
}


def check_loss(result):
  demand(set(result) == {"reference", "alternative", "conservation", "nominal"}, "Incomplete counterfactual")
  for name, value in result.items():
    passed = name != "nominal"
    marks = value["rewards"]
    demand(
      value["normal"]
      and identity(value["decision"])
      and value["status"] == ("pass" if passed else "fail")
      and marks["reward"] == int(passed)
      and bool(value["violations"]) != passed
      and all("/after_loss_" in v for v in value["violations"]),
      "Loss of service went undetected",
    )
    if not passed:
      demand(not marks["at_bound"] and not marks["efficiency"], "Unqualified reward")
    elif name != "alternative":
      demand(marks["at_bound"] == 1, "Minimum count unconfirmed")


def review(obj, engines):
  detail = obj["index"]
  tasks, groups, claims = detail["tasks"], detail["groups"], detail["claims"]
  records = obj["records"]
  demand(
    not detail["product_release"] and records.keys() == engines.keys() == detail["components"].keys(), "Out of scope"
  )
  by_role = defaultdict(set)
  links = defaultdict(set)
  supported = defaultdict(set)
  scanned = set()
  for k, g in groups.items():
    demand(
      g["admission"] == ("pass" if g["tasks"] else "indeterminate")
      and not g["errors"]
      and bool(g["pdf"]) == g["routed"]
      and bool(g["claims"]) == g["observed"],
      "Status inconsistent",
    )
    scanned.update(g["pdf"])
    for h in g["claims"]:
      demand(claims[h]["source"] in g["pdf"], "Clause reassigned")
      supported[h].add(k)
    for t in g["tasks"]:
      demand(tasks[t]["claim"] in g["claims"], "Missing source clause")
      links[t].add(k)
  demand(
    scanned == obj["scans"].keys() and supported.keys() == claims.keys() and links.keys() == tasks.keys(),
    "Partial ledger",
  )
  for h, c in claims.items():
    v = c["values"]
    demand(
      c["scope"] == [v["role"], "cabinet" if v["subject"] == "rack" else v["subject"], v["phase"]]
      and v["watts"] > 0
      and v["role"] in {"rack", "it"}
      and sorted(supported[h]) == sorted(c["groups"])
      and identity(c["trace"]),
      "Scope conflict",
    )
    if v["role"] == "it":
      joint = detail["joint"][h]
      demand(
        joint["parents"] == {k: records[k]["entries"][h]["contract"] for k in ("central", "dualfeed")}
        and sorted(joint["sources"]) == sorted(supported[h])
        and not joint["blocked"],
        "Coupled task detached",
      )
    for key in ("cabinet",) if v["role"] == "rack" else ("central", "dualfeed", "joint"):
      by_role[key].add(h)
  demand(obj["attacks"].keys() == by_role["cabinet"] and detail["joint"].keys() == by_role["joint"], "Lost obligations")
  for challenge in obj["attacks"].values():
    check_loss(challenge)
  derived = set()
  for k, group in records.items():
    summary = group["summary"]
    entries = group["entries"]
    demand(
      group["engine"] == engines[k]
      and (
        (summary["engine"] == engines[k] and not summary["product_releases"])
        if entries
        else (summary == dict(classes=0, materials=0, records=0) and group["release"] is None)
      )
      and entries.keys() == by_role[k]
      and len(entries) == summary["records"]
      and len({v["form"] for v in entries.values()}) == summary["classes"],
      "Stage identity",
    )
    for h, v in entries.items():
      name = k + "/" + v["task"]
      t = tasks[name]
      demand(
        t["scope"] == k
        and t["claim"] == h
        and t["engine"] == engines[k]
        and sorted(links[name]) == sorted(t["groups"]) == sorted(supported[h])
        and v["stage"] == "verified"
        and v["admission"] == "pass"
        and all(t[q] == v[q] for q in ("contract", "form", "controls", "task")),
        "Changed design task",
      )
      derived.add(name)
  stats = dict(
    groups=len(groups),
    routed=sum(g["routed"] for g in groups.values()),
    observed=sum(g["observed"] for g in groups.values()),
    issued=sum(bool(g["tasks"]) for g in groups.values()),
    tasks=len(tasks),
    classes=len({(t["scope"], t["form"]) for t in tasks.values()}),
    claims=len(claims),
    admission=dict(Counter(g["admission"] for g in groups.values())),
    by_scope=dict(Counter(t["scope"] for t in tasks.values())),
  )
  demand(derived == tasks.keys() and stats == detail["summary"], "Incorrect task statistics")
  return stats


def controls(index, reg):
  past = index.read(ROOT + "controls.json", reg["original"])["rows"]
  released = index.read(ROOT + "after.json", reg["assessment"])
  demand(
    released["receipt"] == reg["control"]
    and released["engine"] == reg["engine"]
    and released["index"]["groups"].keys() == past.keys(),
    "Changed control inputs",
  )
  stats = review(released, reg["policy"]["engines"])
  for k, r in past.items():
    g = released["index"]["groups"][k]
    observed = [
      [released["index"]["claims"][h]["values"][n] for n in ("role", "subject", "phase", "watts")] for h in g["claims"]
    ]
    demand(
      g["pdf"] == [r["source"]] and sorted(observed) == sorted(r["expected"]) and bool(observed) == bool(g["tasks"]),
      "Wrong capacity assignment",
    )
  after = index.read(ROOT + "extra-after.json", reg["qualifiers"])
  before = index.read(ROOT + "extra-before.json", after["origin"])["records"]
  fixed = after["records"]
  missed = {k for k, r in before.items() if r["record"]["facts"] and not fixed[k]["record"]["facts"]}
  demand(
    before.keys() == fixed.keys()
    and all(before[k]["sha"] == r["sha"] for k, r in fixed.items())
    and missed == {"excluding", "exclusive"}
    and {k for k, r in fixed.items() if r["record"]["facts"]} == {"positive", "supports"},
    "Lost cross-line qualification",
  )
  return dict(**stats, prior=sum(bool(v["tasks"]) for v in past.values()), extra=len(fixed), corrected=len(missed))


def compare_event(row, ids):
  demand(
    set(row) == {"one", "added", "cold", "fresh", "withdrawn"} and all(not d["product_release"] for d in row.values()),
    "Missing cache condition",
  )
  a, b = ids
  for warm, cold in (("added", "cold"), ("withdrawn", "fresh")):
    x, y = row[warm], row[cold]
    demand(
      x["reused"] == 1
      and not y["reused"]
      and x["issued"].keys() == {a, b}
      and all(x[k] == y[k] for k in ("index", "content", "summary", "issued", "reads")),
      "Bad invalidation",
    )
  demand(
    not row["withdrawn"]["issued"][b]
    and len({r["issued"][a] for r in row.values()}) == 1
    and row["added"]["content"] != row["withdrawn"]["content"],
    "Stale decision survived",
  )
  return dict(issued=row["added"]["issued"][b], **{k: r["elapsed"] for k, r in row.items()})


def costs(index, phase, original):
  ref = SEALS[phase]
  obj = index.read(ROOT + "cost/" + phase + ".json", COSTS[phase])
  demand(
    (obj["method"], obj["phase"], obj["source"], obj["manual_seconds"]) == (POLICY, phase, ref, None)
    and len(obj["events"]) == 3,
    "Costs rebound",
  )
  ordered = {}
  for k in sorted(original, key=lambda k: digest(canonical(["texsys.capacity.cost/1", k]))):
    if source := original[k]["source"]:
      ordered.setdefault(source, k)
  events = []
  for i, token in enumerate(obj["events"]):
    item = index.read(ROOT + f"cost/{phase}/{i}.json", token)
    demand(
      item["method"] == POLICY and item["source"] == ref and item["ids"] == list(ordered.values())[2 * i : 2 * i + 2],
      "Changed marginal sample",
    )
    events.append(compare_event(item["results"], item["ids"]))
  return events


def provenance(index, rule, book):
  base = index.read(ROOT + "baseline.json", rule["previous"])
  earlier = index.read(directories.SOURCE + "population.json", book["seen"])
  demand(
    book["seen"] == directories.INPUT
    and base["population"] == rule["population"]
    and not base["errors"]
    and book["batches"].keys() == base["shards"].keys(),
    "Wrong comparison",
  )
  by_phase = defaultdict(dict)
  items = book["records"]

  def add(phase, key, h, row, table):
    demand(
      not row["product_release"] and row["kind"] == "publication" and key not in by_phase[phase], "Prior stage changed"
    )
    item = dict(
      source=h, observed=row["observed"], issued=bool(row["tasks"]), admission=row["admission"], tasks=row["tasks"]
    )
    by_phase[phase][key] = item, [(table[name]["scope"], table[name]["form"]) for name in row["tasks"]]

  for batch, seal in base["shards"].items():
    b = index.read(ROOT + "prior/" + batch + ".json", seal)
    demand(
      set(book["batches"][batch]) == b["rows"].keys() and b["batch"] == batch and b["compiler"] == base["compiler"],
      "Reassigned source",
    )
    for key, row in b["rows"].items():
      v = items[key]
      demand(batch == v["batch"] and bool(v["sha"]) == (v["status"] == "acquired"), "Unpaired acquisition")
      add(v["phase"], key, v["sha"], row, b["tasks"])
  for phase, p in (("review-a", "first"), ("review-b", "second")):
    history = index.read(directories.SOURCE + f"run/{p}.json", rule["earlier"][p])
    for batch, seal in history["shards"].items():
      b = index.read(directories.SOURCE + "run/shards/" + batch + ".json", seal)
      for k in earlier["batches"][batch]:
        source = earlier["groups"][k]
        if source["kind"] == "publication":
          docs = list(source["files"].values())
          demand(source["stage"] == p and len(docs) <= 1, "History cohort changed")
          add(phase, k, docs[0]["sha"] if docs else None, b["rows"][k], b["tasks"])
  labels = {}
  old = {v["sha"] for r in earlier["groups"].values() for v in r["files"].values()}
  for r in items.values():
    for key in (r["component"], r["domain"], r["sha"]):
      if key:
        demand(labels.setdefault(key, r["phase"]) == r["phase"], "Operator or content leakage")
    demand(not r["sha"] or r["sha"] not in old or r["phase"] == "dev", "Repeat in blind split")
  demand(Counter(k for p in COSTS for k in by_phase[p]) == Counter(items.keys()), "Missing physical input")
  return by_phase, base["elapsed"], len(old & {v["sha"] for v in items.values()})


def pack(index, p, obj, artifacts):
  report = {}
  demand(obj["bundles"].keys() == {s for s, v in obj["records"].items() if v["entries"]}, "Partially shipped")
  for k, seal in obj["bundles"].items():
    label = f"v45-{p}-{k}"
    receipt = index.read(ROOT + f"bundles/{p}/bundle-{label}.json", seal)
    demand(
      all(receipt[q] == obj["records"][k][q] for q in ("summary", "engine", "selection", "release")), "Foreign bundle"
    )
    archive = receipt["data"]
    name = f"texsys-harbor-{label}.tar.gz"
    if artifacts:
      f = artifacts / name
      demand(
        not f.is_symlink() and f.stat().st_size == archive["bytes"] and digest(f.read_bytes()) == archive["archive"],
        "Package changed",
      )
    report[k] = dict(
      name=name, sha=identity(archive["archive"]), size=archive["bytes"], classes=receipt["summary"]["classes"]
    )
  return report


def counts(runs, previous, addresses):
  groups = {k: g for d in runs for k, g in d["index"]["groups"].items()}
  priors = {k: r for d in runs for k, r in previous[d["stage"]].items()}
  docs = {k: g[0]["source"] for k, g in priors.items() if g[0]["source"]}
  views = {ref: v for d in runs for ref, v in d["scans"].items()}
  demand(
    views.keys() == set(docs.values()) and all(g["pdf"] == ([docs[k]] if k in docs else []) for k, g in groups.items()),
    "Unmatched file",
  )
  before = {k for k, (g, _) in priors.items() if g["issued"]}
  active = {k for k, g in groups.items() if g["tasks"]}

  def measure(keys):
    return len({docs[k] for k in keys})

  identities = {k: addresses[k]["domain"] for k in groups if k in addresses}

  def domains(keys):
    return len({identities[k] for k in keys}) if identities else None

  forms = {(v["scope"], v["form"]) for d in runs for v in d["index"]["tasks"].values()}
  past = {x for _, items in priors.values() for x in items}
  reasons = Counter(r["reason"] for r in views.values() if r["reason"])
  issues = Counter(k for r in views.values() for k in r["record"]["issues"])
  no_task = set(views) - {docs[k] for k in active | before}
  hints = {h: set(views[h]["record"]["issues"]) for h in no_task}
  return dict(
    n=len(groups),
    domains=domains(groups),
    available=len(docs),
    unique=len(views),
    download_domains=domains(docs),
    earlier_domains=domains(before),
    current_domains=domains(active),
    union_domains=domains(active | before),
    earlier=len(before),
    issued=len(active),
    added=len(active - before),
    missed=len(before - active),
    union=len(before | active),
    raw_earlier=measure(before),
    raw_issued=measure(active),
    raw_union=measure(active | before),
    earlier_classes=len(past),
    classes=len(forms),
    new_classes=len(forms - past),
    union_classes=len(past | forms),
    previous_tasks=len({t for r, _ in priors.values() for t in r["tasks"]}),
    task_count=sum(len(d["index"]["tasks"]) for d in runs),
    earlier_observed=sum(r["observed"] for r, _ in priors.values()),
    observed=sum(g["observed"] for g in groups.values()),
    reasons=dict(reasons),
    issues=dict(issues),
    without_task=len(no_task),
    unresolved=dict(Counter(k for tags in hints.values() for k in tags)),
    ambiguous_limits=sum(bool(v & {"it_unbounded", "rack_unbounded"}) for v in hints.values()),
    controls=sum(len(d["attacks"]) for d in runs),
    by_scope=dict(Counter(t["scope"] for d in runs for t in d["index"]["tasks"].values())),
    types=dict(Counter(c["values"]["role"] for d in runs for c in d["index"]["claims"].values())),
  )


def report(index, artifacts=None):
  rule = index.read(ROOT + "method.json", POLICY)
  book = index.read(ROOT + "population.json", rule["population"])
  clock = index.read(ROOT + "transfer.json", TIMING)
  demand(
    rule["stages"] == list(SEALS) and clock["population"] == rule["population"] and not clock["manual_seconds"],
    "Registration mismatch",
  )
  previous, duration, overlap = provenance(index, rule, book)
  result = dict(
    policy=POLICY,
    product_release=False,
    specific_implementations=0,
    human_seconds=None,
    controls=controls(index, rule),
    prior_overlap=overlap,
    earlier_seconds=duration,
    download_seconds=clock["elapsed"],
    download_states=dict(Counter(v["status"] for v in book["records"].values())),
    phases={},
  )
  prior = None
  history = {}
  events = []
  for p, token in SEALS.items():
    obj = index.read(ROOT + p + ".json", token)
    demand(
      (obj["stage"], obj["previous"], obj["method"], obj["engine"]) == (p, prior, POLICY, rule["engine"])
      and obj["original"] == {k: r for k, (r, _) in previous[p].items()},
      "Wrong stage order or earlier outcomes",
    )
    stats = review(obj, rule["policy"]["engines"])
    totals = counts([obj], previous, book["records"])
    delta = obj["delta"]
    demand(
      stats["issued"] == totals["issued"] == delta["current"]
      and totals["earlier"] == delta["earlier"]
      and delta["union"] == totals["union"]
      and delta["types"] == totals["types"]
      and all(len(delta[k]) == totals[k] for k in ("added", "missed")),
      "Unmatched delta",
    )
    current = costs(index, p, obj["original"]) if p in COSTS else []
    events.extend(current)
    result["phases"][p] = dict(
      **totals,
      seconds=obj["seconds"],
      compile_seconds=obj["timing"]["elapsed"],
      bundles=pack(index, p, obj, artifacts),
      events=current,
    )
    history[p] = obj
    prior = token
  for n, phases in [("all", list(COSTS)), ("blind", ["first", "second"]), ("history", ["review-a", "review-b"])]:
    result[n] = counts([history[k] for k in phases], previous, book["records"])
  result["cost"] = dict(
    n=len(events),
    positive=sum(bool(d["issued"]) for d in events),
    tasks=sum(d["issued"] for d in events),
    median={k: median(d[k] for d in events) for k in ("one", "added", "cold", "fresh", "withdrawn")},
    positive_seconds=[d["added"] for d in events if d["issued"]],
  )
  return result
