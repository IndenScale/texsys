"""Reconcile targeted issuance and omitted work with the full directory records."""

from collections import Counter, defaultdict

import directories as dr
from trials import demand

ROOT = "transfer-40/"
METHOD = "sha256:b8faf39c4e1af65aabed36f7c6e1dc8c621c25b0fc925f3f182aa39ab95a2b4b"
TARGETS = {
  "declared": {"keyboard"},
  "paired": {"keyboard", "terminals"},
  "joint": {"schedule"},
  "central": {"schedule"},
  "dualfeed": {"schedule"},
  "clearance": {"outline"},
}


def controls(record, expected, old, study, mode):
  proof = record["check"]
  scope = record["scope"]
  active = set(expected) | ({"central", "dualfeed"} if "joint" in expected else set())
  readers = set.union(*(TARGETS[k] for k in expected))
  clock = record["cost"]
  total = record["summary"]
  prior = record["prior"]
  demand(
    scope["selected"] == sorted(set(expected))
    and set(scope["order"]) == active
    and set(scope["support"]) == active - set(expected)
    and set(scope["unassessed"]) == dr.SCOPES - active
    and set(scope["readers"]) == readers
    and record["readings"].keys() <= readers
    and record["engine"] == study["engine"]
    and clock["human_seconds"] is None
    and not record["product_release"]
    and total["by_target"].keys() == set(expected)
    and set(clock["scopes"]) == active,
    "Scope or dependency drift",
  )
  demand(
    sum(record["readings"].values()) == total["requests"] == clock["requests"]
    and total["omitted"] == clock["omitted"] == clock["potential"] - clock["requests"]
    and clock["read"]["reused"] == (total["requests"] if mode == "same" else 0)
    and prior == clock["replay"]
    and bool(prior) == (mode == "same")
    and total["groups"] == len(old["rows"]),
    "Incorrect accounting",
  )
  tasks = {k: r for k, r in old["tasks"].items() if r["scope"] in expected}
  reached = {k for k, r in old["rows"].items() if set(r["tasks"]) & tasks.keys()}
  demand(
    proof["components"].keys() == active and proof["prior"] == len(tasks) and proof["issued"] == total["tasks"],
    "Task population mismatch",
  )
  same = not any(proof[k] for k in ("bindings", "missing", "extra", "changed"))
  for n, v in proof["components"].items():
    demand(v["full"] == old["components"][n] and v["new"] == v["released"] + v["withheld"], "Lost prerequisite")
    same = (
      same
      and v["before"] == v["after"]
      and v["full"] == v["local"]
      and not any(v[k] for k in ("missing", "extra", "changed"))
    )
  demand(
    same == proof["identical"] and (mode == "cold" or not record["delta"] and same), "Unexplained projection drift"
  )
  if same:
    demand(
      dr.stamp(tasks) == proof["contracts"] and len(tasks) == proof["issued"] and total["issued"] == len(reached),
      "Different contracts or source membership",
    )
  return {dr.form(v) for v in tasks.values()}


