"""Check device family counts, two native reads, controller isolation, releases and paired observations."""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from statistics import median
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from trials import Evidence, identity, digest, canonical, demand  # noqa:E402
from populations import PHASES  # noqa:E402
import trial_sets  # noqa:E402

REGISTER = "sha256:c2a0dd419c4cf19685258f7a83f6704dda1ef47deed71d8a7125a57b5dba4c2f"
REPAIR = "sha256:45dcc9a398ed262baa6fb50ad8221a7478d233bb55f3bc83ec27a61e9eb347f8"
QUESTIONS = "sha256:af44d0c9e37cd70051f9d76bc3bff28fbac7f089c76129b56af4b780c0c3e878"
PREFIX = "transfer-29/"


def checked_sources(data, catalog):
  sources = data["projections"]["sources"]
  actual = {k: sources["P" + digest(canonical(k))[7:39]] for k in catalog}
  demand(len(actual) == len(sources) == len(catalog), "Unknown source")
  for k, row in actual.items():
    names = [o["member"] for o in row["objects"]]
    demand(
      len(names) == len(set(names)) and set(names) <= set(catalog[k]["labels"]) and not row["product_release"],
      "Unknown or released device",
    )
    demand((row["status"] == "pass") == any(o["task"] for o in row["objects"]), "Unjustified passage")
  return actual


def native(index, phase, policy, patch, catalog):
  receipts = []
  plan = index.read(PREFIX + phase + "-compiled/plan.json")
  demand(
    plan["phase"] == phase
    and plan["closure"] == policy["registry"]["native"]
    and plan["groups"].keys() == catalog.keys(),
    "Device topology drift",
  )
  for key, group in plan["groups"].items():
    demand(sorted(group) == sorted(catalog[key]["labels"]), "Different declaration set")
  counts = {}
  identifiers = None
  for field, folders in (
    ("frozen", [phase + "-compiled", phase + "-repeat"]),
    ("repaired", ["west/one/" + phase, "west/two/" + phase]),
  ):
    receipt = []
    for folder in folders:
      path = PREFIX + folder + "/receipt.json"
      v = index.read(path)
      demand(
        v["plan"] == index.inputs[PREFIX + phase + "-compiled/plan.json"]
        and v["phase"] == phase
        and v.get("policy", REPAIR) == REPAIR,
        "Native plan or selection changed",
      )
      by_key = v["entries"]
      targets = {k: (t["group"], t["file"], t["target"]) for k, t in by_key.items()}
      demand(identifiers is None or identifiers == targets, "Different targets")
      identifiers = targets
      for t in by_key.values():
        demand(t["file"] in catalog[t["group"]]["labels"] and t["ms"] > 0, "Incorrect target")
        identity(t["content"])
        identity(t["seal"])
      receipt.append(index.inputs[path])
      receipts.append(v)
    a, b = receipts[-2:]

    # The outer seal covers the measured duration, content covers the engineering result.
    def stable(m):
      field_name = "content" if field == "frozen" else "original"
      demand(
        digest(canonical({k: identity(v[field_name]) for k, v in m["entries"].items()})) == m["outputs"],
        "Invalid target output digest",
      )
      return {k: {f: c for f, c in e.items() if f not in {"ms", "seal"}} for k, e in m["entries"].items()}

    demand(stable(a) == stable(b) and identity(a["outputs"]) == b["outputs"], "Native repeat mismatch")
    counts[field] = dict(
      receipts=receipt, statuses=Counter(x["status"] for x in a["entries"].values()), outputs=a["outputs"]
    )
  demand(patch["prior"][phase]["assembly"] == counts["frozen"]["receipts"][0], "Wrong initial assembly")
  return counts


