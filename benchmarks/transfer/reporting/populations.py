"""Cross-check raw denominators, engineering exclusions, tasks, exact input seals and incremental costs."""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from statistics import median
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from trials import demand, identity, Evidence  # noqa:E402

PHASES = ("dev", "first", "second")


def outcome(entries, field, reason):
  states = Counter(r[field] for r in entries)
  demand(states.keys() <= {"pass", "fail", "indeterminate", "error"}, "Unsupported admission")
  failures = Counter(r[reason] for r in entries if r[field] != "pass")
  demand(all(failures) and sum(failures.values()) + states["pass"] == len(entries), "Unaccounted exclusions")
  return dict(states=states, issued=states["pass"], groups=len(entries), failures=failures)


def forms(entries):
  entries = list(entries)
  for r in entries:
    demand(r["stage"] == "verified" and r["task"] and r["representative"], "Missing contract")
  return {identity(r["form"]) for r in entries}


def distinct(rows):
  all_ids = set()
  for group in rows:
    demand(not all_ids.intersection(group), "Repeated source identifier")
    all_ids.update(group)


def origin(index):
  old = index.read("baseline.json")
  data = index.read("transfer-5/all.json")
  pool = index.read("measure-v5.json")["runs"]["v5"]
  subjects = data["subjects"]
  demand(
    subjects.keys() == old["subjects"].keys()
    and not old["source_bound"]
    and all(not r["bound_tasks"] for r in old["subjects"].values()),
    "Changed baseline",
  )
  demand(
    sum(bool(r["tasks"]) for r in subjects.values()) == data["products"]
    and sum(len(r["tasks"]) for r in subjects.values()) == data["tasks"]
    and data["product_releases"] == 0,
    "Task count drift",
  )
  demand(
    sum(g["subjects"] for g in pool["groups"].values()) == pool["total"]
    and sum(g["verified"] for g in pool["groups"].values()) == pool["verified"]
    and sum(g["tasks"] for g in pool["groups"].values()) == pool["tasks"],
    "Expanded pool drift",
  )
  result = {}
  for group in "KAR":
    complete = pool["groups"][group]
    panels = {}
    for split in ("dev", "reserve", "all"):
      items = {i: r for i, r in subjects.items() if i.startswith(group) and (split == "all" or r["split"] == split)}
      rows = list(items.values())
      demand(rows and all(bool(r["tasks"]) == (r["stage"] == "verified") for r in rows), "Unverified task")
      for r in rows:
        demand(set(r["tasks"]) == set(r["qa"]) and all(not v["conflicts"] for v in r["qa"].values()), "QA disagrees")
        for pin in r["tasks"].values():
          identity(pin)
      panels[split] = dict(
        n=len(rows),
        verified=sum(r["stage"] == "verified" for r in rows),
        source_types=dict(Counter(r["format"] for r in rows)),
        tasks=sum(len(r["tasks"]) for r in rows),
        measured=round(median(r["wall_ms"] for r in rows), 3),
        excluded={i: s["blockers"] for i, s in items.items() if not s["tasks"]},
      )
    demand(
      all(
        panels["all"][k] == complete[key]
        for k, key in [("n", "subjects"), ("verified", "verified"), ("tasks", "tasks")]
      ),
      "Group denominator drift",
    )
    result[group] = dict(
      by_split=panels, classes=complete["distinct"], median_ms=complete["costs"]["wall_ms"]["median"]
    )
  return dict(
    initial=result,
    expanded={k: pool[k] for k in ("total", "verified", "tasks", "distinct")},
    original={
      key: dict(
        label=r["label"],
        split=r["split"],
        format=r["format"],
        state=r["stage"],
        issues=r["blockers"],
        tasks=r["tasks"],
        ms=r["wall_ms"],
      )
      for key, r in subjects.items()
    },
  )


def boards(index):
  release = "transfer-21/"
  summary = index.read(release + "reach.json")
  index.read(release + "pool.json", summary["pool"])
  panels = {}
  rosters = []
  prior = set()
  for step in PHASES:
    data = index.read(release + "indexed-" + step + "/study.json", summary["studies"][step])
    rigid = index.read(release + "rigid-" + step + "/study.json")
    demand(
      data["pool"] == summary["pool"] == rigid["pool"]
      and summary["engine"] == data["engine"]
      and data["groups"].keys() == rigid["groups"].keys(),
      "Different keyboard material",
    )
    rosters.append(data["groups"].keys())
    rows = list(data["groups"].values())
    previous = {k for k, v in rigid["groups"].items() if v["status"] == "pass"}
    eligible = {k: r for k, r in data["groups"].items() if r["status"] == "pass"}
    stats = outcome(rows, "status", "reason")
    classes = forms(eligible.values())
    stated = summary["panels"][step]
    report = stated["summary"]
    demand(previous <= eligible.keys() and len(previous) == rigid["summary"]["verified"], "Lost capability")
    demand(
      stats["groups"] == report["groups"]
      and stats["issued"] == report["verified"] == report["reuse"]
      and stats["failures"] == report["failed"]
      and len(classes) == report["classes"]
      and not report["specific"]
      and len({r["usb"] for r in eligible.values()}) == report["admitted_usb"],
      "Incorrect keyboard coverage",
    )
    ms = None
    if step != "dev":
      record = index.read(release + step + "-insertions.json")
      demand(record["engine"] == summary["engine"], "Cost for another tool")
      ms = record["median_ms"]
    panels[step] = dict(
      statistics=stated,
      rigid=len(previous),
      gain=len(eligible.keys() - previous),
      added_forms=len(classes - prior),
      median_ms=ms,
    )
    prior.update(classes)
  distinct(rosters)
  all_stats = summary["all_groups"]
  total = all_stats["summary"]
  demand(
    len(prior) == total["classes"]
    and sum(map(len, rosters)) == total["groups"]
    and sum(v["statistics"]["summary"]["verified"] for v in panels.values()) == total["verified"],
    "Coverage union",
  )
  return dict(all=all_stats, panels=panels)


