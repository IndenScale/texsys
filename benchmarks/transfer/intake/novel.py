"""Count only previously unseen optimization or diagnosis problems. Never feed the panel to the generator."""

from __future__ import annotations
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import sys
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "tools/environment_factory/inbox"))
from pipeline import read_receipt, freeze, fingerprint, file_sha, write, ProblemClasses  # noqa: E402
from measure import timing  # noqa: E402


def load(p):
  return json.loads(p.read_bytes())


def check(yes, why):
  if not yes:
    raise ValueError(why)


def prior(packets):
  basis = load(HERE.parent / "evidence/delivery/products.json")
  src = packets / "catalog.json"
  check(file_sha(src) == basis["summary"], "Unpinned task history")
  store = ProblemClasses()
  index = load(src)["tasks"]
  for key, row in sorted(index.items()):
    f = packets / "tasks" / (key + ".zip")
    check(f.resolve().is_relative_to(packets.resolve()) and file_sha(f) == row["archive"], "Detached packet")
    with zipfile.ZipFile(f) as archive:
      profile = json.loads(archive.read("contract.json"))
    check(profile["digest"] == row["contract"], "Detached recipe")
    store.add("old/" + key, profile["recipe"])
  check(len(index) == basis["counts"]["packets"] and len(store.problems) == basis["classes"], "Equivalence drift")
  return store


def seal():
  fixed = [
    HERE / k
    for k in [
      "panel.py",
      "protocol.md",
      "panel.json",
      "regression.py",
      "novel.py",
      "framework.py",
      "independent.mjs",
      "cost.py",
    ]
  ]
  fixed.extend([ROOT / "tools/environment_factory" / p for p in ["inbox/test_intake.py", "uv.lock", "pyproject.toml"]])
  fixed.extend([HERE.parent / "evidence/delivery/products.json", HERE.parent / "structured/collect.py"])
  runtime = freeze()
  return dict(
    format="texsys.intake.precommit/1",
    version=runtime,
    engine=fingerprint(runtime),
    audit={str(p.relative_to(ROOT)): file_sha(p) for p in fixed},
  )


def totals(entries, costs):
  def per(field):
    return dict(Counter(item[field] for item in entries))

  once = {v["unit"] for v in entries}
  admitted = [v for v in entries if v["admission"] == "pass"]
  return dict(
    entries=len(entries),
    materials=len(once),
    admission=per("admission"),
    recognized=sum(v["kind"] == v["classified"] for v in entries),
    observed=sum(bool(v["facts"]) for v in entries),
    passed=len(admitted),
    admitted_units=len({v["unit"] for v in admitted}),
    checked=dict(Counter(v["check"] for v in admitted)),
    blocked_check=dict(Counter(v["check"] for v in entries if v["admission"] != "pass")),
    blocked_reason=dict(Counter(r for v in entries if v["admission"] != "pass" for r in v["blockers"])),
    processing_ms={
      k: timing([costs[u][k] for u in once if k in costs[u]]) for k in ["wall_ms", "read_ms", "solve_ms", "qa_ms"]
    },
  )


