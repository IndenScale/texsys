"""Check group membership against actual issuance, model histories and Harbor replays."""

from __future__ import annotations

from collections import Counter
from trials import ROLES, demand, identity, bit

PHASES = ("dev", "first", "second")
TITLES = {"dev": "开发", "first": "首次", "second": "复验"}
# These describe sources of receipts only. They neither select nor assess an engineering solution.
EXPERIMENTS = (
  (32, "sheets", "", PHASES, "三视图排料", "仓库"),
  (33, "resilient", "", PHASES, "冗余冷源", "入口"),
  (34, "release/dualfeed", "release/dualfeed/", PHASES, "表格供电", "入口"),
  (34, "release/central", "release/central/", PHASES, "表格换热", "入口"),
  (34, "supplement/release/dualfeed", "supplement/release/dualfeed/", ("dev", "second"), "语句供电增量", "入口"),
  (34, "supplement/release/central", "supplement/release/central/", ("dev", "second"), "语句换热增量", "入口"),
  (35, "cuts/release", "cuts/", PHASES, "轮廓精排", "仓库"),
  (37, "release", "release/", PHASES, "位置与矩阵", "厂商和名称"),
  (37, "tiers", "tiers/declared/", PHASES, "声明工装", "厂商和名称"),
  (37, "tiers", "tiers/paired/", PHASES, "关联工装", "厂商和名称"),
  (39, "release", "release/", ("dev",), "泵负荷与供电区联动", "入口"),
)


def registration(v, part, phase, ns):
  # Empty cohorts are recorded as populations but never run a fake empty trial.
  if v == 33 or (v == 34 and "supplement/" not in part):
    return phase == "dev"
  if v == 37 and part != "tiers/declared/":
    return phase != "first"
  return phase in ns


RUNS = tuple(
  (v, f"{folder}trial-{phase}/audit/harbor")
  for v, _, folder, phases, _, _ in EXPERIMENTS
  for phase in phases
  if registration(v, folder, phase, phases)
)


def validate(stamp):
  entries = stamp["entries"]
  summary = stamp["summary"]
  tasks = {r["task"]: r for r in entries.values() if "task" in r}
  forms = {identity(r["form"]) for r in tasks.values()}
  demand(all((r["admission"] == "pass") == ("task" in r) for r in entries.values()), "Admission drift")
  demand(Counter(r["admission"] for r in entries.values()) == summary.get("admission", {}), "Lost material")
  demand(
    len(entries) == summary["materials"]
    and summary["records"] == len(tasks) == sum("task" in r for r in entries.values())
    and summary["classes"] == len(forms),
    "Unreconciled tasks",
  )
  demand(not summary.get("product_releases") and bool(entries) == bool(stamp["release"]), "Unexpected release status")
  identity(stamp["engine"])
  if entries:
    identity(stamp["release"])
    demand(
      summary["engine"] == stamp["engine"]
      and (summary["delivery"]["classes"] == len(forms) if forms else summary["delivery"] is None),
      "Wrong publisher",
    )
  for r in tasks.values():
    identity(r["observation"])
    identity(r["contract"])
  return tasks


