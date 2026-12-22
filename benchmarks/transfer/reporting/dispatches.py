"""Audit paired dispatch without awarding extra tasks for aliases or reused decisions."""

from collections import Counter, defaultdict
from pathlib import PurePosixPath
from statistics import median
from unicodedata import normalize

from trials import identity, demand, canonical, digest

ROOT = "transfer-44/"
REGISTER = "sha256:a52ae79450956a648d2ea98ecd14a3f413e94091e1ea0de76e277b91e4ec5287"
CONTROL = "sha256:8b9fdcdf2b75adf972dfe6f37b0f338214076c3b5dc346a45ca09b5741c396e2"
PACKAGES = {
  "dev": "sha256:78281891cf39fab7f95ecc329daef2c60c5dc300ce383685ac12d4d08eb428c6",
  "first": "sha256:b0171ff0a58dfa78ded150d4673841b1955b887ce48ba25945a471c46c85c9f9",
  "second": "sha256:8bd76780885d120e5be622bec3972ece6ef661ee139744e01261a9076099b714",
}
COSTS = {
  "dev": "sha256:f7c16d4e8cb84245a54fa5a307840c0dfb8bfcf22ae2b5df742037357e10bdd8",
  "first": "sha256:ecab8b82a8c76e79012ef1cacee0d1403d46ac69be8415594a0040d41eff15be",
  "second": "sha256:a6bd923f1a5e5a7fe1e429508e661e71b6ac91497d5e2dae9dae66d77f12b2c6",
}
MODES = {"declared", "planes"}
EVENTS = ("added", "cold", "withdrawn", "confirm")


def mark(obj):
  return digest(canonical(obj))


def family(s):
  return "declared" if s in ("wireless", "qmk") else "planes"


def check_origin(info, seq, source):
  paths = [(n, PurePosixPath(x["member"]).parent) for n, x in sorted(info["files"].items())]
  hierarchy = len(paths) > 1 and all(p[1] in q[1].parents for p, q in zip(paths, paths[1:], strict=False))
  demand((seq == [k for k, _ in paths]) if hierarchy else seq is None, "Reordered source")
  files = [info["files"][k]["sha"] for k, _ in paths]
  demand(
    mark(dict(ancestors=files, missing=False) if hierarchy else dict(sources=sorted(files), missing=False)) == source,
    "Unbound raw group",
  )


def check_case(row, raw):
  issued = bool(row["task"])
  observed = row["observed"]
  demand(
    row["scope"] in {None, family(raw["kind"])}
    and row["status"] in {"pass", "indeterminate", "fail", "error"}
    and issued == (row["status"] == "pass") == bool(row["form"]) == ("metrics" in row)
    and row["observed"] == (row["read"] == "pass") == ("facts" in row)
    and row["solved"] == (row["stage"] in ("verified", "solved"))
    and (not observed or row["scope"])
    and (not issued or observed and row["solved"])
    and (issued or row["reason"]),
    "Unexpected or unverified decision",
  )
  if issued:
    demand(
      row["metrics"]["form"] == identity(row["form"])
      and identity(row["metrics"]["contract"])
      and row["metrics"]["controls"] > 0
      and row["metrics"]["value"] > 0,
      "Missing quality comparison",
    )
  if observed and row["scope"] == "declared":
    q = row["layout"]
    demand(
      q["order"] == list(reversed(range(len(raw["files"]))))
      and len(q["schema"]) == len(raw["files"])
      and q["extent"] in ("declared", "minimum_index_span"),
      "Omitted layer",
    )
    if raw["kind"] == "qmk":
      check_comparison(row)


def check_comparison(row):
  c = row["comparison"]
  demand(c["relation"] in ("equal", "dimensions_only"), "Inconsistent full-view layout")
  if c["relation"] == "dimensions_only":
    layout = row["layout"]
    demand(
      layout["extent"] == "minimum_index_span"
      and layout["size"] == c["span"] != c["size"]
      and all(a <= b for a, b in zip(c["span"], c["size"], strict=True)),
      "Unjustified pin or dimension claim",
    )
    if row["task"]:
      pairs = c["replayed"]
      demand(
        pairs.keys() == {"reference", "alternative", "conservation"}
        and all(a == b and identity(a["checks"]) for a, b in pairs.values())
        and pairs["reference"][0]["value"] == row["metrics"]["value"],
        "Changed secondary result",
      )


