"""Account for every input, delivered contract and compatible old action in the six-scope editions."""

from collections import Counter, defaultdict
import directories as dr
from trials import demand, identity, digest

ROOT = "transfer-42/"
METHOD = "sha256:2516f8e4438808e34d703ef83949ac063f5c51292dbbb229e23ede78dccb7890"
HISTORY = "sha256:77870976cbaa49d6090d2f1b0ab8bb2f0f855b25860016082f92eb0fcda6af45"
END = "sha256:40257038db66028073d3d53302c6046fc8676c0d751e4e709fa68a2b8d8a3a6f"
REPLAY = "sha256:ccbfd1b412e9412755e4ab491bdaa96307088bbc338fd040a0ad68997270e915"
CLASH = "sha256:71c2b568854b09f53e8b9e3f0ee489c118c540dd65df739ee9b9ddb73e076536"
PRIORITY = ("identical", "same_material", "same_primary", "same_file", "other_material")


def history(index, config):
  links = defaultdict(dict)
  for key, item in config["inputs"].items():
    scope = item["scope"]
    review = index.read(key + "/audit/review.json", item["review"])
    trial = index.read(key + "/input.json", review["inputs"])
    turns = index.read(key + "/responses.json", item["responses"])
    previous = review["groups"][item["phase"]]
    members = trial["links"]["bindings"]
    demand(
      turns["controls"] == review["inputs"]
      and trial["method"] == review["protocol"]
      and trial["phase"] == item["phase"]
      and previous["actions"].keys() == members.keys() <= trial["units"].keys(),
      "Inconsistent trial",
    )
    for origin, token in item["origins"].items():
      index.read(origin, token)
    content = defaultdict(lambda: defaultdict(list))
    for turn in turns["requests"]:
      demand(turn["task"] in members and turn["role"] in ("direct", "program"), "Unexpected submission")
      content[turn["task"]][turn["role"]].append({k: turn[k] for k in ("index", "status", "request", "response")})
    for task, r in members.items():
      demand(
        r["contract"] == trial["units"][task]["contract"] and content[task].keys() == {"direct", "program"},
        "Submission contract drift",
      )
      links[scope][key, task] = (r, content[task])
  return links


def confirm_turn(r, s):
  demand(all(r[k] == s[k] for k in ("index", "status", "request", "response")), "Changed historical action")
  if r["status"] == "protocol":
    demand(identity(r["feedback"]) and not {"move", "new", "old", "same"} & r.keys(), "Awarded score to protocol error")
    return False
  old, new = r["old"], r["new"]
  demand(
    identity(r["move"])
    and old["status"] == r["status"]
    and r["same"] == all(old[k] == new[k] for k in ("outcome", "feedback")),
    "Invalid replay comparison",
  )
  for d in (old, new):
    demand(
      (d["status"] == "pass") == bool(d["rewards"]["reward"])
      and all(identity(d[x]) for x in ("checks", "feedback", "decision", "merit", "outcome")),
      "Unverified verdict",
    )
  if r["same"]:
    demand(all(old[t] == new[t] for t in ("status", "checks", "rewards", "value", "gap", "bound")), "Unreported change")
  return True