def mode_report(index, source, p, mode, previous, config):
  prefix = ROOT + mode + "/"
  doc = prefix + p + ".json"
  cohort = index.read(doc)
  demand(
    cohort["phase"] == p
    and not cohort["partial"]
    and cohort["method"] == METHOD
    and cohort["mode"] == mode
    and cohort["source"] == source["receipt"]
    and cohort["previous"] == previous
    and cohort["complete"]
    and not cohort["errors"],
    "Incomplete target run",
  )
  launch = index.read(source["source"], source["receipt"])
  demand(cohort["shards"].keys() == launch["shards"].keys(), "Shard denominator")
  known = set()
  elapsed = 0
  for token in cohort["probes"]:
    entry = index.read(prefix + "partial/" + token[7:] + ".json", token)
    demand(
      entry["method"] == METHOD
      and entry["mode"] == mode
      and entry["phase"] == p
      and entry["partial"]
      and not known & entry["shards"].keys()
      and all(cohort["shards"].get(k) == r for k, r in entry["shards"].items()),
      "Invalid pilot",
    )
    known.update(entry["shards"])
    elapsed += entry["elapsed"]
  demand(elapsed == cohort["earlier_seconds"], "Invalid elapsed time")
  counts = defaultdict(Counter)
  forms = defaultdict(set)
  readings = defaultdict(Counter)
  for shard, pin in cohort["shards"].items():
    original = launch["shards"][shard]
    prior = index.read(dr.SOURCE + "run/shards/" + shard + ".json", original)
    rec = index.read(prefix + "shards/" + shard + ".json", pin)
    demand(
      rec["shard"] == shard
      and rec["mode"] == mode
      and rec["original"] == prior["receipt"]
      and rec["source"] == original,
      "Different original collection",
    )
    selected = (
      config["goals"]
      if mode == "same"
      else {
        k: v
        for k, v in config["controls"].items()
        if k != "auxiliary" or any(r["kind"] == "publication" for r in prior["rows"].values())
      }
    )
    demand(rec["results"].keys() == selected.keys(), "Unscheduled calls")
    for name, r in rec["results"].items():
      f = controls(r, selected[name], prior, config, mode)
      forms[name].update(f)
      readings[name].update(r["readings"])
      s = r["summary"]
      counts[name].update(
        dict(
          n=s["groups"],
          requests=s["requests"],
          omitted=s["omitted"],
          observed=s["observed"],
          tasks=s["tasks"],
          issued=s["issued"],
          clean=s["clean"],
          errors=s["errors"],
          seconds=r["elapsed"],
          reused=r["cost"]["read"]["reused"],
          changed=len(r["delta"]),
          inconsistent=int(not r["check"]["identical"]),
          compared=1,
        )
      )
  summary = {
    name: dict(v, seconds_total=round(v["seconds"], 6), readers=dict(readings[name]), classes=len(forms[name]))
    for name, v in counts.items()
  }
  return dict(receipt=index.inputs[doc], source=doc, seconds=cohort["elapsed"] + elapsed, questions=summary)


def margins(index, book, p, source, study):
  prefix = ROOT + "cost/" + p
  record = index.read(prefix + ".json")
  demand(
    record["stage"] == p
    and record["source"] == (None if p == "dev" else source["receipt"])
    and record["method"] == METHOD,
    "Invalid comparison group",
  )
  pairs = {n: v for n, v in dr.measured_pairs(book["groups"], p) if n.endswith("-0")}
  demand(pairs.keys() == record["measurements"].keys(), "Unplanned comparison")
  groups = {}
  for k, pair in pairs.items():
    case = index.read(prefix + "/" + k + ".json", record["measurements"][k])
    demand(
      case["inputs"] == pair
      and case["status"] == "ok"
      and case["equality"]
      and case["withdrawal"]
      and case["no_error"],
      "Unvalidated comparison",
    )
    sets = case["results"]
    demand(
      sets["add"]["content"] == sets["cold"]["content"] != sets["change"]["content"] == sets["fresh"]["content"]
      and sets.keys() == {"one", "cold", "change", "fresh", "add"}
      and all(v["engine"] == study["engine"] for v in sets.values()),
      "Changed candidate",
    )
    groups[k] = dict(
      aims=case["aims"],
      issued=sets["add"]["summary"]["issued"],
      added=sets["add"]["elapsed"],
      cold=sets["cold"]["elapsed"],
      withdrawal=sets["change"]["elapsed"],
      full=sets["fresh"]["elapsed"],
      read=sets["add"]["summary"]["requests"],
      shared=sets["add"]["read"]["reused"],
    )
  return groups


def report(index, study, *, phases=tuple(dr.PHASE), cost=True):
  config = index.read(ROOT + "method.json", METHOD)
  book = index.read(dr.SOURCE + "population.json", dr.INPUT)
  demand(
    config["submission"] == study["policy"] == dr.POLICY
    and config["input"] == dr.INPUT
    and config["compiler"]["engines"] == study["scope"]
    and config["engine"] == dr.stamp(config["compiler"])
    and tuple(phases) == tuple(dr.PHASE)[: len(phases)],
    "Changed evaluator",
  )
  for path, token in config["origin"].items():
    index.read(ROOT + "origin/" + path, token)
  previous = dict(same=None, cold=None)
  out = dict(method=METHOD, phases={})
  for phase in phases:
    record = {}
    base = study["phases"][phase]
    for mode in previous:
      run = mode_report(index, base, phase, mode, previous[mode], config)
      previous[mode] = run["receipt"]
      record[mode] = run
    if cost:
      record["cost"] = margins(index, book, phase, base, config)
    out["phases"][phase] = record
  return out