def red_team(report, old, source):
  missing = report["missing"]
  stopped = Counter()
  escapes = Counter()
  pairs = Counter()
  cross = Counter()
  demand(report["claims"].keys() == source.keys(), "Red-team family mismatch")
  assessed = 0
  for key, item in report["claims"].items():
    demand(item["legacy"] == old[key]["tasks"], "Wrong original task")
    for claim in item["claims"].values():
      assessed += 1
      stopped.update(claim["stopped"].values())
      escapes.update(claim["escaped"].keys())
      for match in claim.get("comparisons", {}).values():
        pairs[match["state"]] += 1
        if match["state"] == "aligned":
          cross[match["new_on_old"] + " / " + match["old_on_new"]] += 1
  demand(dict(pairs) == report["alignment"], "Bad interface counts")
  demand(
    missing["new"].keys() == missing["old"].keys() == missing["removed"].keys() <= source.keys()
    and missing["count"] == len(missing["removed"])
    and all(missing["removed"].values()),
    "Invalid removal test",
  )
  return dict(
    assessed=assessed,
    stopped=sum(stopped.values()),
    reasons=stopped,
    escaped=escapes,
    pairs=pairs,
    cross=cross,
    removed=missing["count"],
    old_still_active=sum(bool(x) for x in missing["old"].values()),
    current=Counter(missing["new"].values()),
  )


def outline(rows, roster, legacy):
  passed = {k for k, v in rows.items() if v["status"] == "pass"}
  assigned = [obj for v in rows.values() for obj in v["objects"] if obj["task"]]
  complete = {k for k in passed if {o["member"] for o in rows[k]["objects"] if o["task"]} == set(roster[k]["labels"])}
  labels = {o["member"] for o in assigned}
  forms = {identity(o["form"]) for o in assigned}
  demand(len(labels) == len(assigned), "Declaration duplication")
  return (
    dict(
      families=len(passed),
      complete=len(complete),
      status=Counter(v["status"] for v in rows.values()),
      by_type=Counter(roster[k]["kind"] for k in passed),
      multiple=sum(roster[k]["composite"] for k in passed),
      prior_material=sum(roster[k]["seen"] for k in passed),
      new=sorted(passed - legacy),
      lost=sorted(legacy - passed),
      tasks=len(labels),
      classes=len(forms),
      blocked=Counter(x["blocker"] for x in rows.values() if x["blocker"]),
      object_blocked=Counter(o["blocker"] for row in rows.values() for o in row["objects"] if o["blocker"]),
    ),
    passed,
    forms,
  )


def marginal(rows):
  demand(len({r["input"] for r in rows}) == len(rows), "Repeated insertion")
  for r in rows:
    demand(
      r["existing"]["receipt"] == r["revised"]["receipt"]
      and r["existing"]["counts"] == r["revised"]["counts"]
      and r["native_ms"] > 0,
      "Changed incremental outcome",
    )

  def costs(key):
    elapsed = [i["native_ms"] + i["copy_ms"] + i[key]["full_ms"] for i in rows]
    return dict(
      total_s=sum(elapsed) / 1e3, median_ms=median(elapsed), downstream_ms=median(i[key]["full_ms"] for i in rows)
    )

  return dict(
    n=len(rows),
    targets=sum(len(i["targets"]) for i in rows),
    outcomes=Counter(i["status"] for i in rows),
    faster=sum(i["revised"]["full_ms"] < i["existing"]["full_ms"] for i in rows),
    old=costs("existing"),
    revised=costs("revised"),
    native_median_ms=median(i["native_ms"] for i in rows),
    manual_seconds=None,
  )


def model_set(index, folder, phase, policy, signature, seen, expected):
  path = PREFIX + folder
  inputs = index.read(path + "/input.json")
  demand(
    inputs["method"] == policy and inputs["phase"] == phase and inputs["study"] == signature, "Detached device trial"
  )
  units = inputs["units"]
  fresh = {k for k, v in units.items() if v["representative"] == k and v["form"] not in seen}
  demand({u["form"] for u in units.values()} == expected, "Model population drift")
  performance = trial_sets.model(index, path, phase, units, policy, fresh)
  bindings = inputs["links"]["bindings"]
  demand(
    bindings.keys() == {k for k in units if units[k]["representative"] == k}
    and all(units[k]["contract"] == v["contract"] for k, v in bindings.items()),
    "Representative binding mismatch",
  )
  return units, performance, {k: identity(v["observation"]) for k, v in bindings.items()}


