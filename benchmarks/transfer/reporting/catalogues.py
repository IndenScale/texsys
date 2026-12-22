"""Account for every primary declaration and retained failure in the linked catalogue releases."""

from collections import Counter, defaultdict
from statistics import median
from trials import demand, identity

PREFIX = "transfer-31/"
STUDY = "sha256:f3805163bdb751cf1e6185df90731c4a727553fc854f88a0dcb9640086571042"
LOGGING = "sha256:f924960bcfc222aef773f0da110a2b14abe75f6456bb83a43be8a10871113f70"
BLIND = "sha256:a0a8d86f64b50420fba963eac8136cc34d42d7472ac078df248090fbe0bdc1cb"
EXTRA = {
  "dev": [
    "6ed7d5f677f861f7e95f26260827c1730ed2dafa496f343063b02be6b604c4c5",
    "88290f48e6cb5a5ec57569157276c07c6398daab88dc0cbe3e684af7ad20e442",
  ],
  "first": [
    "3f39f73179aa08af35b4f926a64934e624aadc7a69dfbcc2379f1d88f114ed51",
    "0a72da350260911b19bdde8756ee91d62f2b7d222492a5e5664bf1e748936a1f",
  ],
  "second": [
    "d27792c7726c9139a7a0d7cef5830d74d47cdf49f8d9f32dcbacbfd155d2cc4a",
    "dadee6d713c6bab49beaa6afb95b53e7c161871bcfc9d784fc45ec6bda08b3e8",
  ],
}
KINDS = ("device", "rack", "keyboard")
PROFILES = {"directbanks": {"keyboard"}, "racksteps": {"device", "rack"}}


def field(kind):
  demand(kind in ("device", "rack", "gallery", "print"), "Unrecognized source")
  return kind if kind in KINDS else "keyboard"


def project(rows):
  hits = [r for r in rows if r["decision"]["status"] == "pass"]
  return dict(
    n=len(rows),
    read=sum(r["read"] for r in rows),
    projected=sum(r["projected"] for r in rows),
    tasks=len(hits),
    forms=len({r["decision"]["form"] for r in hits}),
    entities=len({r["entity"] for r in hits}),
    prior_documents=sum(bool(r["old_tasks"]) for r in rows),
    prior_tasks=sum(r["old_tasks"] for r in rows),
    new_sources=sum(not r["old_tasks"] for r in hits),
    only_old=sum(r["old_tasks"] > 0 and r["decision"]["status"] != "pass" for r in rows),
    issues=dict(Counter(r["decision"]["issue"] for r in rows if r["decision"]["status"] != "pass")),
  )


def incremental(sample, rows, stamp, whole):
  selection = {k: sorted(u for u, r in rows.items() if field(r["kind"]) == k)[:4] for k in KINDS}
  demand(
    sample["policy"] == STUDY
    and sample["cohort"] == stamp
    and sample["selection"] == selection
    and sample["manual_time_s"] is None,
    "Different incremental experiment",
  )
  data = sample["entries"]
  demand(
    data.keys() == {u for s in selection.values() for u in s}
    and Counter(v["status"] for v in data.values()) == sample["stages"],
    "Lost insertions",
  )
  for uid, r in data.items():
    v = r["result"]
    demand(
      r["entry"] == uid
      and uid in selection[r["kind"]]
      and r["group"] == stamp
      and r["status"] == rows[uid]["decision"]["status"]
      and v["cold"]["semantic"] == v["reuse"]["semantic"] == whole != v["prior"]["semantic"]
      and sorted(v["order"]) == ["cold", "reuse"],
      "Stale or unpaired incremental result",
    )
  return list(data.values())


def marginal(entries):
  def times(mode):
    a = [x["result"][mode]["wall_s"] for x in entries]
    demand(min(a) > 0, "Invalid wall time")
    return dict(total_s=sum(a), median_s=median(a), min_s=min(a), max_s=max(a))

  return dict(
    n=len(entries),
    outcomes=dict(Counter(x["status"] for x in entries)),
    full=times("cold"),
    reuse=times("reuse"),
    faster=sum(x["result"]["reuse"]["wall_s"] < x["result"]["cold"]["wall_s"] for x in entries),
    manual_seconds=None,
  )