def verify_replay(result, book, targets, forms):
  counts = Counter(targets=len(forms), prior_tasks=len(book))
  channels = defaultdict(Counter)
  cases = result["tasks"]
  demand(
    sorted(r["form"] for r in cases.values()) == forms and cases.keys() <= targets.keys(), "Missing representative"
  )
  known = defaultdict(set)
  for a, (r, _) in book.items():
    known[r["observation"]].add(a)
  seen = set()
  for k, r in cases.items():
    link = r["link"]
    obs = identity(link["observation"])
    demand(
      obs not in seen
      and targets[k]["contract"] == link["contract"]
      and targets[k]["form"] == r["form"]
      and r["control"]["status"] == "pass"
      and r["control"]["rewards"]["at_bound"] == 1
      and r["primary"] == [r["witness"]["source"], r["witness"]["scope"]],
      "Invalid representative",
    )
    seen.add(obs)
    available = known[obs].copy()
    matched = set()
    valid = False
    for entry in r["matches"] + r["excluded"]:
      a = entry["group"], entry["task"]
      demand(a in available, "Unmatched or repeated action")
      available.remove(a)
      label = entry.get("relation", "incompatible")
      counts[label] += 1
      if label == "incompatible":
        demand("channels" not in entry and entry in r["excluded"], "Excluded action scored")
        continue
      before, turns = book[a]
      matched.add(label)
      demand(
        label in PRIORITY and before["contract"] == entry["contract"] and turns.keys() == entry["channels"].keys(),
        "Historical contract changed",
      )
      if label in ("same_primary", "same_file", "other_material"):
        level = (
          "same_primary"
          if r["primary"] == entry["primary"]
          else "same_file"
          if r["primary"][0] == entry["primary"][0]
          else "other_material"
        )
        demand(level == label, "Origin elevated")
      for channel, actions in entry["channels"].items():
        demand(1 <= len(actions) <= 3 and len(actions) == len(turns[channel]), "Missing turn")
        g = channels[label + "/" + channel]
        g["traces"] += 1
        issued = False
        for i, (v, old) in enumerate(zip(actions, turns[channel], strict=True), 1):
          demand(i == v["index"], "Wrong turn order")
          g["turns"] += 1
          g[v["status"]] += 1
          if confirm_turn(v, old):
            g["submitted"] += 1
            g["at_bound"] += v["new"]["rewards"]["at_bound"]
            counts["changed"] += int(not v["same"])
            counts["restored"] += 1
            issued = valid = True
          else:
            counts["protocol"] += 1
        g["with_actions"] += int(issued)
    group = next((v for v in PRIORITY if v in matched), "no_history")
    demand(not available and r["history"] == group, "Omitted history or false credit")
    counts["targets_" + group] += 1
    counts["with_actions"] += int(valid)
  demand(
    dict(counts) == result["counts"] and {n: dict(v) for n, v in channels.items()} == result["channels"],
    "Replay totals do not match",
  )
  return counts


def reconcile(index, phase, header, meta, src, scopes):
  phase38 = index.read(src["source"], src["receipt"])
  demand(meta["shards"].keys() == phase38["shards"].keys(), "Missing input shard")
  source = {}
  raw = {}
  outcomes = Counter()
  for shard, token in phase38["shards"].items():
    piece = index.read(dr.SOURCE + "run/shards/" + shard + ".json", token)
    source[shard] = piece["rows"]
    states = {n: v["admission"] for n, v in piece["rows"].items()}
    outcomes.update(states.values())
    tasks = piece["tasks"]
    raw.update({(shard, k): t for k, t in tasks.items() if t["scope"] != "base"})
    demand(
      meta["shards"][shard]
      == dict(
        groups=states,
        tasks=len(tasks),
        legacy=sum(t["scope"] == "base" for t in tasks.values()),
        receipt=piece["receipt"],
        content=piece["content"],
      ),
      "Unbound input shard",
    )
  observed = set()
  issued = set()
  unique = set()
  total = Counter()
  for scope, t in scopes.items():
    stamp = t["stamp"]
    h = header["scopes"][scope]
    r = stamp["summary"]
    records = stamp["entries"]
    forms = sorted({v["form"] for v in records.values() if "task" in v})
    demand(
      h["materials"] == r["materials"] == len(records)
      and records.keys() == t["sources"].keys()
      and h["tasks"] == r["records"] == sum("task" in v for v in records.values())
      and h["forms"] == forms
      and h["classes"] == len(forms) == r["classes"]
      and h["engine"] == stamp["engine"]
      and h["release"] == stamp["release"]
      and (not records or r["product_releases"] == 0),
      "Scope totals",
    )
    for k, v in records.items():
      demand(t["sources"][k], "Missing primary attachment")
      for shard, names in t["sources"][k].items():
        demand(names and set(names) <= source[shard].keys() and sorted(set(names)) == names, "Unknown supporting group")
        observed.update((shard, n) for n in names)
        if "task" in v:
          old = raw.pop((shard, scope + "/" + v["task"]), None)
          demand(
            old
            and names == old["groups"]
            and scope == old["scope"]
            and all(old[n] == v[n] for n in ("contract", "form")),
            "Rewritten task",
          )
          issued.update((shard, n) for n in names)
          unique.add((stamp["engine"], v["form"]))
          total["scoped_occurrences"] += 1
    total.update({n: h[n] for n in ("classes", "materials", "tasks")})
  total.update(
    dict(
      groups=sum(outcomes.values()),
      observed=len(observed),
      issued=len(issued),
      distinct=len(unique),
      clean=sum(source[s][k]["admission"] == "pass" for s, k in issued),
      legacy=sum(v["legacy"] for v in meta["shards"].values()),
    )
  )
  demand(
    not raw and dict(**total, states=dict(outcomes)) == header["summary"] == meta["summary"],
    "Incomplete release " + phase,
  )