def memory(index, register):
  refs = register["references"]
  history = {s: set() for s in MODES}
  for rel, pin in refs.items():
    data = index.read(rel, pin)
    parts = rel.split("/")
    mode = "planes" if parts[0] == "transfer-43" else "declared"
    if parts[0] == "transfer-21":
      batches = [data["groups"]]
    elif parts[0] == "transfer-43":
      batches = [data["entries"]]
    elif parts[1] == "tiers":
      batches = [v["entries"] for v in data["releases"].values()]
    else:
      batches = [data["group"]["entries"]]
    for b in batches:
      history[mode].update(identity(r["form"]) for r in b.values() if r.get("task"))
  demand({k: len(v) for k, v in history.items()} == register["count"], "Changed history")
  return history


def costs(d, pool, rows):
  all_events = {}
  for kind, events in d["events"].items():
    issued = {}
    for k, r in sorted(rows.items()):
      if pool[k]["kind"] == kind and r["task"]:
        issued.setdefault(r["source"], k)
    demand([q["key"] for q in events] == list(issued.values())[:6], "Selected cost sample drift")
    prior = None
    for i, q in enumerate(events):
      add, cold, retract, confirm = [q[n] for n in EVENTS]
      k = q["key"]
      label = "mixed/" + k
      demand(
        q["sha"] == pool[k]["files"][q["removed"]]["sha"]
        and add["identity"] == cold["identity"] != retract["identity"] == confirm["identity"]
        and add["links"] == cold["links"]
        and retract["links"] == confirm["links"]
        and add["links"][label]["task"] == rows[k]["task"]
        and retract["links"][label]["task"] is None
        and retract["links"][label]["reason"] == "missing_member"
        and add["issued"] == i + 1
        and retract["issued"] == i
        and add["read"] == retract["read"] == 1
        and add["reused"] == retract["reused"] == i
        and add["prior"] == prior
        and retract["prior"] == add["receipt"]
        and all(q[n]["human_seconds"] is None and q[n]["seconds"] > 0 for n in EVENTS),
        "Unreconciled marginal event",
      )
      prior = add["receipt"]
      all_events[k] = q
  return all_events


def measure(events):
  return dict(
    n=len(events),
    **{mode: round(median(q[mode]["seconds"] for q in events), 6) if events else None for mode in EVENTS},
    reused=sum(q["added"]["reused"] for q in events),
    minted=sum(q["added"]["created"] for q in events),
  )


def name(row):
  model = row.get("layout", {}).get("model") or row.get("ports", {}).get("origin", {}).get("model")
  if model:
    normalized = tuple("".join(c for c in normalize("NFKC", x).casefold() if c.isalnum()) for x in model)
    if all(normalized):
      return (row["scope"], *normalized)
  return None


def census(index, raw):
  confirmed = index.read(
    ROOT + "entities.json", "sha256:7ab715e4190f38ad38e7fb57f92fbb825cf3efee03fe34340513d7337dfacdb7"
  )
  demand(confirmed["register"] == REGISTER and confirmed["records"].keys() == raw.keys(), "Partial census")
  for rel, token in confirmed["history"].items():
    index.read(rel, token)
  known = {(area, *name) for area, items in confirmed["known"].items() for name in items}
  result = {}
  for k, obj in raw.items():
    v = confirmed["records"][k]
    demand(type(v) is list and len(v) == 2 and all(type(x) is str and x for x in v), "Unidentified input")
    area = "platform" if obj["kind"] == "ports" else ("keyboard" if family(obj["kind"]) == "declared" else "equipment")
    marker = (area, *v)
    result[k] = dict(**obj, entity=marker, seen=marker in known)
  return result


