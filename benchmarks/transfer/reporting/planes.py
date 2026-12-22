"""Count comparable products, old coverage, stock constraints and complete loss exercises."""

from collections import Counter
from statistics import median
from trials import demand, digest, canonical, identity


ROOT = "transfer-43/"
METHOD = "sha256:6233ec53c54118c6fb3a06fe08513fcdcfdb9dfccf3987a956e5aef4b1c39875"
SEALS = {
  "dev": (
    "sha256:5873dd8e4b32ca5b2c99fecfacb048c9568bc632f56488fcfc521b9e10572e3b",
    "sha256:d9321d3103b9e92a94afd42ffe619da0c06f8eee32bd13c35750d21b7cf7c1bc",
  ),
  "first": (
    "sha256:28979abe1c24f3965244a41ab62f417deff3611f4300e326a2f8ff0bdffff6d9",
    "sha256:986fded1644a231734241ebb28ccbe6488bb606aa648235f5623ea3f7e3d7dda",
  ),
  "second": (
    "sha256:a6ae407e3ba0fa54285d2101de43b7f8961955bb2bb0986e175575a9d0fdb123",
    "sha256:c62e2a07f181ebc41921e01efee7730f64a7c63b8ad56114bd8660c73f9c4208",
  ),
}


def key(value):
  return digest(canonical(value))


def price(events):
  return {
    mode: round(median(v[mode]["seconds"] for v in events), 6) if events else None
    for mode in ("added", "cold", "changed", "fresh")
  }


def cost(doc, report, pin):
  demand(
    doc["phase"] == report["phase"] and doc["report"] == pin and doc["manual_seconds"] is None,
    "Cost from a different trial",
  )
  data = report["rows"]
  events = {}
  demand(set(doc["groups"]) == {"ports", "declaration"}, "Missing measurement")
  for kind, group in doc["groups"].items():
    seen = set()
    chosen = []
    for k, r in sorted(data.items()):
      if r["kind"] == kind and r["task"] and r["source"] not in seen:
        chosen.append([k, r["source"]])
        seen.add(r["source"])
      if len(chosen) == 6:
        break
    demand(
      group["chosen"] == chosen and len(group["measurements"]) == max(0, len(chosen) - 1), "Changed marginal controls"
    )
    for i, e in enumerate(group["measurements"], 1):
      add = e["added"]
      change = e["changed"]
      k = e["source"]
      demand(
        [k, e["original"]] == chosen[i]
        and add["identity"] == e["cold"]["identity"] != change["identity"] == e["fresh"]["identity"]
        and change["cached"] == add["cached"] == add["shared"] == i
        and add["read"] == change["read"] == 1
        and add["issued"] == i + 1
        and change["issued"] == i
        and add["links"]["set/" + k]["task"] == data[k]["task"]
        and change["links"]["set/" + k]["status"] == "indeterminate"
        and add["links"].keys() == {"set/" + n for n, _ in chosen[: i + 1]} == change["links"].keys()
        and all(t == change["links"][n] for n, t in add["links"].items() if n != "set/" + k),
        "Unreliable change invalidation",
      )
    events[kind] = group["measurements"]
  return events


def summarize(rows, counts, checks, inputs, history):
  jobs = [r for r in rows if r["task"]]
  issued = {r["source"]: r for r in jobs}
  unique = [r for r in rows if r["entity"] and counts[r["entity"]] == 1]
  members = [r for r in unique if r["task"]]
  forms = {r["form"] for r in jobs}

  def rates(r):
    return {speed for links, _ in inputs[r["source"]]["facts"]["classes"] for speed in links}

  def platform(rs):
    return len({tuple(r["id"][:2]) for r in rs if r["kind"] == "ports"})

  modes = {}
  for name in ("normal_only", "single_end"):
    simulated = [checks[k][name] for k in issued]
    modes[name] = dict(
      refused=sum(bool(s["breaches"]) for s in simulated), strictly_cheaper=sum(s["delta"] > 0 for s in simulated)
    )
  return dict(
    groups=len(rows),
    previous=sum(r["existing"] for r in rows),
    as_keyboard=sum(r["keyboard"] for r in rows),
    original=sum(bool(r["old_tasks"]) for r in rows),
    observed=sum(r["read"] == "pass" for r in rows),
    feasible=len(jobs) + sum(r["reason"] == "no_quality_alternative" for r in rows),
    issued=len(jobs),
    increment=sum(not r["existing"] for r in jobs),
    unique_sources=len(issued),
    labels=len(unique),
    named=len(members),
    new_named=sum(not r["existing"] for r in members),
    existing_labels=sum(r["existing"] for r in unique),
    platforms=platform(rows),
    covered_platforms=platform(jobs),
    vendors=len({r["id"][0] for r in rows}),
    covered_vendors=len({r["id"][0] for r in jobs}),
    classes=len(forms),
    novel_classes=len(forms - history),
    controls=18 * len(issued),
    schedules=2 * len(issued),
    coupled=sum(r["shared"] for r in issued.values()),
    views=dict(Counter(r["view"] for r in jobs)),
    mixed_rates=sum(len(rates(r)) > 1 for r in issued.values()),
    with_400g=sum(max(rates(r)) >= 400 for r in issued.values()),
    blockers=dict(Counter(r["reason"] for r in rows if not r["task"])),
    decisions=modes,
    manual_seconds=None,
    product_specific_code=0,
    product_releases=0,
  )