def faults(audit, source):
  cases = audit["results"]
  demand(cases.keys() == source.keys(), "Missing ablations")
  tests = Counter()
  witnesses = Counter()
  discounts = Counter()
  for k, q in cases.items():
    demand(q["contract"] == source[k]["contract"] and q["form"] == source[k]["form"], "Detached witness")
    tests.update(q["attacks"].keys())
    for kind, item in q["attacks"].items():
      if item is None:
        continue
      demand(
        item["defects"] and identity(item["hard"]) and type(item["price_delta"]) is int, "Missing failure evidence"
      )
      witnesses[kind] += 1
      discounts[kind] += int(item["price_delta"] < 0)
  metrics = dict(
    arms=dict(tests),
    witnesses=dict(witnesses),
    discounts=dict(+discounts),
    tasks=len(cases),
    forms=len({r["form"] for r in cases.values()}),
  )
  demand(metrics == audit["summary"], "Inconsistent fault counts")
  return metrics


def scope(index, phase, d, profile, log, control, audit, seen):
  key = phase + "/" + profile
  folder = PREFIX + "trial-" + phase + "-" + profile + "/"
  gpin, ipin = log["trials"][key]
  signed = index.read(folder + "input.json", ipin)
  units = signed["units"]
  expected = {
    r["decision"]["task"]: r["decision"]
    for r in d["members"].values()
    if r["decision"]["status"] == "pass" and field(r["kind"]) in PROFILES[profile]
  }
  cohort = d["summary"]["batches"][profile]
  forms = {v["form"] for v in units.values()}
  reps = {u["representative"] for u in units.values()}
  pre = log["preflight"][key]
  demand(
    signed["phase"] == phase
    and signed["method"] == STUDY
    and signed["study"] == d["replays"]["run-" + phase]["pin"]
    and units.keys() == expected.keys()
    and reps == signed["links"]["bindings"].keys()
    and len(units) == cohort["records"]
    and len(forms) == len(reps) == cohort["classes"] == pre["representatives"]
    and not cohort["product_releases"]
    and gpin == audit["group"],
    "Different trial inputs",
  )
  demand(
    len(pre["cli"]) == 3 and pre["choices"] == sum(n for k, n in pre["statuses"].items() if k != "legacy_log_error"),
    "Incomplete preflight",
  )
  for task, v in units.items():
    demand(
      v["form"] == units[v["representative"]]["form"]
      and expected[task]["project"] == profile
      and all(v[k] == expected[task][k] for k in ("contract", "source", "form")),
      "Changed class or statement",
    )
  problems = faults(audit["parts"][profile], {v["source"]: v for v in units.values()})
  fresh = forms - seen
  demand(forms <= control["universe"]["classes"].keys(), "Out-of-model exercises")
  tests = control["phases"][phase]
  demand(tests.keys() == control["decisions"].keys(), "Absent control")
  for metrics in tests.values():
    for part, n in [("records", len(units)), ("classes", len(forms)), ("new", len(fresh))]:
      row = metrics[part]
      demand(
        row["total"] == n
        and n >= row["passed"] >= row["optimal"] >= 0
        and (row["efficiency"] is None if n == 0 else 0 <= row["efficiency"] <= 1),
        "Blind control denominator drift",
      )
  results = dict(
    classes=len(forms), tasks=len(units), novel=len(fresh), support=tests, faults=problems, logging=pre["statuses"]
  )
  seen.update(forms)
  review = folder + "audit/review.json"
  if (index.root / review).is_file():
    model = index.read(review)
    actions = model["groups"][phase]["actions"]
    demand(model["inputs"] == ipin and model["protocol"] == STUDY and actions.keys() == reps, "Different panel")
    stats = {}
    for role in sorted(next(iter(actions.values()))):

      def count(tasks, who):
        rr = [actions[name][who] for name in tasks]
        return dict(
          n=len(rr),
          passed=sum(r["rewards"]["reward"] for r in rr),
          optimal=sum(r["rewards"]["at_bound"] for r in rr),
          statuses=dict(Counter(r["status"] for r in rr)),
          attempts=dict(Counter(a["status"] for r in rr for a in r.get("history", []))),
        )

      stats[role] = dict(
        all=count(sorted(reps), role), new=count(sorted(k for k in reps if units[k]["form"] in fresh), role)
      )
    for section, axis in [("all", "classes"), ("new", "new")]:
      r = tests["original"][axis]
      demand(all(stats["constant"][section][k] == r[k] for k in ["passed", "optimal"]), "Different fixed answer")
    results.update(models=stats)
  return results