def study(index, phase, track, catalog, historical, assemblies, patch, question, seen, after_seen):
  name = phase + "-" + track
  orig_pin = patch["prior"][phase][track]
  amend_pin = question["sources"][phase][track]
  before = index.read(PREFIX + "study-" + name + ".json", orig_pin)
  after = index.read(PREFIX + "west/study-" + name + ".json", amend_pin)
  demand(
    before["policy"] == REGISTER
    and after["policy"] == REPAIR
    and after["before"] == orig_pin
    and before["part"] == after["part"] == phase
    and before["track"] == after["track"] == track,
    "Incorrect study binding",
  )
  for release, which in ((before, "frozen"), (after, "repaired")):
    demand(
      release["assembly"] == assemblies[which]["receipts"] and not release["summary"]["product_releases"],
      "Invalid native receipts",
    )
  demand(before["outputs"] == assemblies["frozen"]["outputs"], "Inputs changed")
  rows = checked_sources(before, catalog)
  repaired = {}
  for key, entry in after["rows"].items():
    demand(
      not entry["different"]
      and not entry["lost"]
      and entry["before"] == rows[key]["status"]
      and all(entry["current"][m] == v for m, v in entry["old"].items()),
      "Unjustified change",
    )
    old = {o["member"]: o for o in rows[key]["objects"]}
    demand(
      old.keys() == entry["old"].keys() and all(old[k]["form"] == v["form"] for k, v in entry["old"].items()),
      "Invalid prior member",
    )
    repaired[key] = dict(
      status=entry["after"],
      blocker=entry["cause"],
      objects=[
        dict(member=m, task=v["status"] == "pass", blocker=v["cause"], form=v["form"])
        for m, v in entry["current"].items()
      ],
    )
  demand(rows.keys() == repaired.keys(), "Different group list")
  frozen, passed, forms = outline(rows, catalog, historical)
  corrected, retained, now = outline(repaired, catalog, passed)
  for counts, review, summary in (
    (frozen, before["projections"], before["summary"]),
    (corrected, after["stats"], after["summary"]),
  ):
    demand(
      counts["tasks"] == review["tasks"] == summary["records"]
      and counts["classes"] == review["classes"] == summary["classes"]
      and counts["blocked"] == review["blocked"]
      and counts["status"] == review["decisions"],
      "Different projector totals",
    )
  identities, models, visible = model_set(index, "trial-" + name, phase, REGISTER, orig_pin, seen, forms)
  archive = question["studies"][name]
  picked = {i for i, j in identities.items() if i == j["representative"]}
  demand(identities.keys() == set(archive["prior"]) and len(picked) == len(forms), "Review roster mismatch")
  control = Counter()
  originals = {o["member"]: o["task"] for r in rows.values() for o in r["objects"] if o["task"]}
  demand(originals.keys() == archive["assessed"].keys(), "Missing control set")
  for label, x in archive["assessed"].items():
    task = originals[label]
    demand(
      x["old_task"] == task
      and identities[task]["contract"] == x["previous"]
      and x["counts"].keys() == {"pass", "fail", "error", "indeterminate"}
      and min(x["counts"].values()) > 0,
      "Control roster changed",
    )
    identity(x["current"])
    control.update(x["counts"])
  demand(len(archive["current"]) == len(now), "Unmatched questions")
  remap = archive["same"]
  demand(
    remap.keys() <= picked
    and len(set(remap.values())) == len(remap)
    and all(archive["current"][v] == visible[k] for k, v in remap.items()),
    "Different observations paired",
  )
  altered = archive["resubmit"]
  demand(altered == (len(remap) != len(forms) or len(remap) != len(now)), "Invalid rerun selection")
  updated = None
  if altered:
    current, updated, repeated = model_set(
      index, "trial-" + phase + "-revised-" + track, phase, QUESTIONS, amend_pin, after_seen, now
    )
    demand(
      repeated == archive["current"],
      "Different model questions",
    )
    for label, x in archive["assessed"].items():
      a = identities[originals[label]]
      b = current[x["new_task"]]
      demand(
        b["contract"] == x["current"] and a["observation"] == b["observation"] and a["form"] == b["form"],
        "Question drift",
      )
  frozen["novel"] = len(forms - seen)
  corrected["novel"] = len(now - after_seen)
  seen.update(forms)
  after_seen.update(now)
  revised_controls = archive["adversarial"].values()
  return (
    dict(
      frozen=frozen,
      repaired=corrected,
      controls=control,
      matched=len(remap),
      swapped=len(forms) - len(remap),
      replayed=altered,
      stopped=sum(len(v["stopped"]) for v in revised_controls),
      escaped=sum(len(v["escaped"]) for v in revised_controls),
      models=models,
      repaired_models=updated,
    ),
    rows,
    passed,
    retained,
  )