def confirm(entry, q, multi):
  demand(
    entry["controls"] == 18 and q.keys() == {"reference", "alternative", "normal_only", "single_end"},
    "Unexercised problem",
  )
  for role, field in [("reference", "value"), ("alternative", "next")]:
    item = q[role]
    demand(
      identity(item["sheet"])
      and identity(item["digest"])
      and 1 <= item["ends"] <= 48
      and item["index"] == entry["metrics"][field],
      "Non-replayable plan",
    )
  demand(q["reference"]["index"] < q["alternative"]["index"], "Missing quality contrast")
  for mode in ("normal_only", "single_end"):
    trial = q[mode]
    demand(
      identity(trial["digest"])
      and trial["status"] in ("pass", "fail")
      and (trial["status"] == "fail") == bool(trial["breaches"])
      and trial["delta"] >= 0
      and all("/after_loss_" in t for t in trial["breaches"])
      and (trial["delta"] == 0 or trial["breaches"])
      and (mode != "single_end" or multi or trial["status"] == "pass"),
      "Unsupported shortcut decision",
    )


def report(index, artifacts=None):
  spec = index.read(ROOT + "method.json", METHOD)
  manifest = index.read(ROOT + "population.json", spec["pool"])
  baseline = index.read(ROOT + "original.json", spec["baseline"])
  pool = manifest["entries"]
  demand(
    baseline["population"] == spec["pool"] and baseline["shards"].keys() == manifest["batches"].keys(),
    "Incorrect initial run",
  )
  previous = {}
  seen = {}
  for shard, seal in baseline["shards"].items():
    b = index.read(ROOT + "original/" + shard + ".json", seal)
    demand(
      b["compiler"] == baseline["compiler"]
      and b["population"] == spec["pool"]
      and b["groups"].keys() == set(manifest["batches"][shard])
      and not previous.keys() & b["groups"].keys(),
      "Incomplete preflight",
    )
    previous.update(b["groups"])
  for phase, seal in spec["prior"].items():
    earlier = index.read("transfer-31/group-" + phase + ".json", seal)
    demand(earlier["index"] == manifest["catalog"] and earlier["phase"] == phase, "Wrong historical membership")
    seen[phase] = earlier["members"]
  demand(previous.keys() == pool.keys(), "Changed fleet")
  data = {}
  replays = {}
  observations = {}
  phases = {}
  chain = None
  events = {k: [] for k in ("ports", "declaration")}
  components = {}
  for phase, (pin, budget) in SEALS.items():
    docs = ROOT + "results/" + phase
    d = index.read(docs + ".json", pin)
    info = d["body"]
    stamp = index.read(docs + "/stamp.json", d["stamp"])
    extra = index.read(docs + "/exercise.json", d["exercise"])
    obs = index.read(docs + "/observations.json")
    run = index.read(ROOT + "runs/" + phase + ".json")
    package = index.read(ROOT + "packages/bundle-v43-planes-" + phase + ".json")
    demand(
      d["phase"] == phase
      and d["previous"] == chain
      and d["method"] == METHOD
      and not info["product_release"]
      and not d["product_release"]
      and d["complete"]
      and d["package"] == package
      and all(run[x] == d[x] for x in ("method", "phase", "previous", "receipt"))
      and info["method"] == key(spec["policy"])
      and info["release"] == stamp["release"] == package["release"]
      and stamp["engine"] == spec["policy"]["engine"] == package["engine"]
      and stamp["summary"] == info["summary"] == package["summary"]
      and stamp["selection"] == package["selection"],
      "Wrong or unsealed trial",
    )
    if artifacts is not None:
      p = artifacts / ("texsys-harbor-v43-planes-" + phase + ".tar.gz")
      demand(
        not p.is_symlink()
        and p.stat().st_size == package["data"]["bytes"]
        and digest(p.read_bytes()) == package["data"]["archive"],
        "Archive changed",
      )
    chain = pin
    raw = {}
    expected = {k for k, v in pool.items() if v["phase"] == phase}
    demand(
      d["rows"].keys() == expected and expected.isdisjoint(data) and len(expected) == info["groups"],
      "Incomplete collection",
    )
    for k, r in d["rows"].items():
      source = pool[k]
      identity_key = r["source"]
      demand(components.setdefault(source["component"], phase) == phase, "Connected component across phases")
      files = {name: f["sha"] for name, f in source["files"].items()}
      missing = bool(source["missing"])
      raw[source["batch"] + "/" + k] = dict(files=files, missing=missing, source=identity_key)
      v = obs[identity_key]
      legacy = previous[k]
      old = seen[source["earlier"]][source["prior"]] if source["prior"] else None
      held = old is not None and old["decision"]["status"] == "pass"
      demand(
        identity_key == key(dict(sources=sorted(files.values()), missing=missing))
        and r["kind"] == source["kind"]
        and r["read"] == v["status"]
        and r["baseline"] == legacy["admission"]
        and r["old_tasks"] == len(legacy["tasks"])
        and r["rack"] == held
        and r["existing"] == bool(legacy["tasks"] or held or (old and old["old_tasks"]))
        and (not old or not old["entity"] or r["entity"] == old["entity"])
        and (not missing or r["reason"] == "missing_member"),
        "Wrong source or prior attribution",
      )
      entry = stamp["entries"].get(identity_key)
      if entry:
        shared = any(len(links) > 1 for links, n in v["facts"]["classes"])
        demand(
          entry.get("task") == r["task"]
          and entry["admission"] == r["status"]
          and entry.get("blocker") == r["reason"]
          and entry.get("form") == r["form"]
          and shared == r["shared"]
          and v["origin"]["view"] == r["view"],
          "Issued task or scope drift",
        )
        if r["task"]:
          confirm(entry, extra[identity_key], shared)
      else:
        demand(
          not r["task"] and r["status"] == v["status"] == "indeterminate" and r["reason"] == v["reason"],
          "Withheld observation misreported",
        )
      data[k] = dict(**r, phase=phase, id=source["identity"], keyboard="keyboard" in legacy["bindings"])
    demand(
      key([spec["policy"], raw, obs, stamp]) == info["identity"]
      and {r["source"] for r in raw.values()} == obs.keys()
      and not observations.keys() & obs.keys()
      and {k for k, v in obs.items() if v["status"] == "pass"} == stamp["entries"].keys()
      and {r["source"] for r in d["rows"].values() if r["task"]} == extra.keys()
      and len(extra) == info["summary"]["records"]
      and not replays.keys() & extra.keys(),
      "Package or observation lineage drift",
    )
    observations.update(obs)
    replays.update(extra)
    prices = cost(index.read(ROOT + "cost/" + phase + ".json", budget), d, pin)
    for kind, items in prices.items():
      events[kind].extend(items)
    phases[phase] = dict(
      release=info["release"], seconds=d["seconds"], build=d["clock"]["seconds"], package=package["data"], reference=pin
    )
  demand(pool.keys() == data.keys(), "Incomplete evidence")
  counts = Counter(r["entity"] for r in data.values() if r["entity"])
  history = set()
  for phase in [*SEALS, "all"]:
    group = [r for r in data.values() if phase == "all" or r["phase"] == phase]
    stats = phases.setdefault(phase, {})
    for kind in (*events, "combined"):
      subset = [r for r in group if kind == "combined" or r["kind"] == kind]
      stats[kind] = summarize(subset, counts, replays, observations, history if phase != "all" else set())
    history.update(r["form"] for r in group if r["task"])
  margins = {k: dict(pairs=len(v), median=price(v), manual_seconds=None) for k, v in events.items()}
  return dict(method=METHOD, evaluator=spec["policy"]["engine"], phases=phases, marginal=margins)
