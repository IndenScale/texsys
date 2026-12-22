"""Reconcile engineering coverage separately from the chance of solving an exercise without reading it."""

from collections import Counter
from pathlib import Path
from statistics import median
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from trials import demand, identity, canonical, digest, Evidence  # noqa:E402
from populations import PHASES, outcome  # noqa:E402
import trial_sets  # noqa:E402

REVISION = "sha256:716571352742a96776bd0c24578190f4e029808cfd89b257dc0b06bed80746c8"
BOUND = "sha256:271974fa50d6a35b3124f2db7fb957c536219d4bddb21742613859df4cf5960d"
ENUMERATION = "sha256:f732d6c09625ea7f30c9da22448a4519c0bb98d5f2a31445f690b518fa3b1779"


def histogram(info, n):
  for level, table in info["full"].items():
    counts = table["histogram"]
    upper = info["posthoc"][level]
    demand(
      all(type(q) is int and q >= 0 for q in counts)
      and counts[-1] > 0
      and sum(counts) == table["assignments"] == 65**4
      and table["count"] == len(counts) - 1 == upper["value"] == len(set(upper["covered"])) <= n
      and set(upper["covered"]) <= info["forms"].keys()
      and upper["bound"] == sum(upper["choice"]) - upper["scale"] * upper["value"],
      "Incorrect input-independent bound",
    )
    identity(table["digest"])


def blind(info, policy, new):
  n = len(info["forms"])
  demand(n == info["n"] and sorted(new) == info["unseen"], "Wrong fresh task selection")
  histogram(info, n)
  scores = {}
  for method, entry in info["transferred"].items():
    results = entry["decisions"]
    demand(
      results.keys() == info["forms"].keys() and entry["constant"] == policy["strategies"][method]["choice"],
      "Fixed policy changed",
    )
    for decision in results.values():
      demand(
        decision["hard"] == (decision["status"] == "pass") == bool(decision["value"])
        and int(decision["optimal"]) <= int(decision["five"]) <= int(decision["hard"]),
        "Fixed policy quality granted without validity",
      )
    scores[method] = {}
    for pane, keys in [("totals", list(results)), ("fresh", new)]:
      totals = {key: sum(results[k][key] for k in keys) for key in policy["thresholds"]}
      demand(totals == entry[pane], "Different fixed action result")
      scores[method][pane] = totals
    scores[method]["maximum"] = info["posthoc"][method]["value"]
  return scores


