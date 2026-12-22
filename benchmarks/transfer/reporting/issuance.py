"""Recompute sampling denominators, coordinate transport and repeated-evaluation measurements."""

from collections import Counter
from itertools import combinations
from statistics import mean
from trials import demand, identity, digest

PREFIX = "transfer-30/"
REGISTER = "sha256:9f0c7363aed5ebad80da13d4ef5728a5e30d8e2a571291c97086f8fe1dbef509"
STUDY = "sha256:60b48b4cff1571e0b736b4355a5c182a84b49d9c3259d6357427a62847741085"
DISPATCH = "sha256:8a4e7ced5b5e4520f9ccdc6688d43b6110468fc15b052393132ca5862e12daa5"
MAPPING = "sha256:aa97e87a179195273891a3151c916c33c22aae29c68b0944916b13be25d14a8f"
SAMPLE = "sha256:bd7822c94d4a63ee0d7cbef7f92710c330402f51eaa689a12aee26227597f659"
ARCHIVES = {
  "form": "sha256:b37b44c9b592844df83ba70dee22b13c1bf090457ff85f4a6ef890f81e432427",
  "visible": "sha256:2168ffa70aac3d82ffc07bb76830be39ed827e4b15701212d0c819f588082ac2",
}


def pool(records):
  return dict(
    members=len(records),
    contracts=len({v["contract"] for v in records.values()}),
    observations=len({(v["scope"], v["visible"]) for v in records.values()}),
    forms=len({(v["scope"], v["cell"]) for v in records.values()}),
  )


def old(index, study, replay, registry):
  all_rows = {}
  phases = {}
  for area, seal in study["studies"].items():
    r = index.read(PREFIX + "original-" + area + ".json", seal)
    t = index.read(PREFIX + "time-" + area + ".json")
    actual = replay["replay"][area]
    demand(
      r["policy"] == REGISTER
      and r["area"] == area
      and t["receipt"] == seal
      and r["groups"].keys() == actual.keys()
      and not (r["records"].keys() & all_rows.keys()),
      "Altered sampling cohort",
    )
    for k, v in r["records"].items():
      m = registry["batches"][v["batch"]]
      demand(
        k == v["batch"] + "/" + v["name"] and m["area"] == area and m["stage"] == v["stage"], "Mismatched task lineage"
      )
    all_rows.update(r["records"])
    group = pool(r["records"])
    summary = r["summary"]
    demand(
      (group["contracts"], group["observations"], group["forms"])
      == (summary["contracts"], summary["visible"], summary["classes"]),
      "Different input axis",
    )
    counts = Counter()
    for key, v in actual.items():
      initial = r["groups"][key]
      demand(
        not v["new_swaps"]
        and initial["classes"] == v["forms"]
        and len(initial["rename_counts"]) == registry["renames"]
        and sum(initial["rename_counts"]) == v["renames"]
        and initial["order_flip"] == v["reverse"],
        "Order effects disagree",
      )
      if key.startswith("stage/"):
        counts.update(
          dict(
            forms=v["forms"],
            old_changed=len(initial["changed"]),
            old_renamed=v["renames"],
            new_renamed=v["new_swaps"],
            reversed=v["reverse"],
            draws=v["forms"] * registry["renames"],
          )
        )
    phases[area] = dict(
      **group,
      orders=dict(counts),
      controls=summary["controls"],
      cost_ms={k: v for k, v in t.items() if k.endswith("_ms")},
    )
  return all_rows, phases


def check_panel(rows, doc):
  totals = pool(rows)
  demand(
    doc["totals"] == totals
    and sum(v["new_forms"] for v in doc["stage"].values()) == totals["forms"]
    and sum(v["new_views"] for v in doc["stage"].values()) == totals["observations"],
    "Contaminated novelty counts",
  )
  for mode, axis in [("form", "forms"), ("contract", "contracts"), ("visible", "observations")]:
    demand(doc["modes"][mode]["retained"] == totals[axis], "Changed representative count")
  return totals


def publication(index, axis, records, selection, artifacts):
  record = index.read(PREFIX + "packed-" + axis + ".json", ARCHIVES[axis])
  output = record["output"]
  demand(record["selection"] == STUDY and output["selection"] == selection["attestation"], "Wrong release")
  counts = {}
  identities = set()
  for name, r in output["releases"].items():
    members = r["cases"]
    for key, uid in members.items():
      row = records[uid]
      identity = (r["scope"], row[axis])
      demand(
        row["name"] == key and row["scope"] == r["scope"] and identity not in identities, "Unregistered publication"
      )
      identities.add(identity)
    counts[name] = len(members)
  demand(selection["retained"] == len(identities), "Missing release")
  if artifacts:
    p = artifacts / record["name"]
    demand(
      p.is_file()
      and not p.is_symlink()
      and p.stat().st_size == record["archive"]["bytes"]
      and digest(p.read_bytes()) == record["archive"]["archive"],
      "Archive changed",
    )
  return dict(name=record["name"], **record["archive"], groups=counts)