def report(index):
  plan = index.read(PREFIX + "method.json", STUDY)
  log = index.read(PREFIX + "logging.json", LOGGING)
  blind = index.read(PREFIX + "blind.json", BLIND)
  demand(
    log["protocol"] == blind["policy"] == STUDY
    and log["trials"] == blind["trials"]
    and log["adapter"] == blind["adapter"],
    "Unrelated logging and blind experiment",
  )
  roster = index.read(PREFIX + "index.json", plan["source"]["index.json"])["entries"]
  old = index.read(PREFIX + "before.json", plan["source"]["before.json"])
  phases = {}
  seen = defaultdict(set)
  inserts = []
  entities = defaultdict(set)
  unions = defaultdict(list)
  components = {}
  for phase, (cost, attack) in EXTRA.items():
    pin = log["trials"][phase + "/directbanks"][0]
    doc = index.read(PREFIX + "group-" + phase + ".json", pin)
    rows = doc["members"]
    prior = index.read(PREFIX + "previous/" + phase + ".json", old["phases"][phase])
    demand(
      doc["phase"] == phase
      and doc["policy"] == STUDY
      and doc["index"] == old["index"] == plan["source"]["index.json"]
      and doc["summary"]["engine"] == plan["engine"]
      and rows.keys() == prior["records"].keys() == {k for k, v in roster.items() if v["phase"] == phase},
      "Changed catalogue",
    )
    for name, record in doc["replays"].items():
      sign = index.read(PREFIX + name + "/receipt.json", record["pin"])
      demand(sign["inventory"] == record["inventory"] and sign["engine"] == plan["engine"], "Mismatched release")
    main = doc["replays"]["run-" + phase]
    semantic = main["inventory"]["semantic"]
    demand(
      len(doc["replays"]) == 2 and all(d["inventory"]["semantic"] == semantic for d in doc["replays"].values()),
      "Different replay",
    )
    subjects = defaultdict(list)
    for uid, row in rows.items():
      part = roster[uid]
      old_row = prior["records"][uid]
      demand(
        row["kind"] == part["source"]["kind"]
        and row["old"] == old_row["admission"]
        and row["old_tasks"] == len(old_row["tasks"])
        and components.setdefault(part["connection"], phase) == phase
        and row["decision"]["status"] in ("pass", "indeterminate"),
        "Mismatched old member or cross-phase leakage",
      )
      kind = field(row["kind"])
      if row["decision"]["status"] == "pass":
        demand(
          row["read"] and row["projected"] and row["entity"] and row["decision"]["stage"] == "verified",
          "Unverified exercise",
        )
        entities[kind].add(row["entity"])
      subjects[kind].append(row)
      unions[kind].append(row)
    samples = incremental(index.read(PREFIX + "increment-" + phase + ".json", "sha256:" + cost), rows, pin, semantic)
    inserts.extend(samples)
    audit = index.read(PREFIX + "audit-" + phase + ".json", "sha256:" + attack)
    phases[phase] = dict(
      sources={k: project(v) for k, v in subjects.items()},
      profiles={k: scope(index, phase, doc, k, log, blind["report"][k], audit, seen[k]) for k in PROFILES},
      cost=marginal(samples),
      clock=main["clock"],
    )
  for k, v in seen.items():
    expected = blind["report"][k]
    demand(
      len(v) == expected["observed"] and set(expected["remaining"]) == expected["universe"]["classes"].keys() - v,
      "Saturation count changed",
    )
  return dict(
    phases=phases,
    totals={k: project(v) for k, v in unions.items()},
    forms={k: len(v) for k, v in seen.items()},
    classes_ceiling={k: v["universe"]["effective"] for k, v in blind["report"].items()},
    cost=marginal(inserts),
    by_kind={k: marginal([r for r in inserts if r["kind"] == k]) for k in KINDS},
  )