def attribution(v, d, folder, index, phase, stamp):
  issued = {k for k, r in stamp["entries"].items() if r.get("task")}
  allowed = stamp["entries"].keys()
  if v == 39:
    mapped = {k: row["scopes"] for k, row in d["sources"].items()}
    details = d["checks"]
    summary = d["summary"]
    demand(Counter(i for names in mapped.values() for i in names) == Counter(details.keys()), "Duplicate or lost load")
    demand(
      {k for k, r in details.items() if r["status"] == "pass"} == issued
      and {k for k, r in details.items() if r.get("reason") != "incomplete_parent"} == allowed,
      "Missing joint obligation",
    )
    for k in issued:
      r = details[k]
      entry = stamp["entries"][k]
      a, b = r["baseline"]
      c, e = r["components"]
      cost = entry["metrics"]["value"]
      demand(
        r["flow"]["pass_all"]
        and set(r["flow"]["deficits_w30"]) == {"normal", "A", "B", "C"}
        and all(min(choices.values()) == 0 for choices in r["flow"]["deficits_w30"].values())
        and r["form"] == entry["form"]
        and r["best"] == entry["metrics"]["plan"]
        and 0 < a <= c
        and 0 < b <= e
        and c * b + a * e == cost
        and r["difference"] == cost - 2 * a * b
        and (r["classification"] == "extra") == bool(r["difference"]),
        "Changed capacity or objective",
      )
    reached = sum(bool(set(names) & issued) for names in mapped.values())
    demand(
      summary["addresses"] == len(mapped)
      and summary["available"] == sum(r["origin"]["source"] is not None for r in d["sources"].values())
      and summary["issued"] == reached
      and summary["tasks"] == len(issued)
      and summary["distinct"] == stamp["summary"]["classes"]
      and summary["claims"] == len(details)
      and summary["old_failures"] == sum(r.get("prior") == "fail" for r in details.values()),
      "Changed joint denominator",
    )
    proof = index.read("transfer-39/release/perturbations.json")
    demand(
      proof["release"] == index.inputs["transfer-39/release/dev.json"]
      and not proof["disagreements"]
      and len(proof["records"]) == summary["distinct"]
      and {r["form"] for r in stamp["entries"].values() if r.get("task") in proof["records"]}
      == {r["form"] for r in stamp["entries"].values() if r.get("task")}
      and Counter(proof["totals"])
      == sum((Counter(row) for unit in proof["records"].values() for row in unit["totals"].values()), Counter())
      and all(not x["disagreements"] for x in proof["records"].values()),
      "Missing flow replay",
    )
    return len(mapped), reached, 0
  if v == 37:
    cohorts = index.read("transfer-37/firmware.json")["configurations"]
    strict = folder == "release/"
    tagged = d["joins"] if strict else d["records"]
    demand(tagged.keys() == {k for k, x in cohorts.items() if x["phase"] == phase}, "Missing firmware cases")
    mapping = {}
    names = set()
    credited = set()
    single = set()
    for k, r in tagged.items():
      name = cohorts[k]["name"]
      if name:
        names.add(tuple(name))
      if strict:
        slots = {"full": r["key"]} if "key" in r else {}
      else:
        slots = {side: a for side, a in r["slots"].items() if (side == "all") == ("declared" in folder)}
      for side, a in slots.items():
        demand(a not in mapping, "Repeated subject")
        mapping[a] = k
      success = {side for side, a in slots.items() if a in issued}
      whole = bool(success & {"full", "all"}) or {"left", "right"} <= success
      if not strict:
        tag = "nominal" if "declared" in folder else "registered"
        demand(d["coverage"]["cases"][k][tag] == whole, "Incomplete hand counted")
      if name and success:
        (credited if whole else single).add(tuple(name))
    demand(mapping.keys() == allowed, "Mismatched slots")
    return len(names), len(credited), len(single - credited)
  if v in {32, 35}:
    members = d["coverage"]["members"] if v == 32 else d["projects"]
    mapped = {k: row["issued"] for k, row in members.items()}
    demand({name for names in mapped.values() for name in names} == issued, "Unassigned board")
    summary = d["coverage"]["all"] if v == 32 else d["coverage"]
    demand(
      len(members) == summary["projects" if v == 32 else "total"]
      and sum(bool(t) for t in mapped.values()) == summary["with_task" if v == 32 else "issued"],
      "Repository tally drift",
    )
  else:
    if v == 33:
      mapped = {k: v["scopes"] for k, v in d["coverage"]["sources"].items()}
    else:
      mapped = {k: [a for a, b in r["claims"].items() if d["name"] in b["routes"]] for k, r in d["inputs"].items()}
    demand({a for names in mapped.values() for a in names} == allowed, "Unassigned scope")
  return len(mapped), sum(bool(set(names) & issued) for names in mapped.values()), 0


def verify_trial(i, actions, tasks, phase):
  units = i["units"]
  demand(i["phase"] == phase and units.keys() <= tasks.keys(), "Unknown trial source")
  reps = {k for k, u in units.items() if u["representative"] == k}
  demand(
    reps == actions.keys() == i["links"]["bindings"].keys() and len(reps) == len({r["form"] for r in units.values()}),
    "Representative coverage",
  )
  for k, u in units.items():
    rep = u["representative"]
    demand(rep in reps and u["form"] == units[rep]["form"], "Wrong equivalent")
    demand(all(u[j] == tasks[k][j] for j in ("form", "observation", "contract")), "Wrong release binding")
    if k in reps:
      demand(i["links"]["bindings"][k]["contract"] == u["contract"], "Wrong public contract")
  return reps


