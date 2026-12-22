"""Re-evaluate the same actions, including every submitted intermediate design, with the new objective channel."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter, defaultdict
from pathlib import Path
import shutil
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[2] / "tools/environment_factory/optimality")]
import experiment as exp  # noqa:E402
from experiment import jobs, review, model, qual, require, load, file_digest, fingerprint, inventory, put  # noqa:E402
import attainment  # noqa:E402
from review import enriched  # noqa:E402

PANEL = "sha256:5312f67ae76805cb9250333d3da392f05474d7ec8bdac56f481714821e3b5280"
PROGRAMS = "sha256:2992643c84e748898daa35ba0dcb8959248b00d64895c20d849817a7d11611bf"
PREVIOUS = "sha256:9e91298c9b50a6ffd6ab95a1cac44c406220738b1abac2119eba844c67370ca5"
OBSERVED = "sha256:67fa0a20f55a755eae9d7201d567681e639750fd416b67d0b441387ec3fac3b4"
REPLAYS = ("direct", "program", "constant")


def previous(home):
  return home.parent / "mixed18"


def plan(home, old):
  if old:
    earlier = previous(home)
    review.check_parent(earlier, earlier / "review-01")
    summary = earlier / "review-01/actions.json"
    require(
      file_digest(summary) == OBSERVED and load(summary)["method"] == file_digest(Path(review.__file__)),
      "Old submissions changed",
    )
    return jobs.sources(earlier), PREVIOUS, OBSERVED, review.OLD
  return exp.verified(home, PANEL)["batches"], exp.RELEASE, PANEL, PROGRAMS


def official(root, pin):
  require(file_digest(root / "receipt.json") == pin, "Incorrect quality receipt")
  seal = load(root / "receipt.json")
  dest = root / "release"
  policy = load(dest / "policy.json")
  require(
    fingerprint(inventory(dest)) == seal["content"]
    and fingerprint(policy) == seal["engine"]
    and policy["checker"] == attainment.engine(),
    "Changed certificates",
  )
  return load(dest / "report.json")["deliveries"]


def tally(rows):
  counts = defaultdict(Counter)
  for record in rows.values():
    for name, event in record["outcomes"].items():
      for label in ("all", "fresh" if record["fresh"] else "seen", record["family"]):
        key = name + "/" + label
        counter = counts[key]
        counter["total"] += 1
        counter[event["status"]] += 1
        if event["status"] == "pass":
          counter["at_bound"] += event["rewards"]["at_bound"]
          counter["can_improve"] += 1 - event["rewards"]["at_bound"]
          counter["beats_original"] += int(event["value"] < record["outcomes"]["oracle"]["value"])
          counter["under_original"] += int(event["value"] > record["outcomes"]["oracle"]["value"])
      require(
        event["rewards"]["reward"] == int(event["status"] == "pass")
        and (event["status"] == "pass" or not any(event["rewards"].values())),
        "Invalid reward",
      )
  return {k: dict(v) for k, v in counts.items()}


def score(src, enhanced, candidate, expected=None):
  before, certified = qual.judge(src, candidate)
  if expected is not None:
    require(qual.compact(before, certified) == expected, "Different archived decision")
  if certified is None:
    profile = load(enhanced / "tests/contract.json")
    proof = load(enhanced / "tests/certificate.json")
    raw = qual.encode(candidate) if candidate is not None else None
    after, merit = attainment.assess(profile, proof, raw)
    require(before == after, "Different raw decision or measurement")
  else:
    require(enhanced == src, "Unexpected change to previously certified task")
    after, merit = before, certified
  require(
    after["contract"] == merit["contract"]
    and after["digest"] == merit["decision"]
    and merit["quality_available"] == bool(after["reward"]),
    "No binding",
  )
  return after, merit


def record(hard, merit):
  obj = qual.compact(hard, None)
  obj.pop("certified")
  obj.update(merit=merit["digest"], rewards=merit["rewards"], bound=merit["bound"])
  return obj


def process(source, project, group, batch, history, shortcuts, fixed, full):
  traces = review.model_trace(source / "agents" / group, batch) if full else {}
  actions = {}
  records = {}
  decisions = {}
  tests = []
  for key, entry in batch["tasks"].items():
    task = project["before"] / "tasks" / key
    final = project["after"] / "tasks" / key
    previous_row = history[key] if history else None
    old_scores = previous_row["outcomes"] if previous_row else {}
    trial = fixed[key]
    unchanged = task == final
    require(
      entry["contract"] == load(final / "tests/contract.json")["digest"]
      and model.runner.binding(task) == model.runner.binding(final),
      "Contract or observation drift",
    )
    candidates = dict(
      oracle=load(task / "solution/design.json"), nop=None, constant=qual.old_design(source, trial, key, entry)
    )
    observation = model.runner.binding(task)[0]
    stress = dict(qual.shortcut(observation))
    traces_here = {}
    submitted = {}
    for role, items in traces.items():
      path = source / "agents" / group / role
      design, chain = review.model_action(task, path, entry, items[key], role)
      if previous_row:
        require(previous_row["traces"][role] == chain, "Earlier trace changed")
      candidates[role] = design
      traces_here[role] = chain
      submitted[role] = []
      for i, t in enumerate(chain["turns"], 1):
        if t["status"] == "protocol":
          submitted[role].append(dict(status="protocol"))
          continue
        item = load(path / key / str(i) / "design.json")
        submitted[role].append(record(*score(task, final, item, t)))
    outcomes = {}
    actions[key] = {}
    for role, candidate in (candidates | stress).items():
      expected = old_scores.get(role)
      if shortcuts and role in stress:
        expected = shortcuts[key]["outcomes"][role]
      if history:
        require(expected is not None, "Missing previous decision")
      h, grade = score(task, final, candidate, expected)
      outcomes[role] = record(h, grade)
      if role in candidates:
        payload = enriched.payload(candidate, h, grade)
        actions[key][role] = payload
        decisions.setdefault(role, {})[key] = h
        if not unchanged:
          tests.extend((final, public, role, payload) for public in (True, False))
      if role in traces and traces_here[role]["submission"]:
        require(outcomes[role] == submitted[role][traces_here[role]["submission"] - 1], "Terminal response changed")
    if full:
      require(set(candidates) == set(jobs.ROLES), "Incomplete candidate set")
    require(outcomes["oracle"]["status"] == "pass" and outcomes["nop"]["status"] == "indeterminate", "Bad controls")
    records[key] = dict(
      family=entry["family"],
      fresh=previous_row["novel"] if history else entry["novel"],
      contract=entry["contract"],
      fixed_status=trial["status"],
      external=unchanged,
      traces=traces_here,
      turns=submitted,
      outcomes=outcomes,
    )
  return actions, records, decisions, tests


def assess(home, folder, old, full):
  sets, receipt, registered, programs = plan(home, old)
  source = previous(home) if old else home
  origin = source / ("first" if old else "before") / "run/work"
  layer = home / ("previous-a" if old else "unseen-first")
  delivered = official(layer, receipt)
  history = load(source / "review-01/actions.json")["records"] if old else None
  shortcuts = load(source / "shortcuts.json")["records"] if old else None
  fixed = qual.reuse_report(source, programs)
  if not old:
    require(load(source / "prior/report.json")["selection"] == PANEL, "Unlinked prior")
  groups = {}
  rows = {}
  pins = {}
  folder.mkdir()
  materialized = set()
  for name, batch in sorted(sets.items()):
    root = batch["root"]
    tier = origin / root
    official_tier = tier
    if root in delivered:
      official_tier = layer / "release/harbor" / root
      require(fingerprint(inventory(official_tier)) == delivered[root]["snapshot"], "Wrong grade")
      materialized.add(root)
    else:
      require(old and batch["certified"], "Unproved representative")
    targets = dict(before=tier, after=official_tier)
    model_run = source / "agents" / name / "run.json"
    if full:
      pins[name] = file_digest(model_run)
    attempts, data, decisions, checks = process(source, targets, name, batch, history, shortcuts, fixed, full)
    if full:
      require(pins[name] == file_digest(model_run), "Answers changed")
    require(not rows.keys() & data.keys(), "Task conflict")
    rows.update(data)
    print(name, {k: v for k, v in tally(data).items() if k.endswith("/all")}, flush=True)
    if full and root in delivered:
      destination = folder / "harbor" / name / "primary"
      shutil.copytree(official_tier, destination)
      dataset = fingerprint(inventory(destination))
      require(dataset == delivered[root]["snapshot"], "Copy mismatch")
      records = {}
      for role in REPLAYS:
        where = folder / "trials" / name / role / "trace"
        reference = {k: v[role]["candidate"] for k, v in attempts.items()}
        records[role] = enriched.prepare(
          where,
          destination,
          "prior_program" if role == "constant" else model.MODEL + "/" + role,
          reference,
          decisions[role],
          dict(panel=registered, programs=programs, model=pins[name], overlay=receipt),
        )
      if old:
        src = source / "review-01" / name / "images.json"
        require(file_digest(src) == load(source / "review-01/versions.json")["batches"][name]["images"], "Image drift")
        shutil.copyfile(src, folder / "trials" / name / "images.json")
      groups[name] = dict(dataset=dataset, replays=records, actions=attempts, isolated=enriched.verify_controls(checks))
      print(name, groups[name]["isolated"], flush=True)
  require(rows.keys() == fixed.keys() and materialized == delivered.keys(), "Missing task")
  if history:
    require(history.keys() == rows.keys(), "Different population")
  summary = tally(rows)
  stats = review.inference_overview(rows.values()) if full else {}
  if old and full:
    require(stats == load(source / "review-01/actions.json")["interfaces"], "Inference drift")
  calculation = dict(
    format="texsys.optimality.replay/1",
    cohort="older" if old else "unseen",
    study=registered,
    method=file_digest(Path(__file__)),
    inputs=receipt,
    pins=pins,
    programs=programs,
    records=rows,
    counts=summary,
    interfaces=stats,
    engine=enriched.engine(),
    groups=groups,
  )
  require(
    plan(home, old)[1:] == (receipt, registered, programs) and official(layer, receipt) == delivered,
    "Unstable measurement",
  )
  memo = folder / "review.json"
  put(memo, calculation)
  tag = file_digest(memo)
  if full:
    enriched.verified(memo, tag)
  print(tag, {k: v for k, v in summary.items() if k.endswith("/all")}, flush=True)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("cohort", choices=("older", "unseen"))
  p.add_argument("name")
  p.add_argument("--shortcuts-only", action="store_true")
  a = p.parse_args()
  base = a.home.resolve()
  assess(base, base / a.name, a.cohort == "older", not a.shortcuts_only)