def analyze(panel, split, root, expected, others, groups):
  release = read_receipt(root, expected)
  stats = load(release / "summary.json")
  times = load(root / "timings.json")
  status = load(release / "compiled/report.json")["subjects"]
  tier = load(release / "tasks.json")
  inputs = load(release / "inputs.json")["entries"]
  refs = {}
  for name, fname in [("q", "framework.py"), ("j", "independent.mjs")]:
    path = others / (split + name + ".json")
    raw = load(path)
    check(
      raw["split"] == split and raw["content"] == expected and raw["reader"] == file_sha(HERE / fname),
      "Foreign comparison",
    )
    check(not refs.keys() & raw["cases"].keys(), "Duplicate control")
    refs.update(raw["cases"])
  codes = {k: v for k, v in panel["entries"].items() if v["split"] == split}
  check(refs.keys() == codes.keys() and len(inputs) == len(codes), "Dropped documents")
  entries = {}
  bykind = defaultdict(list)
  owners = {}
  for key, row in sorted(codes.items()):
    reg = inputs[Path(row["member"]).name]
    unit = reg["subject"]
    obs = status[unit]
    check(reg["seal"] == obs["inputs"]["primary"] == row["seal"], "Wrong raw file")
    check((obs["admission"] == "pass") == refs[key]["admitted"] == bool(obs["tasks"]), "Missing comparator")
    check(owners.setdefault(unit, row["kind"]) == row["kind"], "Cross-format byte duplicate")
    entry = dict(
      unit=unit,
      kind=row["kind"],
      classified=obs["medium"],
      facts=obs["observations"],
      admission=obs["admission"],
      blockers=obs["blockers"],
      check=refs[key]["state"],
      variants=sorted(obs["tasks"]),
    )
    entries[key] = entry
    bykind[row["kind"]].append(entry)
  check(owners.keys() == status.keys() == times["units"].keys(), "Orphan material")
  by = {k: totals(list(v), times["units"]) for k, v in [("all", list(entries.values())), *bykind.items()]}
  start = len(groups.problems)
  classes = ProblemClasses()
  kinds = defaultdict(ProblemClasses)
  results = {}
  for key, info in sorted(tier["items"].items()):
    unit, variant = key.split("/")
    kind = owners[unit]
    profile = load(release / "compiled" / key / "contract.json")
    check(status[unit]["tasks"][variant] == info["contract"] == profile["digest"], "Unbound task")
    recipe = profile["recipe"]
    track = info["track"]
    check(classes.add(key, recipe) == info["representative"], "Different partition")
    representative = kinds[kind].add(key, recipe)
    unique = split + "/" + key
    link = groups.add(unique, recipe)
    folder = release / "harbor" / track / "tasks" / info["task"]
    check(
      load(folder / "tests/contract.json")["digest"] == tier["items"][info["representative"]]["contract"],
      "Unbound Harbor",
    )
    results[key] = dict(
      medium=kind,
      local=info["representative"],
      by_medium=representative,
      global_rep=link,
      track=track,
      family=recipe["family"],
      novel=unique == link,
      seen_in=link.split("/")[0],
      package=info["task"],
    )
  for k, v in by.items():
    items = {a: b for a, b in results.items() if k in ("all", b["medium"])}
    cat = "local" if k == "all" else "by_medium"
    reps = [b for a, b in items.items() if b[cat] == a]
    v["variants"] = dict(Counter(it["family"] for it in items.values()))
    v["classes"] = dict(Counter(it["family"] for it in reps))
    v["new_vs_prior"] = dict(Counter(it["family"] for it in reps if it["seen_in"] == split))
    v["attribution"] = dict(Counter(it["seen_in"] for it in reps))
    v["new_after_merge"] = dict(Counter(it["family"] for it in reps if it["novel"]))
  check(len(groups.problems) - start == sum(x["novel"] for x in results.values()), "Improper union")
  check(stats["classes"] == len(classes.problems) and stats["variants"] == len(results), "Publication count")
  check(stats["eligible_entries"] == by["all"]["passed"], "Admission drift")
  return dict(
    by=by,
    entries=entries,
    issues=results,
    summary=stats,
    prior=start,
    cumulative=len(groups.problems),
    content=expected,
    controls=tier["certified"],
    receipts={f: file_sha(others / (split + f + ".json")) for f in "qj"},
    timing={k: v for k, v in times.items() if k != "units"},
  )


def main():
  p = argparse.ArgumentParser(description=__doc__)
  cmds = p.add_subparsers(dest="action", required=True)
  f = cmds.add_parser("freeze")
  f.add_argument("out", type=Path)
  r = cmds.add_parser("compare")
  r.add_argument("freeze", type=Path)
  r.add_argument("packets", type=Path)
  r.add_argument("controls", type=Path)
  r.add_argument("out", type=Path)
  r.add_argument("--dev", required=True, nargs=2)
  r.add_argument("--blind", nargs=2)
  a = p.parse_args()
  if a.action == "freeze":
    write(a.out, seal())
    print(file_sha(a.out), seal()["engine"])
    return
  bound = load(a.freeze)
  check(bound == seal(), "Engine or audit changed after freeze")
  history = prior(a.packets)
  stages = {}
  panel = load(HERE / "panel.json")
  for split, work in [("dev", a.dev), ("blind", a.blind)]:
    if work is None:
      continue
    stages[split] = analyze(panel, split, Path(work[0]), work[1], a.controls, history)
    for k, t in stages[split]["by"].items():
      print(split, k, t["entries"], t["passed"], t["classes"], t["attribution"], t["checked"])
  write(a.out, dict(format="texsys.intake.measure/1", freeze=file_sha(a.freeze), stages=stages))
  print(file_sha(a.out))


if __name__ == "__main__":
  main()
