"""Paired visible submissions for a sealed collection with separate hard and quality channels."""

from __future__ import annotations
from collections import Counter
from pathlib import Path
import shutil

import visible_model as runner
import scored_runs as ledgers
import enriched
import review_metrics
from publish import inventory, fingerprint, file_digest, load, require

MODEL = "Qwen4-35B-A3B-oQ8e"
SLOTS = ("direct", "program")
CONTROL = ("direct", "program", "constant")


def settings(proof):
  return dict(
    format="texsys.quality.paired/1",
    model=MODEL,
    temperature=0,
    max_tokens=3072,
    max_turns=3,
    scripts=runner.code_pins(proof),
    image=runner.program.runtime(),
    methods={Path(mod.__file__).name: file_digest(Path(mod.__file__)) for mod in (enriched, ledgers, review_metrics)},
    sampler=file_digest(Path(__file__)),
    engine=enriched.engine(),
  )


def register(tier):
  index = load(tier / "qa.json")["results"]
  bindings = {}
  for task in sorted((tier / "tasks").iterdir()):
    _, _, link = runner.binding(task)
    item = index[task.name]
    profile = load(task / "tests/contract.json")
    require(
      profile == load(task / "environment/public/contract.json") and profile["digest"] == item["contract"],
      "Unlinked exercise",
    )
    bindings[task.name] = dict(**link, contract=item["contract"])
  require(
    bindings.keys() == index.keys() and len({m["observation"] for m in bindings.values()}) == len(bindings),
    "Duplicate blind input",
  )
  return dict(tree=fingerprint(inventory(tier)), manifest=file_digest(tier / "dataset.toml"), bindings=bindings)


def verified(tier, path, version, registry):
  require(register(tier) == registry, "Altered model observation")
  raw = load(path / "run.json", max_bytes=64 * 1024**2)
  require(
    not raw["reverse"]
    and all(raw[k] == version[k] for k in ("model", "temperature", "max_tokens", "max_turns", "scripts", "image"))
    and raw["manifest"] == registry["manifest"],
    "Changed generation budget",
  )
  require(
    raw["results"].keys() == set(SLOTS)
    and all(rows.keys() == registry["bindings"].keys() for rows in raw["results"].values()),
    "Missing paired results",
  )
  return raw["results"]


def execute(tier, path, version, registry, proof):
  require(settings(proof) == version and register(tier) == registry, "Changed inference policy")
  if not path.exists():
    runner.run(tier, path, version["model"], proof)
  traces = verified(tier, path, version, registry)
  for k, group in traces.items():
    print(path.name, k, dict(Counter(x["reward"] for x in group.values())), file_digest(path / "run.json"), flush=True)


def action(record, word, entry, task, path, row, role, packet, judge):
  require(
    not row.get("interruption")
    and row["task"] == task.name
    and all(row[k] == entry[k] for k in ("observation", "source_record", "source_instruction")),
    "Changed model input",
  )
  policy = runner.base.PROTOCOL if role == "direct" else runner.program.POLICY
  chain = runner.active.prompt_chain(MODEL, policy, record, word, path, row)
  require(1 <= len(chain) <= 3 and not any(t["reward"] for t in chain[:-1]), "Invalid model budget")
  for turn in row["turns"]:
    if turn["status"] == "protocol":
      continue
    target = path / task.name / str(turn["index"])
    feedback = load(target / "authoritative.json")
    require(
      feedback["digest"] == load(target / "checks.json")["digest"]
      and runner.active.normalize_feedback(feedback) == load(target / "feedback.json"),
      "Feedback mismatch",
    )
    if role == "program":
      tick = row["actions"][turn["index"] - 1]
      require(
        tick["design"] == turn["candidate"]
        and tick["raw"] == turn["response"]
        and tick["source"] == runner.base.digest(load(target / "program.json")["code"].encode()),
        "Program lineage",
      )
  selected, hard, grade, trace = ledgers.submission(judge, task, packet["profile"], packet["certificate"], row, path)
  trace.update(chain=runner.active.fingerprint(chain))
  return selected, hard, grade, trace


def analyze(source, root, run, version, registry, key, packets, judge, fixed, receipt):
  tier = root / "harbor" / key / "primary"
  shutil.copytree(source, tier)
  records = verified(tier, run, version, registry)
  stamp = file_digest(run / "run.json")
  parents = {
    k: dict(trace=stamp, observations=registry["tree"], program=version["scripts"], mode=k, model=version["model"])
    for k in SLOTS
  }
  parents["constant"] = receipt
  index = load(tier / "qa.json")["results"]
  require(packets.keys() == index.keys(), "Wrong task set")
  probes = []
  decisions = {k: {} for k in CONTROL}
  candidates = {k: {} for k in CONTROL}
  details = {}
  for name, packet in sorted(packets.items()):
    task = tier / "tasks" / name
    profile = packet["profile"]
    cert = packet["certificate"]
    require(
      profile == load(task / "tests/contract.json")
      and cert == load(task / "tests/certificate.json")
      and packet["record"] == load(task / "environment/public/record.json")
      and packet["controls"] == index[name]["controls"]
      and packet["choices"]["reference"] == load(task / "solution/design.json"),
      "Packet drift",
    )
    record, word, link = runner.binding(task)
    entry = registry["bindings"][name]
    require(all(entry[k] == value for k, value in link.items()), "Unknown observation")
    table = details[name] = {}
    for role, design in packet["choices"].items():
      hard, quality = judge(profile, cert, design)
      require(hard["digest"] == packet["controls"][role]["digest"] and quality == packet["grades"][role], "Changed QA")
      for side in (True, False):
        probes.append((task, side, role, enriched.payload(design, hard, quality)))
      if role in ("reference", "absent"):
        table["oracle" if role == "reference" else "nop"] = ledgers.tagged(hard, quality)
    strategies = fixed(profile["recipe"])
    require("constant" in strategies and strategies.keys().isdisjoint({"oracle", "nop", *SLOTS}), "Invalid control set")
    for role in [*strategies, *SLOTS]:
      if role in SLOTS:
        design, hard, grade, trace = action(
          record, word, entry, task, run / role, records[role][name], role, packet, judge
        )
      else:
        design = strategies[role]
        hard, grade = judge(profile, cert, design)
        trace = dict(choice=design)
      table[role] = dict(**ledgers.tagged(hard, grade), **trace)
      probes.append((task, False, role, enriched.payload(design, hard, grade)))
      if role in CONTROL:
        candidates[role][name] = design
        decisions[role][name] = hard
  replay = {
    k: enriched.prepare(root / "trials" / key / k / "trace", tier, k, candidates[k], decisions[k], parents[k])
    for k in CONTROL
  }
  require(
    file_digest(run / "run.json") == stamp and register(source) == register(tier) == registry,
    "Source changed during review",
  )
  return dict(dataset=registry["tree"], parents=parents, replays=replay, actions=details), probes


def results(table):
  return dict(summary=review_metrics.summary(table), paired=review_metrics.comparison(table, "direct", "program"))