def meters(index):
  prefix = "transfer-22/"
  union = []
  panels = {}
  prior = set()
  by_stage = Counter()
  for part in (*PHASES, "archived"):
    raw = index.read("transfer-20/" + part + "-a/study.json" if part != "archived" else prefix + "initial/study.json")
    checked = index.read(prefix + part + "-observed/checked.json")
    trial = index.read(prefix + part + "-observed/compiled/study.json", checked["publication"])
    demand(
      raw["raw_declarations"] == trial["raw_declarations"] and raw["releases"].keys() == trial["releases"].keys(),
      "Different releases",
    )
    items = []
    for name, group in trial["releases"].items():
      earlier = raw["releases"][name]
      demand(earlier["groups"].keys() == group["groups"].keys(), "Different measurement cohort")
      for code, row in group["groups"].items():
        if earlier["groups"][code].get("current") == "pass":
          demand(row["current"] == "pass" and row["form"] == earlier["groups"][code]["form"], "Regressed system")
        items.append(row)
    union += items
    out = outcome(items, "current", "reason")
    passed = [r for r in items if r["current"] == "pass"]
    keys = forms(passed)
    by_stage.update(out["failures"])
    s = trial["summary"]
    demand(
      out["issued"] == s["observed"] == s["compiled"] == s["solved"] == s["verified"] == s["reuse"]
      and out["failures"] == s["blockers"]
      and out["groups"] == s["groups"]
      and all(r["product_release"] is False for r in items)
      and len(keys) == s["published"]
      and sum(
        len(forms(r for r in group["groups"].values() if r["current"] == "pass"))
        for group in trial["releases"].values()
      )
      == s["bundles"]
      and not s["special_cases"],
      "Incorrect power coverage",
    )
    demand(
      checked["summary"]["increment_ms"]["n"] == len(items)
      and checked["comparisons"].get("prior_peak_disagreements", 0) == len(checked["differences"])
      and not checked["changed_verdicts"],
      "Diagnostic changed hard qualification",
    )
    panels[part] = dict(
      summary=s,
      old=raw["summary"],
      declared=trial["raw_declarations"],
      versions=len(trial["releases"]),
      added_forms=len(keys - prior),
      cost=checked["summary"]["increment_ms"],
      checks=checked["comparisons"],
    )
    prior.update(keys)
  ok = [r for r in union if r["current"] == "pass"]

  def counts(rows):
    return dict(
      n=len(rows),
      **{
        k: len({r["identity"][k] for r in rows if r["identity"].get(k)})
        for k in ("identity", "composition", "profile", "producer")
      },
      nodes=dict(Counter(str(r["identity"].get("number_of_nodes")) for r in rows)),
      use=dict(Counter(str(r["identity"].get("system_type") or "unknown") for r in rows)),
    )

  return dict(panels=panels, total=counts(union), verified=counts(ok), classes=len(prior), exclusions=by_stage)


def references(index):
  sections = {}
  rosters = []
  all_forms = set()
  for part in PHASES:
    prefix = "transfer-23/"
    prev = index.read(prefix + part + "-result.json")
    d = index.read(prefix + "joint-" + part + ".json")
    time = index.read(prefix + "joint-cost-" + part + ".json")
    rosters.append(d["groups"].keys())
    demand(
      prev["groups"].keys() == rosters[-1] and time["parent"] == index.inputs[prefix + "joint-" + part + ".json"],
      "Reference book mismatch",
    )
    s = d["summary"]
    obs = list(d["groups"].values())
    stats = outcome(obs, "status", "reason")
    cases = [r for group in obs for r in group["claims"].values() if r["status"] == "pass"]
    k = forms(cases)
    demand(
      stats["groups"] == s["registered"]
      and stats["issued"] == s["issued"] == s["facts"]
      and stats["failures"] == s["failures"]
      and len(cases) == s["tasks"] == s["reuse"]
      and len(k) == s["classes"]
      and all(not r["lost"] for r in obs)
      and not s["product_release"],
      "Incorrect book coverage",
    )
    sections[part] = dict(
      summary=s, original=prev["summary"]["issued"], added_forms=len(k - all_forms), ms=time["median_ms"]
    )
    all_forms.update(k)
  distinct(rosters)
  return dict(panels=sections, classes=len(all_forms))


if __name__ == "__main__":
  ledger = Evidence()
  for make in (origin, boards, meters, references):
    info = make(ledger)
    print(make.__name__, list(info), len(ledger.inputs))
