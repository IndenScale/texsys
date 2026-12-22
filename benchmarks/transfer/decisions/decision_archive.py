"""Link class-level actions back to immutable source, package, evaluator, transcript and certificate."""

from pathlib import Path
from hashlib import sha256
from functools import lru_cache
from dataclasses import dataclass
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
BASE = ROOT / "tools/environment_factory"
EVIDENCE = HERE.parent / "evidence"
sys.path[:0] = [
  str(p)
  for p in (
    HERE,
    HERE.parent / "counterexamples",
    ROOT / "src",
    *(BASE / n for n in ("decisions", "delivery", "stock", "coupling")),
  )
]
import rebuild  # noqa:E402
from rebuild import expect as check, pin, encode, sealed  # noqa:E402
import qualified  # noqa:E402
import cut_limit  # noqa:E402
import cut_bound  # noqa:E402
import coupled_limit  # noqa:E402
import coupled_bound  # noqa:E402
import decision_baselines as methods  # noqa:E402
from texsys.strict_json import loads  # noqa:E402

ANCHOR = "sha256:f7261d4f977042e18240228f382c144a0bf1f2f6d91128e85c529f8ffb147581"
REFERENCES = {
  "35/cuts/release/archived": "cb36baf10004bf1e34ff0c14968bb1ecf2ed5048b803ff0abeaf9da3247ea637",
  "35/cuts/bundle-v35-clearcut-library-archived": "ca81c8445d19a999b640df9d078fb97b72d7ff60da5a6e47b74009e093cb30b5",
  "35/cuts/bundle-v35-clearcut-library-dev": "b7c2c56cbb8908d16f533744100ed7332b1af30bc060dbfc741068a928548e41",
  "35/cuts/bundle-v35-clearcut-library-first": "ee6333b54769b4d4c784b5ad9709972c305bb1ca6c36f3111a6960dbc499e0f6",
  "35/cuts/bundle-v35-clearcut-library-second": "3d0fd02d7e22aa9274ca29e03d4e6cd09ad04c929bf403aabd339bb61af4a592",
  "39/release/bundle-v39-auxiliary-library-dev": "37e1582666f488232062646b688f42ed18d324c715d3076e7b596cc56cef68c2",
}
ENGINES = {"clearcut": (cut_limit, cut_bound), "auxiliary": (coupled_limit, coupled_bound)}
ORDER = ("archived", "dev", "first", "second")


def digest(data):
  return "sha256:" + sha256(data).hexdigest()


@lru_cache(maxsize=1)
def anchors():
  return loads(sealed(EVIDENCE / "reporting/summary.json", ANCHOR).decode())["inputs"]


def read(index, expected=None):
  stored = anchors().get("transfer-" + index + ".json")
  if index in REFERENCES:
    extra = "sha256:" + REFERENCES[index]
    check(stored in (None, extra), "Conflicting archive receipts")
    stored = extra
  check((stored or expected) and (not expected or stored in (None, expected)), "Unbound receipt " + index)
  return rebuild.evidence(index, stored or expected)


def emit(path, doc):
  path.parent.mkdir(exist_ok=True, parents=True)
  data = encode(doc)
  if path.exists():
    sealed(path, digest(data))
  else:
    with path.open("xb") as f:
      f.write(data)
  return digest(data)


def group_receipts(family, phase):
  check(family in ENGINES and phase in ORDER, "Unknown set")
  if family == "clearcut":
    base = "35/cuts/"
    card = read(base + "release/" + phase)
    table = read(base + phase, card["fields"])["records"]
    group = card["group"]
    tag = "v35-clearcut-library-" + phase
    sheet = read(base + "bundle-" + tag)
    history = base + "trial-" + phase if phase != "archived" else None
  elif phase == "dev":
    base = "39/release/"
    group = read(base + "dev")["group"]
    table = None
    tag = "v39-auxiliary-library-dev"
    sheet = read(base + "bundle-" + tag)
    history = base + "trial-dev"
  else:
    check(phase in ("first", "second"), "Invalid joint set")
    group = read("42/collection/" + phase + "/joint/record")["stamp"]
    table = None
    tag = "v42-joint-library-" + phase
    sheet = read("42/bundles/" + phase + "/bundle-" + tag)
    history = None
  check(all(group[k] == sheet[k] for k in ("release", "selection", "engine", "summary")), "Unrelated task library")
  return group, table, tag, sheet["data"], history