def relocation(index):
  plan = index.read(PREFIX + "relocation.json", MAPPING)
  demand(plan["cohort"] == REGISTER, "Different relocation")
  result = {}
  for key in ["legacy", "native", "crossover", "repaired", "meter"]:
    path = PREFIX + key + "-relocated.json"
    record = index.read(path)
    demand(record["policy"] == MAPPING and record["mode"] == key, "Changed move semantics")
    data = record["details"]
    times = index.read(PREFIX + key + "-relocated-time.json")
    demand(times["report"] == index.inputs[path], "Unrelated timing")
    if key == "meter":
      values = [v for r in data["contracts"].values() for v in r["variants"]]
      counter = Counter()
      for item in values:
        demand(
          not item["stats"]["changed"] and sorted(item["indexes"]) == list(range(len(item["indexes"]))),
          "Different weighted readings",
        )
        counter.update(item["stats"])
      result[key] = dict(
        variants=len(values),
        contracts=len(data["contracts"]),
        sources=sum(data["sites"].values()),
        outcomes=dict(counter),
        time_ms=times["elapsed_ms"],
      )
    else:
      total = Counter()
      for case in data["cohorts"].values():
        for check in case["receipts"]:
          order = check["bijection"]
          demand(sorted(order) == list(range(len(order))), "Not a bijection")
          total.update(check["totals"])
      demand(
        all(total[k] == data["summary"].get(k, 0) for k in total)
        and not total["aligned_difference"]
        and not total["broken"],
        "Coordinate exchange mismatch",
      )
      result[key] = dict(**data["summary"], time_ms=times["elapsed_ms"])
  return result


def repeated(index, seal):
  study = index.read(PREFIX + "repetition.json", SAMPLE)
  doc = index.read(PREFIX + "repeatability.json", seal)
  expect = study["policy"]["passes"]
  demand(
    doc["input"] == SAMPLE
    and study["policy"]["source"] == ARCHIVES["form"]
    and set(expect) == doc["reviews"].keys()
    and set(study["groups"]) == doc["records"].keys(),
    "Unpaired stability study",
  )
  for k, pin in doc["reviews"].items():
    review = index.read(PREFIX + "round-" + k + "/audit/review.json", pin)
    demand(
      review["experiment"] == SAMPLE and review["iteration"] == k and review["groups"].keys() == doc["groups"].keys(),
      "Changed repeat inputs",
    )
    for group, r in review["groups"].items():
      expected = study["groups"][group]["subjects"]
      demand(expected.keys() == r["actions"].keys() == doc["records"][group].keys(), "Missing repeats")
      for name, row in r["actions"].items():
        member = doc["records"][group][name]
        for role, c in member["controls"].items():
          demand(all(c[f] == row[role][f] for f in c), "Fixed answer changed")
        for role, arm in member["arms"].items():
          event = arm["history"][k]
          demand(
            all(row[role][f] == v for f, v in event["record"].items())
            and row[role]["chain"] == event["chain"]
            and row[role]["original_index"] == event["chosen"],
            "Mismatched outcome",
          )

  def summarize(rows, summary):
    demand(len(rows) == summary["tasks"], "Incomplete group")
    for role, metrics in summary["arms"].items():
      events = [r["arms"][role] for r in rows]
      demand(
        all(
          set(e["pairs"]) == {"".join(ks) for ks in combinations(expect, 2)}
          and len({v["steps"][0]["request"] for v in e["history"].values()}) == 1
          for e in events
        ),
        "Changed question",
      )
      pairs = [p for e in events for p in e["pairs"].values()]
      demand(
        len(pairs) == metrics["pairs"] and Counter(p["event"] for p in pairs) == metrics["divergence"],
        "Changed pair outcome",
      )
      for field, label in [("reward", "passed"), ("at_bound", "optimal")]:
        values = [sum(h["record"]["rewards"][field] for h in e["history"].values()) for e in events]
        demand(
          metrics[label]
          == dict(
            any=sum(x > 0 for x in values),
            all=sum(x == len(expect) for x in values),
            changed=sum(0 < x < len(expect) for x in values),
            distribution=Counter(map(str, values)),
          ),
          "Unstable totals",
        )
      for k, v in metrics["rounds"].items():
        a = [e["history"][k]["record"]["rewards"] for e in events]
        demand(
          v["passed"] == sum(item["reward"] for item in a)
          and v["optimal"] == sum(item["at_bound"] for item in a)
          and v["efficiency"] == mean(item["efficiency"] for item in a),
          "Changed pass count",
        )

  for group, rows in doc["records"].items():
    summarize(list(rows.values()), doc["groups"][group])
  summarize([v for rows in doc["records"].values() for v in rows.values()], doc["summary"])
  return dict(summary=doc["summary"], groups=doc["groups"], unique=doc["distinct_scored_inputs"])


def report(index, artifacts=None, repeat="sha256:2fa38da9fd748adc36e887975e3d48c59cdb60c839aa77882dee102bddbd7e6d"):
  roster = index.read(PREFIX + "register.json", REGISTER)
  plan = index.read(PREFIX + "dispatch.json", STUDY)
  replay = index.read(PREFIX + "stability.json", DISPATCH)
  demand(
    roster["renames"] == 32 and plan["registration"] == REGISTER and replay["policy"] == STUDY,
    "Different membership plan",
  )
  for source in roster["batches"].values():
    if source["source"] in index.inputs:
      demand(index.inputs[source["source"]] == source["article"], "Source version drift")
    else:
      index.read(source["source"], identity(source["article"]))
  records, areas = old(index, plan, replay, roster)
  releases = {}
  panels = {}
  for name, exclude in [("initial", "repaired"), ("fixed", "native")]:
    active = {k: v for k, v in records.items() if not k.startswith(exclude + "/")}
    panels[name] = check_panel(active, replay[name])
    if name == "initial":
      releases = {axis: publication(index, axis, active, replay[name]["modes"][axis], artifacts) for axis in ARCHIVES}
  return dict(
    batches=len(roster["batches"]),
    panels=panels,
    negative_tests=replay["tests"],
    stages=replay["initial"]["stage"],
    areas=areas,
    archives=releases,
    relocation=relocation(index),
    repetitions=repeated(index, repeat) if repeat else None,
  )