def histories(actions, summaries, transcripts):
  expected = {}
  result = {}
  demand(
    ROLES <= summaries.keys() and all(row.keys() == summaries.keys() for row in actions.values()), "Missing strategy"
  )
  for role, s in summaries.items():
    counts = Counter()
    states = Counter()
    for k, row in actions.items():
      r = row[role]
      states[r["status"]] += 1
      reward = bit(r["rewards"]["reward"])
      optimum = bit(r["rewards"]["at_bound"])
      identity(r["decision"])
      demand(optimum <= reward and bool(reward) == (r["status"] == "pass"), "Awarded invalid solution")
      if reward:
        x = r["value"]
        bound = row["oracle"]["value"]
        demand(
          0 < bound <= x and optimum == int(bound == x) and abs(r["rewards"]["efficiency"] - bound / x) < 1e-12,
          "Unbound quality",
        )
      else:
        demand(r["value"] is None and r["rewards"]["efficiency"] == 0, "Ineligible value")
      counts["passed"] += reward
      counts["optimal"] += optimum
      if role not in ("direct", "program"):
        continue
      h = r["history"]
      demand(
        1 <= len(h) <= 3 and all(t["status"] != "pass" for t in h[:-1]) and bool(reward) == (h[-1]["status"] == "pass"),
        "Bad attempt budget",
      )
      for ordinal, step in enumerate(h, 1):
        expected[k, role, ordinal] = step["status"]
        counts["calls"] += 1
        counts["truncated"] += step["finish"] == "length"
        counts["protocol"] += step["status"] == "protocol"
        if step["status"] != "protocol":
          identity(step["decision"])
    demand(
      (s["n"], s["optimal"], s["passed"], s["decisions"])
      == (len(actions), counts["optimal"], counts["passed"], dict(states)),
      "Inconsistent summary",
    )
    result[role] = dict(counts)
  demand(result["oracle"]["optimal"] == len(actions) and not result["nop"]["passed"], "Lost controls")
  if transcripts is not None:
    seen = {}
    for t in transcripts["requests"]:
      key = (t["task"], t["role"], t["index"])
      demand(key not in seen and t["bytes"] >= 0, "Repeated response")
      identity(t["request"])
      identity(t["response"])
      seen[key] = t["status"]
    demand(seen == expected and Counter(seen.values()) == transcripts["counts"], "Lost or reassigned response")
  return result


def trial(index, v, folder, phase, stamp, tasks):
  root = f"transfer-{v}/{folder}trial-{phase}/"
  paths = [root + "input.json", root + "audit/review.json"]
  if v >= 34:
    paths.append(root + "responses.json")
  if any(not (index.root / name).is_file() for name in paths):
    index.missing.extend(name for name in paths if not (index.root / name).is_file())
    return None
  i, r, *more = (index.read(name) for name in paths)
  demand(
    i["study"] == stamp["release"] and index.inputs[paths[0]] == r["inputs"] and r["protocol"] == i["method"],
    "Changed round or protocol",
  )
  demand(r["groups"].keys() == r["results"].keys() == {phase}, "Mixed trial")
  actions = r["groups"][phase]["actions"]
  reps = verify_trial(i, actions, tasks, phase)
  if more:
    demand(more[0]["controls"] == r["inputs"], "Different model prompts")
  scores = histories(actions, r["results"][phase]["summary"], more[0] if more else None)
  return dict(source=paths[1], sample=len(reps), roles=scores)


def report(index):
  out = []
  for v, prefix, folder, phases, title, unit in EXPERIMENTS:
    for phase in phases:
      source = f"transfer-{v}/{prefix}/{phase}.json"
      d = index.read(source)
      demand(d["phase"] == phase, "Mixed phases")
      stamp = d["group"] if "group" in d else d["releases"][folder.split("/")[1]]
      tasks = validate(stamp)
      n, issued, partial = attribution(v, d, folder, index, phase, stamp)
      demand(bool(tasks) == registration(v, folder, phase, phases), "Trial registry must follow release")
      evaluation = trial(index, v, folder, phase, stamp, tasks) if tasks else None
      out.append(
        dict(
          version=v,
          label=title,
          phase=TITLES[phase],
          unit=unit,
          n=n,
          issued=issued,
          partial=partial,
          tasks=len(tasks),
          forms=stamp["summary"]["classes"],
          link=source,
          trial=evaluation,
        )
      )
  return out