@dataclass(frozen=True)
class Task:
  phase: str
  name: str
  form: str
  source: str
  profile: dict
  ticket: dict
  reference: dict
  oracle: str

  @property
  def rule(self):
    return self.profile["recipe"]

  @property
  def family(self):
    return self.rule["family"]

  @property
  def best(self):
    return self.ticket["proof"]["value"]

  def verify(self):
    kernel, bound = ENGINES[self.family]
    check(
      pin(self.profile) == pin(qualified.bind(self.rule, self.profile["source"], kernel)), "Archived evaluator drift"
    )
    check(pin(self.ticket) == pin(qualified.certificate(self.profile, self.ticket["proof"], bound)), "Wrong proof")
    score = self.grade(self.reference)
    check(score["optimal"] and score["decision"] == self.oracle, "Reference not reproduced")
    return score

  def grade(self, choice):
    kernel, proof = ENGINES[self.family]
    decision = qualified.judge(self.profile, kernel, None if choice is None else encode(choice))
    earned = qualified.earned(self.profile, decision, self.ticket, proof)
    value = decision["quality"]["value"] if decision["quality"] else None
    check(
      proof.calculate(self.rule, choice) == value and (decision["status"] == "pass") == bool(value),
      "Two scores disagree",
    )
    return dict(
      choice=choice,
      status=decision["status"],
      value=value,
      decision=decision["digest"],
      optimal=earned["rewards"]["at_bound"],
      rejected=[c["rule"] for c in decision["checks"] if c["status"] == "fail"],
      reason=decision["issue"],
    )


def load_group(root, family, phase):
  group, table, tag, sheet, history = group_receipts(family, phase)
  entries = {v["task"]: (k, v) for k, v in group["entries"].items() if v.get("task")}
  check(
    len(entries) == group["summary"]["records"] and all(v["admission"] == "pass" for _, v in entries.values()),
    "Incomplete assigned tasks",
  )
  bundle = rebuild.Bundle(root, "texsys-harbor-" + tag + ".tar.gz", sheet)
  tasks = {}
  try:
    qa = bundle.get("primary/qa")["results"]
    for name in sorted(qa):
      k, item = entries[name]
      q = qa[name]
      path = "primary/tasks/" + name + "/"
      # Follow tar member order to avoid decompressing the package for each task.
      ref = bundle.get(path + "solution/design")
      ticket = bundle.get(path + "tests/certificate")
      profile = bundle.get(path + "tests/contract")
      check(
        item["contract"] == q["contract"] == profile["digest"]
        and item["observation"] == pin(profile["recipe"]["observed"])
        and profile["variant"] == family,
        "Detached representative",
      )
      task = Task(phase, name, item["form"], k, profile, ticket, ref, q["controls"]["reference"]["digest"])
      check(task.best == item["metrics"]["value"], "Changed lower bound")
      tasks[name] = task
  finally:
    bundle.archive.close()
  forms = {t.form: t for t in tasks.values()}
  check(
    len(tasks) == len(forms) == group["summary"]["classes"]
    and set(forms) == {row["form"] for _, row in entries.values()},
    "Broken class coverage",
  )
  for name, (k, row) in entries.items():
    exemplar = forms[row["form"]]
    if table is not None:
      check(pin(table[k]["facts"]) == row["observation"], "Changed outline facts")
    else:
      check(row["observation"] == pin(exemplar.rule["observed"]), "Joint equivalence needs more than exact observation")
    check(row["metrics"]["value"] == exemplar.best, "Class changes lower bound")
  return (
    tasks,
    entries,
    table,
    history,
    dict(
      archive=sheet["archive"],
      release=group["release"],
      engine=group["engine"],
      raw=len(entries),
      representatives=len(forms),
    ),
  )