def report(index):
  policy = index.read(PREFIX + "method.json", REGISTER)
  roster = index.read(PREFIX + "roster.json", policy["registry"]["native"]["cohort"])
  patch = index.read(PREFIX + "west/policy.json", REPAIR)
  question = index.read(PREFIX + "west/questions.json", QUESTIONS)
  demand(question["plan"] == REPAIR and patch["registered"] == REGISTER, "Patch not pinned")
  index.read(PREFIX + "west/modules.json", patch["deps"])
  phases = {}
  used = set()
  tracks = ("wiring", "fixture")
  seen = {k: set() for k in tracks}
  later = {k: set() for k in tracks}
  inserts = []
  for phase in PHASES:
    catalog = {k: v for k, v in roster["records"].items() if v["phase"] == phase}
    clusters = {v["component"] for v in catalog.values()}
    count = roster["stats"][phase]
    demand(
      len(catalog) == count["families"]
      and len(clusters) == count["components"]
      and sum(len(v["labels"]) for v in catalog.values()) == count["catalogue"]
      and clusters.isdisjoint(used)
      and (phase == "dev" or not any(v["seen"] for v in catalog.values())),
      "Cohort overlap",
    )
    used.update(clusters)
    assemblies = native(index, phase, policy, patch, catalog)
    red = index.read(PREFIX + "red-" + phase + ".json")
    old = index.read(PREFIX + "old-" + phase + "/receipt.json", red["initial"])
    raw = index.read(PREFIX + "old-" + phase + "/run/report.json")
    demand(
      not raw["product_release"] and not old["product_release"] and red["study"] == patch["prior"][phase]["wiring"],
      "Old or new scope drift",
    )
    original = {item["source"]: item for item in raw["groups"].values()}
    historical = {k for k, r in original.items() if r["tasks"]}
    demand(
      original.keys() == catalog.keys() and len(historical) == raw["summary"]["with_tasks"], "Local baseline drift"
    )
    costs = index.read(PREFIX + "cost-" + phase + ".json")
    demand(
      costs["review"] == red["study"] and costs["policy"] == REGISTER and costs["manual_seconds"] is None,
      "Different cost baseline",
    )
    trials = costs["rows"][1:]
    inserts.extend(trials)
    group = phases[phase] = dict(catalog=count, targets=assemblies, legacy=len(historical), marginal=marginal(trials))
    for track in tracks:
      results, rows, one, two = study(
        index,
        phase,
        track,
        catalog,
        historical if track == "wiring" else set(),
        assemblies,
        patch,
        question,
        seen[track],
        later[track],
      )
      group[track] = results
      if track == "wiring":
        wiring = (one, two)
        group["faults"] = red_team(red, original, rows)
      else:
        group["both"] = [len(one & wiring[0]), len(two & wiring[1])]
  return dict(
    phases=phases,
    classes={k: len(v) for k, v in seen.items()},
    repaired_classes={k: len(v) for k, v in later.items()},
    marginal=marginal(inserts),
    heldout_cost=marginal([r for r in inserts if roster["records"][r["input"]]["phase"] != "dev"]),
  )


if __name__ == "__main__":
  evidence = Evidence()
  results = report(evidence)
  print(results["classes"], results["repaired_classes"], results["marginal"])
  print(len(evidence.inputs), len(evidence.missing))