def counts(rows, old, pool):
  issued = {k: r for k, r in rows.items() if r["task"]}
  previous = {k for k in rows if old[k]["tasks"]}
  for k, r in issued.items():
    if projected := name(r):
      demand(projected[1:] == pool[k]["entity"][1:], "Contradictory model label")
  names = {pool[k]["entity"] for k in issued}
  known = {pool[k]["entity"] for k in rows if pool[k]["seen"]}
  common = issued.keys() & previous
  old_names = {pool[k]["entity"] for k in previous}
  past = {t["form"] for k in rows for t in old[k]["tasks"].values()}
  forms = {r["form"] for r in issued.values()}
  return dict(
    n=len(rows),
    routed=sum(r["scope"] is not None for r in rows.values()),
    observed=sum(r["observed"] for r in rows.values()),
    compiled=sum(r["stage"] in ("compiled", "verified", "solved") for r in rows.values()),
    solved=sum(r["solved"] for r in rows.values()),
    issued=len(issued),
    unique=len({r["source"] for r in issued.values()}),
    entities=len(names),
    all_entities=len({pool[k]["entity"] for k in rows}),
    added_outside_previous=len(names - old_names - known),
    outside_previous=len(names - known),
    linked_by_inventory=sum(name(r) is None for r in issued.values()),
    prior_entities=len(old_names),
    added_names=len(names - old_names),
    families=len({(pool[k]["kind"], pool[k]["family"]) for k in issued}),
    classes=len(forms),
    prior_classes=len(past),
    new_classes=len(forms - past),
    prior=len(previous),
    added=len(issued.keys() - previous),
    dropped=len(previous - issued.keys()),
    same_form=sum(r["form"] in {d["form"] for d in old[k]["tasks"].values()} for k, r in issued.items() if k in common),
    multiple=sum(len(old[k]["tasks"]) > 1 for k in rows),
    former_keyboard=sum(old[k]["misroute"] for k in rows),
    states=dict(Counter(v["status"] for v in rows.values())),
    blocked=dict(Counter(v["reason"] for v in rows.values() if not v["task"])),
  )


def summarize(rows, old, pool, events):
  def cut(keys):
    return counts({k: rows[k] for k in keys}, old, pool)

  by_source = {
    kind: cut(k for k in rows if pool[k]["kind"] == kind) for kind in sorted({pool[k]["kind"] for k in rows})
  }
  cases = [r for r in rows.values() if r.get("comparison")]
  keys = [r["layout"] for r in rows.values() if r.get("task") and "layout" in r]
  return dict(
    total=counts(rows, old, pool),
    by_source=by_source,
    costs={s: measure([q for k, q in events.items() if pool[k]["kind"] == s]) for s in by_source},
    timings=measure(list(events.values())),
    wiring=dict(Counter(v["wiring"] for v in keys)),
    split=sum(bool(q["split"]) for q in keys),
    multiple_layouts=sum(q["variants"] > 1 for q in keys),
    shifted=sum(any(q["offset"]) for q in keys),
    dimension_sources=dict(Counter(v["extent"] for v in keys)),
    comparisons=dict(Counter(r["comparison"]["relation"] for r in cases)),
    replayed=sum(len(r["comparison"].get("replayed", {})) for r in cases),
  )


def verify_bundle(body, rows, scope, prior, stamps):
  keys = defaultdict(set)
  claims = {}
  for (group, _), r in rows.items():
    if not r["task"] or r["scope"] != scope:
      continue
    key = (group, r["task"])
    keys[r["form"]].add(key)
    claim = (r["metrics"]["contract"], r["form"])
    demand(claims.setdefault(key, claim) == claim, "Repeated name with a different contract")
  names = body["representatives"]
  demand(
    body["sources"] == stamps
    and set(body["excluded"]) == prior & keys.keys()
    and body["forms"] == len(keys)
    and body["emitted"] == len(names)
    and names.keys() == keys.keys() - prior,
    "Unexpected comparison cohort",
  )
  demand(body.get("members", {}).keys() == names.keys(), "Missing coverage trace")
  for form, r in names.items():
    pair = (r["shard"], r["task"])
    linked = body["members"][form]
    demand(
      pair in keys[form]
      and claims[pair] == (r["contract"], form)
      and len(linked) == len(keys[form])
      and {tuple(t) for t in linked} == keys[form]
      and identity(r["digest"]),
      "Rebound representative or missing decisions",
    )
  return set(keys)