def joint(info, scopes):
  def view(k):
    return scopes[k]["stamp"]["entries"]

  supply, central, pairs = map(view, ("dualfeed", "central", "joint"))
  needs = {k for k, v in central.items() if "task" in v and "task" in supply[k]}
  demand(needs == pairs.keys() and info["claims"].keys() == central.keys() <= supply.keys(), "Incorrect joint coverage")
  before = Counter()
  after = Counter()
  for k, z in info["claims"].items():
    old, new = z["original"], z["combined"]
    before[old["status"]] += 1
    after[new.get("classification", new["status"])] += 1
    if k not in needs:
      demand(old["status"] == new["status"] == "indeterminate", "Missing parents credited")
      continue
    paths = [
      i for i, d in enumerate(old["connections"]) if all(min(m.values()) == 0 for m in d["deficits_w30"].values())
    ]
    demand(
      len(old["connections"]) == 3 and paths == old["viable"] and bool(paths) == (old["status"] == "pass"),
      "Stale independent assessment",
    )
    if "task" in pairs[k]:
      a, b = new["baseline"]
      c, d = new["components"]
      demand(
        new["status"] == "pass"
        and new["form"] == pairs[k]["form"]
        and new["best"] == pairs[k]["metrics"]["plan"]
        and new["old_wiring"] == paths
        and new["difference"] == c * b + d * a - 2 * a * b >= 0
        and new["flow"]["pass_all"]
        and all(min(v.values()) == 0 for v in new["flow"]["deficits_w30"].values()),
        "Joint flow or price changed",
      )
  demand(info["original"] == dict(before) and info["coupling"] == dict(after), "Unreported clash")
  return dict(original=dict(before), coupling=dict(after))