def report(index):
  prefix = "transfer-28/"
  policy = index.read(prefix + "method.json", REVISION)
  roster = index.read(prefix + "cohort.json", policy["inputs"]["enrollment"])["members"]
  recipe = index.read(prefix + "water.json", policy["inputs"]["device"])
  properties = index.read(prefix + "properties.json", policy["inputs"]["properties"])
  index.read(prefix + "v18-first/receipt.json", policy["prior"])
  prior = index.read(prefix + "v18-first/run/report.json")
  demand(
    recipe["raw"] == policy["inputs"]["source"]
    and properties["source"] == policy["inputs"]["device"]
    and not prior["tasks"]
    and len(prior["groups"]) == 1,
    "Detached annual baseline",
  )
  demand(
    roster["info"]["cells"] == (len(roster["roster"]) + 1) * len(roster["layout"])
    and not roster["info"]["numeric_variations"],
    "Input readers disagree",
  )
  temperatures = properties["temperatures"]
  valid = [
    r for r in recipe["data"]["rows"] if temperatures[0] <= r[0] <= temperatures[1] and r[1] in properties["delivery_c"]
  ]
  balance = properties["points"]
  demand(
    len(valid) == len(balance) > 0
    and {(r[0], r[1], r[2], r[3]) for r in valid}
    == {
      (a["evaporator"]["upper_c"], a["condenser"]["upper_c"], a["electric_w"], a["condenser"]["watts"]) for a in balance
    },
    "Missing water verification",
  )
  sides = [a[s] for a in balance for s in ("condenser", "evaporator")]
  demand(
    all(a["condenser"]["watts"] == a["evaporator"]["watts"] + a["electric_w"] for a in balance)
    and properties["maximum_residual_w"] == max(s["energy_residual_w"] for s in sides)
    and properties["maximum_delta_error_k"] == max(s["constant_cp_error_k"] for s in sides),
    "Energy balance drift",
  )
  sealed = index.read(prefix + "blind-policy.json", BOUND)
  bounds = index.read(prefix + "blind.json", ENUMERATION)
  demand(sealed["method"] == REVISION and bounds["policy"] == BOUND, "Detached study")
  blocks = set()
  seen = set()
  source = set()
  actors = set()
  plans = set()
  groups = {}
  inserts = []
  for phase in PHASES:
    meta = sealed["cohort"][phase]
    controls = index.read(prefix + "controls-" + phase + ".json", meta["controls"])
    inputs = index.read(prefix + "trial-" + phase + "/input.json", meta["trial"])
    linked = index.read(prefix + "run-" + phase + ".json")
    status = controls["statistics"]
    book = controls["records"]
    rows = list(book.values())
    demand(
      controls["phase"] == linked["phase"] == phase == inputs["phase"]
      and controls["method"] == inputs["method"] == REVISION
      and meta["run"] == linked["content"] == inputs["study"] == controls["content"]
      and linked["engine"] == policy["engines"][phase]
      and linked["stats"]["product_releases"] == 0,
      "Study drift",
    )
    a = {k: r for k, r in roster["roster"].items() if r["part"] == phase}
    demand(
      book.keys() == a.keys() and len(a) == roster["counts"][phase]["records"] and not source.intersection(a),
      "Wrong operating records",
    )
    source.update(a)
    group = {r["component"] for r in a.values()}
    names = {name for r in a.values() for name in r["actors"]}
    demand(group.isdisjoint(blocks) and names.isdisjoint(actors), "Owner leakage")
    blocks.update(group)
    actors.update(names)
    for key, row in book.items():
      demand(row["member"] == a[key]["member"] and row["group"] == a[key]["component"], "Row assignment changed")
    modelled = [r for r in rows if "census" in r]
    passed = [r for r in rows if r["status"] == "pass"]
    profile = outcome(rows, "status", "blocker")
    materials = inputs["units"]
    labels = {r["task"]: r for r in passed}
    demand(materials.keys() == labels.keys() and len(materials) == len(passed), "Duplicate issued task")
    for task, ref in materials.items():
      demand(
        identity(ref["form"]) == labels[task]["signature"] and ref["observation"] == labels[task]["observation"],
        "Different intake facts",
      )
    classes = {c["form"] for c in materials.values()}
    analysis = bounds["results"][phase]
    representatives = {k: v["form"] for k, v in materials.items() if v["representative"] == k}
    demand(
      representatives == analysis["forms"] and len(representatives) == len(classes), "Wrong calibration representatives"
    )
    fresh = {k for k, v in representatives.items() if v not in seen}
    seen.update(classes)
    decisions = {digest(canonical(r["reference"])) for r in passed}
    plans.update(decisions)
    neighbors = Counter(v for r in passed for v in r["adjacent"].values())
    counter = Counter()
    for r in passed:
      demand(r["bound"] == r["census"]["value"] and r["bound"] > 0, "Bad optimum")
      for name, trial in r["counterexamples"].items():
        if trial is not None:
          demand(trial["status"] == "fail" and trial["limits"], "A targeted control escaped")
          identity(trial["verdict"])
          counter[name] += 1
    schedule = {
      k: sum(r["census"][k] for r in modelled) for k in ("dispatch_domain", "dispatches", "schemes", "actions")
    }
    demand(
      profile["issued"] == status["valid"] == len(passed) == linked["stats"]["records"]
      and len(rows) == status["rows"] == linked["stats"]["materials"]
      and len(classes) == status["classes"] == linked["stats"]["classes"]
      and len(modelled) == status["compiled"]
      and schedule == status["schedule"]
      and neighbors == status["neighbors"]
      and len(decisions) == status["shared_answers"]
      and dict(counter) == status["isolated"]
      and status["violations"] == {"fail": counter.total()}
      and status["qa"] == sum(t["controls"] for t in passed)
      and profile["failures"] == status["rejected"],
      "Annual counts disagree",
    )
    amounts = index.read(prefix + "cost-" + phase + ".json")
    measurements = amounts["measurements"]
    demand(
      amounts["phase"] == phase
      and amounts["content"] == meta["run"]
      and not measurements[0]["source"]
      and measurements[-1]["stock"]["content"] == amounts["reference"],
      "Invalid insertion chain",
    )
    for item in measurements[1:]:
      demand(
        item["source"]
        and all(item["stock"][k] == item["incremental"][k] for k in ("records", "content", "groups", "retained")),
        "Insertion changed eligibility",
      )
    inserts.extend(measurements[1:])
    groups[phase] = dict(
      **profile,
      actors=len(names),
      components=len(group),
      compiled=len(modelled),
      classes=len(classes),
      fresh=len(fresh),
      answers=len(decisions),
      schedule=schedule,
      single_edits=neighbors,
      controls=counter,
      qa=status["qa"],
      ms=controls["work"]["total_ms"],
      blind=blind(analysis, sealed, fresh),
      models=trial_sets.model(index, prefix + "trial-" + phase, phase, materials, REVISION, fresh),
    )
  demand(roster["roster"].keys() == source, "Unaccounted records")
  times = {}
  for mode in ("stock", "incremental"):
    v = [m["copy_ms"] + m[mode]["elapsed"] for m in inserts]
    times[mode] = dict(median_ms=median(v), total_ms=sum(v))
  return dict(
    raw=dict(
      readers=roster["info"]["readers"],
      cells=roster["info"]["cells"],
      water_rows=len(recipe["data"]["rows"]),
      excluded=len(recipe["data"]["excluded"]),
      checked=len(balance),
      residual_w=properties["maximum_residual_w"],
      cp_k=properties["maximum_delta_error_k"],
    ),
    records=len(source),
    actors=len(actors),
    components=len(blocks),
    classes=len(seen),
    answers=len(plans),
    groups=groups,
    insertions=dict(
      runs=len(inserts),
      new=sum(m["admission"] == "pass" for m in inserts),
      faster=sum(m["stock"]["elapsed"] > m["incremental"]["elapsed"] for m in inserts),
      reused=sum(m["incremental"]["packages"] for m in inserts),
      packages=sum(m["stock"]["groups"] for m in inserts),
      **times,
    ),
  )


if __name__ == "__main__":
  d = report(Evidence())
  print(d["records"], d["classes"], d["answers"], d["insertions"])