def bundles(index, phase, rows, pool, history, refs, artifacts, policy):
  items = index.read(ROOT + "packages/" + phase + ".json", PACKAGES[phase])
  demand(
    items["phase"] == phase and items["register"] == REGISTER and items["by_scope"].keys() == MODES,
    "Different product set",
  )
  out = {}
  for scope, details in items["by_scope"].items():
    demand(details["engine"] == policy["scopes"][scope]["engine"], "Changed adjudicator")
    # Equal materials may share a task within a shard. Retain a single link per contract there.
    representatives = {}
    for k, r in rows.items():
      key = (pool[k]["batch"], r["source"])
      demand(representatives.setdefault(key, r) == r, "One source, different results")
    forms = verify_bundle(details, representatives, scope, history[scope], refs[scope])
    history[scope].update(forms)
    result = dict(forms=len(forms), earlier=len(details["excluded"]), classes=details["emitted"])
    if details["emitted"]:
      name = "texsys-harbor-v44-" + phase + "-" + scope + ".tar.gz"
      info = details["data"]
      result.update(archive=name, bytes=info["bytes"], sha=identity(info["archive"]))
      if artifacts:
        p = artifacts / name
        demand(
          not p.is_symlink() and p.stat().st_size == info["bytes"] and digest(p.read_bytes()) == info["archive"],
          "Changed package",
        )
    out[scope] = result
  return out


def controls(index, method, ref):
  before = index.read(ROOT + "checks/initial/result.json", method["initial"])
  after = index.read(ROOT + "checks/current.json", CONTROL)
  prior = {k: sum(len(before[n]["groups"][k]["tasks"]) for n in MODES) for k in before["declared"]["groups"]}
  target = {"inbox/complete", "inbox/inherited", "inbox/template"}
  demand(
    after["before"] == method["initial"]
    and after["method"] == ref
    and prior["composite"] == prior["two_layouts"] == 2
    and prior["two_domains"] == len(before["declared"]["groups"]["two_domains"]["tasks"]) == 1
    and all(len(before[scope]["groups"]["composite"]["tasks"]) == 1 for scope in MODES)
    and {k for k, r in after["groups"].items() if r["task"]} == target == after["outputs"].keys()
    and after["groups"].keys() == {"inbox/" + k for k in prior},
    "Control identity",
  )
  for k, cases in after["outputs"].items():
    demand(
      cases.keys() == {"reference", "missing", "invalid"}
      and all(
        r["task"] == after["groups"][k]["task"]
        and not r["product_release"]
        and ("deliverable" in r) == (r["status"] == "pass") == (n == "reference")
        for n, r in cases.items()
      ),
      "Delivery drift",
    )
  return dict(
    n=len(prior),
    issued=len(target),
    prior=sum(bool(v) for v in prior.values()),
    withdrawn=sum(v > 0 and "inbox/" + k not in target for k, v in prior.items()),
    prior_tasks=sum(prior.values()),
  )