def delayed_actions(task, mode, records, bundle, row):
  archive = records["results"][mode][task.name]["turns"]
  expected = row[mode]
  check(1 <= len(archive) == len(expected["history"]) <= 3, "Missing turns")
  seen = []
  chosen = None
  for j, (turn, h) in enumerate(zip(archive, expected["history"], strict=True), 1):
    path = f"{task.phase}/{mode}/{task.name}/{j}/"
    check(
      j == turn["index"] and turn["status"] == h["status"] and turn["finish"] == h["finish"], "Archived event changed"
    )
    if h["status"] == "protocol":
      check(not turn["reward"] and "candidate" not in turn, "Malformed turn scored")
      score = None
    else:
      design = bundle.get(path + "design")
      rep = bundle.get(path + "authoritative")
      score = task.grade(design)
      check(
        pin(design) == turn["candidate"]
        and score["decision"] == rep["digest"] == h["decision"]
        and score["status"] == h["status"]
        and score["value"] == h["value"],
        "Response score drift",
      )
      chosen = j
    seen.append(dict(index=j, status=turn["status"], response=turn["response"], finish=turn["finish"], score=score))
  result = seen[chosen - 1]["score"] if chosen else task.grade(None)
  check(
    chosen == expected["original_index"]
    and expected["decision"] == result["decision"]
    and expected["status"] == result["status"]
    and expected["value"] == result["value"],
    "Changed final submission",
  )
  return dict(history=seen, last=chosen, final=result)


def history_for(root, tasks, path):
  if not path:
    return {}, None
  head = next(iter(tasks.values()))
  phase = head.phase
  audit = read(path + "/audit/review")
  units = read(path + "/input", audit["inputs"])["units"]
  responses = read(path + "/responses")
  check(responses["controls"] == audit["inputs"], "Responses from another trial")
  committed = {(r["task"], r["role"], r["index"]): r for r in responses["requests"]}
  check(len(committed) == len(responses["requests"]), "Duplicate request")
  old = audit["groups"][phase]["actions"]
  name = next(k for k in audit["archives"] if k.startswith("transfer-") and "-model-" in k)
  bundle = rebuild.Bundle(root, name, audit["archives"][name])
  records = {}
  try:
    run = bundle.get(phase + "/run")
    check(run["temperature"] == 0 and run["max_turns"] == 3 and run["max_tokens"] == 3072, "Changed interaction limits")
    check(
      old.keys() == run["results"]["direct"].keys() == run["results"]["program"].keys() and old.keys() <= tasks.keys(),
      "Historical subset mismatch",
    )
    for key, row in old.items():
      t = tasks[key]
      check(
        t.profile["digest"] == units[key]["contract"]
        and t.form == units[key]["form"]
        and t.oracle == row["oracle"]["decision"],
        "History attached to another task",
      )
      result = {}
      for mode in ("direct", "program"):
        track = delayed_actions(t, mode, run, bundle, row)
        for turn in track["history"]:
          claim = committed.pop((key, mode, turn["index"]))
          check(turn["response"] == claim["response"] and turn["status"] == claim["status"], "Request binding changed")
        result[mode] = track
      records[key] = dict(traces=result, prior={k: v for k, v in row.items() if k not in result})
    check(not committed, "Unaccounted responses")
    return records, dict(
      history=bundle.digest,
      model=run["model"],
      protocol=audit["protocol"],
      trials=len(records),
      turns=len(responses["requests"]),
    )
  finally:
    bundle.archive.close()


def compare(task, prior):
  pairs = (
    {"blind": "fitted_blind", "common": "constant", "simple": "envelope"}
    if task.family == "clearcut"
    else {"blind": "maximum", "common": "constant", "simple": "ignore", "informed": "balanced"}
  )
  scores = {}
  costs = {}
  for label in (*methods.CONSTANTS[task.family], *methods.PUBLIC[task.family]):
    plan, seconds = methods.run(task.family, label, task.rule)
    score = task.grade(plan)
    score["timeout"] = seconds > 2
    costs[label] = seconds
    if prior and label in pairs and not score["timeout"]:
      original = prior["prior"][pairs[label]]
      check(
        pin(plan) == pin(original["choice"]) and original["decision"] == score["decision"],
        "Legacy strategy changed " + label,
      )
      score["legacy_match"] = True
    scores[label] = score
  return scores, costs