def report(index, study, artifacts=None):
  method = index.read(ROOT + "method.json", METHOD)
  config = index.read(ROOT + "replay/method.json", HISTORY)
  demand(
    method["input"] == dr.POLICY
    and method["population"] == dr.INPUT
    and method["compiler"]["engine"] == study["engine"]
    and method["compiler"]["scopes"] == study["scope"] == config["engines"]
    and config["edition"] == METHOD,
    "Wrong method",
  )
  histories = history(index, config)
  current = old = None
  registry = {k: set() for k in dr.SCOPES}
  phases = {}
  for p, src in study["phases"].items():
    path = ROOT + p + ".json"
    reissue = ROOT + "replay/" + p + ".json"
    header = index.read(path)
    trace = index.read(reissue)
    demand(
      header["phase"] == trace["stage"] == p
      and header["method"] == METHOD
      and header["source"] == src["receipt"]
      and header["previous"] == current
      and not header["partial"]
      and not trace["pilot"]
      and trace["method"] == HISTORY
      and trace["prior"] == old
      and trace["release"] == index.inputs[path]
      and trace["model_calls"] == 0,
      "Unregistered edition or replay",
    )
    current = index.inputs[path]
    old = index.inputs[reissue]
    folder = ROOT + "collection/" + p + "/"
    meta = index.read(folder + "edition.json", header["edition"])
    timing = index.read(folder + "timing.json")
    demand(
      timing["receipt"] == header["edition"]
      and timing["human_seconds"] is None
      and header["timing"]["manual_seconds"] is None
      and meta["method"] == dr.stamp(method["compiler"])
      and not meta["product_release"]
      and meta["scopes"].keys() == header["scopes"].keys() == trace["scopes"].keys() == dr.SCOPES,
      "Changed source set",
    )
    scopes = {n: index.read(folder + n + "/record.json", v) for n, v in meta["scopes"].items()}
    reconcile(index, p, header, meta, src, scopes)
    duties = joint(index.read(ROOT + p + "-duties.json", header["duties"]), scopes)
    results = {}
    total = Counter()
    for name, m in header["scopes"].items():
      stamp = scopes[name]["stamp"]
      demand(
        m["engine"] == config["engines"][name]
        and len(registry[name].intersection(m["forms"])) == m["earlier"]
        and bool(m["archive"]) == bool(m["classes"]),
        "Wrong release or old class count",
      )
      registry[name].update(m["forms"])
      targets = {v["task"]: v for v in stamp["entries"].values() if "task" in v}
      results[name] = {k: v for k, v in m.items() if k != "forms"}
      actions = trace["scopes"][name]
      counts = verify_replay(actions, histories[name], targets, m["forms"])
      total.update(counts)
      results[name].update(replay=dict(counts), channels=actions["channels"])
      if m["archive"]:
        tag = "v42-" + name + "-library-" + p
        bundle = index.read(ROOT + "bundles/" + p + "/bundle-" + tag + ".json", m["archive"])
        demand(
          all(bundle[t] == stamp[t] for t in ("release", "summary", "engine", "selection")),
          "Different archive manifest",
        )
        data = bundle["data"]
        filename = "texsys-harbor-" + tag + ".tar.gz"
        results[name].update(file=filename, bytes=data["bytes"], digest=identity(data["archive"]))
        if artifacts:
          f = artifacts / filename
          demand(
            not f.is_symlink() and f.stat().st_size == data["bytes"] and digest(f.read_bytes()) == data["archive"],
            "Unbound task archive",
          )
        if p != "dev":
          planned = index.read(ROOT + "models/" + name + "/trial-" + p + "/input.json")
          demand(
            planned["method"] == METHOD
            and planned["phase"] == p
            and planned["links"]["bindings"] == {k: v["link"] for k, v in actions["tasks"].items()},
            "Different public problem",
          )
    s = header["summary"]
    demand(total["targets"] == s["classes"], "Replay scope")
    phases[p] = dict(
      source=path,
      receipt=current,
      replay=old,
      summary=s,
      scopes=results,
      history=dict(total),
      duties=duties,
      timing=header["timing"],
      seconds_offline=trace["machine_seconds"],
      earlier=sum(r["earlier"] for r in results.values()),
    )
  demand(current == END and old == REPLAY, "Incomplete release chain")
  clip = index.read(ROOT + "composition.json", CLASH)
  entry = clip["trace"]
  demand(
    entry["edition"] == END
    and entry["duties"] == header["duties"]
    and entry["sha256"] == results["joint"]["digest"]
    and clip["profile"]["digest"] == trace["scopes"]["joint"]["tasks"][entry["task"]]["link"]["contract"],
    "Unbound archived pair",
  )
  return dict(
    method=METHOD,
    policy=HISTORY,
    phases=phases,
    clash=CLASH,
    additional_model_calls=0,
    scope_classes={k: len(v) for k, v in registry.items()},
  )
