"""Match every response to the normalized observation, not to the name of a demonstration."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import jobs  # noqa:E402
import qualification as qual  # noqa:E402
import audit  # noqa:E402
from jobs import file_digest, require, load, put, enriched, model, inventory, fingerprint  # noqa:E402

VERSIONS = "sha256:4f71f3aac9860ed7ad200fecc13d8b3db9d4a9c29e2d2ac9787062e5a5deac4b"
OLD = "sha256:b895e86a6d426611e202a3fc2031dce7d30a8b5b425df1a4008e93f78f9e85ce"
EXPOSURE = "sha256:a6c19f164fb441c101edffdb730b6353bd14a179dbad8501bc33b8f1ee0d0fcd"
ADVERSARIAL = "sha256:87969e852751be53fb251625a40646162efae28615a26afce372d12c723bbc63"
program = model.runner.program
active = model.runner.active


def check_parent(home, base):
  require(
    file_digest(base / "versions.json") == VERSIONS and jobs.setup(home, base) == load(base / "versions.json"),
    "Unverified campaign",
  )
  require(
    file_digest(home / "precedents.json") == EXPOSURE and file_digest(home / "shortcuts.json") == ADVERSARIAL,
    "Exposure or quality studies changed",
  )
  require(load(home / "agents/selection.json") == model.releases(home), "Changed model panel")


def model_trace(path, batch):
  info = load(path / "run.json")
  require(
    info["scripts"] == model.runner.code_pins(model)
    and info["image"] == qual.fixed.IMAGE
    and not info["reverse"]
    and info["manifest"] == batch["dataset"]
    and info["model"] == model.MODEL
    and info["max_tokens"] == 3072
    and info["temperature"] == 0
    and info["max_turns"] == 3,
    "Protocol mismatch",
  )
  require(
    info["results"].keys() == {"direct", "program"}
    and all(group.keys() == batch["tasks"].keys() for group in info["results"].values()),
    "Unfinished inference",
  )
  return info["results"]


def model_action(task, path, entry, row, role):
  name = task.name
  record, word, binding = model.runner.binding(task)
  require(
    row["task"] == name and not row.get("interruption") and all(row[k] == v == entry[k] for k, v in binding.items()),
    "Unbound response",
  )
  protocol = program.base.PROTOCOL if role == "direct" else program.POLICY
  chain = active.prompt_chain(model.MODEL, protocol, record, word, path, row)
  require(1 <= len(chain) <= 3 and not any(t["reward"] for t in chain[:-1]), "Run exceeds budget or stops late")
  history = []
  design = None
  last = None
  for i, turn in enumerate(row["turns"], 1):
    root = path / name / str(i)
    if turn["status"] == "protocol":
      require(not (root / "design.json").exists(), "Stray design")
      history.append(dict(status="protocol", issue=turn["error"]))
      continue
    design = load(root / "design.json")
    hard, merit = qual.judge(task, design)
    trace = load(root / "checks.json")
    reply = load(root / "authoritative.json")
    require(
      hard["digest"] == trace["digest"] == reply["digest"]
      and hard["status"] == turn["status"]
      and hard["candidate"] == turn["candidate"]
      and hard["reward"] == turn["reward"]
      and active.normalize_feedback(reply) == load(root / "feedback.json"),
      "Public decision disagreement",
    )
    if role == "program":
      tick = row["actions"][i - 1]
      require(
        tick["design"] == turn["candidate"]
        and tick["raw"] == turn["response"]
        and program.base.digest(load(root / "program.json")["code"].encode()) == tick["source"],
        "Generated program drift",
      )
    history.append(qual.compact(hard, merit))
    last = i
  require(
    last == row.get("submission") and row["reward"] == (history[last - 1]["status"] == "pass" if last else 0),
    "Incorrect terminal action",
  )
  totals = Counter()
  for turn in row["turns"]:
    totals.update({k: v for k, v in turn["usage"].items() if type(v) is int})
  trace = dict(
    chain=active.fingerprint(chain),
    turns=history,
    seconds=row["seconds"],
    submission=last,
    usage=dict(totals),
    completions=dict(Counter(t["finish"] for t in chain)),
  )
  return design, trace


def family(home, base, name, batch, prior, seen, attacks):
  tier = home / "first/run/work" / batch["root"]
  path = home / "agents" / name
  output = base / name
  traces = model_trace(path, batch)
  actions = {}
  records = {}
  judgments = {}
  histories = {}
  keep = file_digest(path / "run.json")
  for key, entry in batch["tasks"].items():
    task = tier / "tasks" / key
    constant = qual.old_design(home, prior[key], key, entry)
    profiles = dict(oracle=load(task / "solution/design.json"), nop=None, constant=constant)
    times = {}
    for role, rows in traces.items():
      profiles[role], times[role] = model_action(task, path / role, entry, rows[key], role)
    scores = {}
    hist = attacks[key]
    for role, candidate in profiles.items():
      hard, grade = qual.judge(task, candidate)
      scores[role] = qual.compact(hard, grade)
      records.setdefault(role, {})[key] = candidate
      judgments.setdefault(role, {})[key] = hard
      binding = dict(decision=hard["digest"], status=hard["status"], candidate=hard["candidate"], reward=hard["reward"])
      if grade:
        binding.update(merit=grade["digest"], rewards=grade["rewards"])
      actions.setdefault(key, {})[role] = binding
    require(
      scores["constant"] == hist["outcomes"]["prior"]
      and scores["oracle"]["status"] == "pass"
      and scores["nop"]["status"] == "indeterminate",
      "Control changed",
    )
    histories[key] = dict(
      family=entry["family"],
      novel=not seen[key],
      novel_registered=entry["novel"],
      contract=entry["contract"],
      traces=times,
      objective=hist["objective"],
      outcomes=scores,
    )
  require(keep == file_digest(path / "run.json"), "Model trace changed")
  replay = {}
  for role in ("constant", "direct", "program"):
    trace = output / role / "trace"
    if trace.exists():
      require(
        load(trace / "run.json")["parents"] == dict(agents=keep, fixed=OLD, inputs=jobs.TRIAL), "Wrong trace parent"
      )
      expected, _, _ = audit.controls(tier, trace)
      require(all(v["replay"]["digest"] == judgments[role][k]["digest"] for k, v in expected.items()), "Replay drift")
      replay[role] = fingerprint(inventory(trace))
    else:
      replay[role] = enriched.prepare(
        trace,
        tier,
        "prior_program" if role == "constant" else model.MODEL + "/" + role,
        records[role],
        judgments[role],
        dict(agents=keep, fixed=OLD, inputs=jobs.TRIAL),
      )
  return dict(traces=replay, actions=actions, model=keep), histories


def inference_overview(items):
  data = {}
  for role in ("direct", "program"):
    seq = [v["traces"][role] for v in items]
    turns = [t for e in seq for t in e["turns"]]
    usage = Counter()
    finishes = Counter()
    for r in seq:
      usage.update(r["usage"])
      finishes.update(r["completions"])
    data[role] = dict(
      tasks=len(seq),
      turns=len(turns),
      statuses=dict(Counter(t["status"] for t in turns)),
      missing=sum(x["submission"] is None for x in seq),
      usage=dict(usage),
      finish=dict(finishes),
      time_s=round(sum(x["seconds"] for x in seq), 4),
      shortcuts=dict(Counter(tag for r in turns if r["status"] == "fail" for tag in r["failed"])),
      first=sum(x["turns"][0]["status"] == "pass" for x in seq),
    )
  return data


def prepare(home, base):
  check_parent(home, base)
  records = {}
  batches = {}
  seen = {v["package"]: bool(v["prior"]) for v in load(home / "precedents.json")["forms"].values()}
  stress = load(home / "shortcuts.json")["records"]
  prior = qual.reuse_report(home, OLD)
  for name, b in jobs.sources(home).items():
    batch, rows = family(home, base, name, b, prior, seen, stress)
    print(name, qual.tally(rows.values())["direct"], qual.tally(rows.values())["program"], flush=True)
    records.update(rows)
    batches[name] = batch
  require(records.keys() == seen.keys() == prior.keys(), "Missing model observations")
  result = dict(
    format="texsys.portfolio.actions/1",
    versions=VERSIONS,
    method=file_digest(Path(__file__)),
    stress=ADVERSARIAL,
    ledger=EXPOSURE,
    model=jobs.TRIAL,
    previous_program=OLD,
    batches=batches,
    records=records,
    counts=qual.tally(records.values()),
    exposure="extended",
    interfaces=inference_overview(records.values()),
  )
  dest = base / "actions.json"
  if dest.exists():
    require(load(dest) == result, "Re-analysis differs")
  else:
    put(dest, result)
  print(file_digest(dest), {k: v for k, v in result["counts"].items() if "/" not in k})


def validate(home, base, expected):
  check_parent(home, base)
  require(file_digest(base / "actions.json") == expected, "Incorrect replay pin")
  study = load(base / "actions.json")
  require(study["versions"] == VERSIONS and study["method"] == file_digest(Path(__file__)), "Study drift")
  counts = Counter()
  summaries = {}
  ids = set()
  jobs_seen = set()
  signed = load(base / "versions.json")["batches"]
  for name, meta in study["batches"].items():
    tier = home / "first/run/work" / signed[name]["root"]
    events = meta["actions"]
    directory = base / name
    outcomes = {}
    for role in jobs.ROLES:
      standard = role in ("oracle", "nop")
      replay = "direct" if standard else role
      trace = directory / replay / "trace"
      require(fingerprint(inventory(trace)) == meta["traces"][replay], "Changed replay")
      boundary, _, _ = audit.controls(tier, trace)
      action = role if standard else "replay"
      root = (directory if standard else directory / role) / "jobs" / action
      state = load(root / "result.json")
      totals = state["stats"]
      require(
        state["finished_at"]
        and state["n_total_trials"] == totals["n_completed_trials"] == len(events)
        and not any(
          totals.get(k)
          for k in ("n_running_trials", "n_pending_trials", "n_errored_trials", "n_cancelled_trials", "n_retries")
        ),
        "Unsuccessful job",
      )
      require(state["id"] not in jobs_seen, "Duplicate job")
      jobs_seen.add(state["id"])
      paths = sorted(root.glob("*/result.json"))
      if signed[name]["certified"]:
        values = {}
        for p in paths:
          k, item = enriched.single(p.parent, role, boundary, events)
          values[k] = dict(
            status=item["status"], digest=item["decision"], quality=item["quality"], rewards=item["rewards"]
          )
      else:
        values = audit.job(root, action, boundary)["results"]
      require(len(paths) == len(values) and values.keys() == events.keys(), "Incomplete batch")
      labels = {}
      for p in paths:
        result = load(p)
        key = result["task_name"].split("/")[-1]
        identifier = result["id"]
        require(
          key not in labels
          and identifier
          and identifier not in ids
          and events[key][role]["decision"] == values[key]["digest"],
          "Wrong trial identity",
        )
        ids.add(identifier)
        labels[key] = identifier
        counts[role + "/" + values[key]["status"]] += 1
      outcomes[role] = dict(
        job=state["id"], opened=state["started_at"], finished=state["finished_at"], ids=labels, verified=values
      )
    summaries[name] = outcomes
  require(len(ids) == len(study["records"]) * len(jobs.ROLES), "Incomplete isolated adjudication")
  result = dict(
    format="texsys.portfolio.harbor/1",
    actions=expected,
    versions=VERSIONS,
    roles=list(jobs.ROLES),
    jobs=len(jobs_seen),
    trials=len(ids),
    counts=dict(counts),
    groups=summaries,
    errors=0,
  )
  out = base / "harbor.json"
  if out.exists():
    require(load(out) == result, "Audit drift")
  else:
    put(out, result)
  print(file_digest(out), len(ids), result["counts"])


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("root", type=Path)
  p.add_argument("--audit")
  a = p.parse_args()
  if a.audit:
    validate(a.home.resolve(), a.root.resolve(), a.audit)
  else:
    prepare(a.home.resolve(), a.root.resolve())