def report(index, artifacts=None):
  reg = index.read(ROOT + "register.json", REGISTER)
  ref = reg["method"]
  meta = index.read(ROOT + "method.json", ref)
  pool = index.read(ROOT + "population.json", meta["source"])
  raw = census(index, pool["sources"])
  policy = meta["policy"]
  before = index.read(ROOT + "baseline.json", meta["prior"])
  base = index.read(ROOT + "control.json", before["control"])
  demand(
    before["inputs"] == base["population"] == meta["source"]
    and pool["engines"] == base["engines"]
    and base["engines"]["planes"] == mark(policy["scopes"]["planes"])
    and Counter(k for ids in pool["batches"].values() for k in ids) == Counter(raw.keys()),
    "Changed raw population",
  )
  history = memory(index, reg)
  out = dict(
    method=ref,
    product_release=False,
    prior=meta["prior"],
    controls=controls(index, meta, ref),
    phases={},
    previous_counts=reg["count"],
    human_seconds=None,
    specific_implementations=0,
  )
  membership = {}
  for k, r in raw.items():
    for token in [r["component"], (r["kind"], r["family"]), *(f["sha"] for f in r["files"].values())]:
      demand(membership.setdefault(token, r["phase"]) == r["phase"], "Family or file leaked")
  permit = CONTROL
  decisions = {}
  old = {}
  events = {}
  for phase, token in reg["phases"].items():
    sealed = index.read(ROOT + "results/" + phase + ".json", token)
    demand((sealed["phase"], sealed["method"], sealed["permit"]) == (phase, ref, permit), "Bad blind stage")
    current = {}
    aggregate = {}
    references = {s: {} for s in MODES}
    for i, key in sealed["workers"].items():
      obj = index.read(ROOT + "results/" + phase + ".worker-" + i + ".json", key)
      demand(
        obj["phase"] == phase
        and obj["permit"] == permit
        and obj["method"] == ref
        and obj["offset"] == int(i)
        and len(sealed["workers"]) == obj["count"]
        and not aggregate.keys() & obj["shards"].keys(),
        "Ambiguous batch",
      )
      aggregate.update(obj["shards"])
    demand(
      aggregate == sealed["shards"] and aggregate.keys() == {r["batch"] for r in raw.values() if r["phase"] == phase},
      "Partial source register",
    )
    for shard, pin in aggregate.items():
      q = index.read(ROOT + "results/" + shard + ".json", pin)
      members = q["groups"]
      record = q["record"]
      demand(
        q["shard"] == shard
        and q["method"] == ref
        and not record["product_release"]
        and record["method"] == mark(policy)
        and record["groups"] == len(members)
        and record["sources"] == len({r["source"] for r in members.values()})
        and members.keys() == set(pool["batches"][shard])
        and not current.keys() & members.keys()
        and Counter(r["status"] for r in members.values()) == record["states"],
        "Wrong dispatch receipt",
      )
      prior = {}
      for n in MODES:
        path = ROOT + "baseline/" + n + "/" + shard + ".json"
        baseline = index.read(path, before["results"][n]["shards"][shard])
        demand(
          baseline["control"] == before["control"]
          and baseline["shard"] == shard
          and baseline["route"] == n
          and baseline["groups"].keys() == members.keys(),
          "Unpaired control cohort",
        )
        prior[n] = baseline["groups"]
        references[n][shard] = record["releases"][n]
        demand(
          len({v["task"] for v in members.values() if v["scope"] == n and v["task"]})
          == record["summary"][n]["records"],
          "Wrong number of issued tasks",
        )
      for k, r in members.items():
        demand(raw[k]["batch"] == shard, "Renamed group")
        check_origin(raw[k], q["relations"].get(shard + "/" + k), r["source"])
        check_case(r, raw[k])
        older = [(t, v) for collection in prior.values() for t, v in collection[k]["tasks"].items()]
        demand(len(dict(older)) == len(older), "Task id collision")
        old[k] = dict(
          tasks=dict(older), misroute=family(raw[k]["kind"]) != "declared" and prior["declared"][k]["routed"]
        )
      current.update(members)
    jobs = index.read(ROOT + "marginal/" + phase + ".json", COSTS[phase])
    demand(
      (jobs["method"], jobs["record"], jobs["phase"]) == (ref, token, phase)
      and jobs["events"].keys() == {raw[k]["kind"] for k in current},
      "Changed sample",
    )
    timed = costs(jobs, raw, current)
    events.update(timed)
    current_report = summarize(current, old, raw, timed)
    current_report["bundles"] = bundles(index, phase, current, raw, history, references, artifacts, policy)
    out["phases"][phase] = current_report
    decisions.update(current)
    permit = token
  demand(decisions.keys() == raw.keys(), "Missing input group")
  out["overall"] = summarize(decisions, old, raw, events)
  hold = {k: v for k, v in decisions.items() if raw[k]["phase"] != "dev"}
  out["blind"] = summarize(hold, old, raw, {k: v for k, v in events.items() if k in hold})
  return out
