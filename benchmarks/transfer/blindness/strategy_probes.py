"""Extract and replay a small set of physical counterexamples without loading or executing model programs."""

from argparse import ArgumentParser
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import strategy_replay as r  # noqa:E402
from strategy_replay import arc, check, pin  # noqa:E402
import strategy_panel as panel  # noqa:E402

REPORT = "sha256:52b08c69a181284576c5596cadc9f1dd3378240f52cb876d676b71efdd8f1636"
STORE = arc.EVIDENCE / "transfer-50"
CONTROLS = {
  "rig": ("blind", "simple", "informed", "original_skip_energy", "original_skip_recovery", "original_ignore_order"),
  "supply": ("blind", "simple", "informed", "full", "original_peak_optimum"),
}


def observes(t):
  stats = {k: t["choices"][k] for k in CONTROLS[t["domain"]]}
  for mode, j in t["traces"].items():
    end = j["final"]
    if end["choice"] is None:
      end = dict(end, status="absent")
    stats[mode] = end
  return stats


def packed(z):
  return {k: z[k] for k in ("decision", "merit", "choice")}


def read(file, sha):
  return arc.loads(arc.sealed(file, sha).decode())


def extract(root, path):
  result = read(path, REPORT)
  inputs = {}
  for filename, digest in result["inputs"].items():
    if filename.startswith("raw/"):
      for row in read(STORE / filename, digest)["rows"]:
        inputs[row["key"]] = row
  included = {}
  for label, study in result["subjects"].items():
    cases = study["selection"]["unseen"]
    included[label] = panel.panel({x: panel.contrasts(observes(inputs[x]), inputs[x]["best"]) for x in cases})
  selected = {x for group in included.values() for x in group["selected"]}
  examples = {}
  found = set()
  for tag in sorted({k.split("/")[0] for k in selected}):
    for task, _ in r.study(root, tag):
      if task.key not in selected:
        continue
      row = inputs[task.key]
      check(row["profile"] == task.profile["digest"] and row["ticket"] == task.ticket["digest"], "Unrelated evidence")
      single = {}
      for prop, entry in result["evidence"][task.key]["one"].items():
        for kind, pair in entry.items():
          key = (task.domain, prop, kind)
          if key not in found and pair:
            cat = task.finite().catalogue
            single[prop + "/" + kind] = [packed(task.grade(dict(plan=list(cat[i][1])))) for i in pair]
            found.add(key)
      examples[task.key] = dict(
        domain=task.domain,
        phase=task.phase,
        design=task.profile,
        ticket=task.ticket,
        reference=packed(row["reference"]),
        actions={k: packed(z) for k, z in observes(row).items()},
        single=single,
      )
  check(set(examples) == selected, "Lost examples")
  return dict(
    format="texsys.transfer.contrast-panel/1",
    report=REPORT,
    method=arc.digest(Path(panel.__file__).read_bytes()),
    inventory=included,
    examples=examples,
  )


def replay_example(name, row):
  tag, group, ident = name.split("/")
  ticket = row["ticket"]
  choices = row["actions"]
  task = r.Trial(tag, row["phase"], group, ident, row["design"], ticket, row["reference"]["choice"], {})
  problem = task.finite()
  check(
    task.domain == row["domain"] and set(choices) == {*CONTROLS[task.domain], "program", "direct"}, "Unrelated policies"
  )

  def regrade(pick):
    actual = task.grade(pick["choice"])
    check(pin(packed(actual)) == pin(pick), "Different decision or quality")
    if pick["choice"] is None:
      actual["status"] = "absent"
    return actual

  check(regrade(row["reference"])["optimal"], "Unknown reference")
  values = {role: regrade(pick) for role, pick in choices.items()}
  for k, fn in r.actions.METHODS[task.family].items():
    plan = fn() if k in ("blind", "full") else fn(task.rule)
    check(pin(plan) == pin(choices[k]["choice"]), "Control changed")
  axes = (
    ("head_arm", "specimen_arm", "head", "stage", "readout")
    if task.domain == "rig"
    else ("plants", "stores", "u0", "u1", "u2", "u3", "u4", "u5")
  )
  for code, pair in row["single"].items():
    a, b = map(regrade, pair)
    key, kind = code.split("/")
    changed = [i for i, (x, y) in enumerate(zip(a["choice"]["plan"], b["choice"]["plan"], strict=True)) if x != y]
    check(changed == [axes.index(key)] and a["status"] == "pass", "Not a one-coordinate change")
    check(
      (kind == "eligibility" and b["status"] == "fail")
      or (kind == "price" and b["status"] == "pass" and a["value"] != b["value"]),
      "Missing design effect",
    )
  return problem.identity, panel.contrasts(values, problem.best)


def verify(doc, only=None):
  check(doc["report"] == REPORT and doc["method"] == arc.digest(Path(panel.__file__).read_bytes()), "Wrong panel")
  check(
    set(doc["inventory"]) == set(CONTROLS)
    and {n for p in doc["inventory"].values() for n in p["selected"]} == set(doc["examples"]),
    "Incomplete panel",
  )
  if only:
    row = doc["examples"][only]
    _, signals = replay_example(only, row)
    check(
      signals == {tuple(g["signal"]) for g in doc["inventory"][row["domain"]]["goals"] if only in g["covered"]},
      "Altered contrast",
    )
    return {only: len(signals)}
  summary = {}
  for label, scope in doc["inventory"].items():
    signatures = {}
    classes = set()
    singles = set()
    for name in scope["selected"]:
      row = doc["examples"][name]
      check(row["domain"] == label, "Wrong domain")
      form, signatures[name] = replay_example(name, row)
      classes.add(form)
      singles.update(row["single"])
    check(len(classes) == len(scope["selected"]), "Duplicate decisions")
    pairs = {tuple(q["signal"]): q["covered"] for q in scope["goals"]}
    check(
      set(pairs) == set.union(*signatures.values())
      and all(names == sorted(n for n, s in signatures.items() if event in s) for event, names in pairs.items()),
      "Witnesses changed",
    )
    summary[label] = dict(classes=len(classes), events=len(pairs), single=len(singles))
  return summary


if __name__ == "__main__":
  parser = ArgumentParser(description=__doc__)
  parser.add_argument("--packages", type=Path, default=arc.ROOT / "build/engineering")
  parser.add_argument("--input", type=Path, default=STORE / "panel.json")
  parser.add_argument("--report", type=Path, default=STORE / "results.json")
  parser.add_argument("--only")
  action = parser.add_mutually_exclusive_group(required=True)
  action.add_argument("--build", type=Path)
  action.add_argument("--expect")
  args = parser.parse_args()
  if args.build:
    doc = extract(args.packages, args.report)
    print(verify(doc), arc.emit(args.build, doc))
  else:
    print(verify(read(args.input, args.expect), args.only))
