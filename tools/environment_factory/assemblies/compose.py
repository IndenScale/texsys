"""Compile a single anonymous site from its records, without a station registry or an answer file."""

from __future__ import annotations
from collections import Counter
from time import perf_counter

from association import PROFILE, assemble
from controls_window import battery, witness
from intake import encode, write
from issue import issue
from harbor_pack import source_cases
from optimize import solve
from publish import certify, require
from questions import public
from texsys.strict_json import load
import window
from window import fingerprint

STUDY = "texsys.association.scope/1"


def envelope(key, engine, facts, trace):
  return dict(origin="urn:" + key, seal=key, extractor=engine, facts=fingerprint(facts), evidence=fingerprint(trace))


def period_study(n, options):
  return dict(
    capacity=options["budget_mw"],
    windows=(options["periods"] * n + options["per_jobs"] - 1) // options["per_jobs"],
    unit="mW",
  )


def commission(folder, code, key, engine, relation, policy):
  if relation is None:
    return dict(status="indeterminate", reason="incomplete_relationship_inventory"), None
  facts, evidence = relation
  n = len(facts["weights"])
  write(folder / "matched.json", dict(observed=facts, evidence=evidence))
  if not 4 <= n <= policy["max_population"]:
    return dict(status="indeterminate", reason="commissioning_population"), None
  rule = period_study(n, policy)
  proof = witness(facts, rule)
  source = envelope(key, engine, facts, evidence)
  sealed = window.bind(facts, rule, source, proof)
  answer = solve(facts, rule)
  trace = dict(
    study=rule,
    lower=window.minimum(facts, rule),
    bound=max(len(proof), window.minimum(facts, rule)),
    total_mw=sum(facts["weights"]),
    jobs=n,
  )
  if answer["status"] != "pass":
    write(folder / "unissued.json", dict(contract=sealed, outcome=answer))
    return dict(trace, status=answer["status"], reason=answer["basis"]), None
  plan = answer["plan"]
  controls, challenges, alternative = battery(sealed, plan)
  design = dict(plan=plan)
  cost = window.evaluate(sealed, encode(design))["quality"]
  require(
    cost and cost["value"] == answer["windows"] and cost["lower"] <= answer["certified_lower"], "Impossible task bound"
  )
  if answer["optimal"]:
    require(cost["value"] == answer["certified_lower"], "Invalid proof from solver")
  initial = {"plan": [0] * n}
  item = public(sealed, initial, "Test subset " + code, code)
  job = [code.lower() + "-batch", sealed, item, design, controls]
  write(folder / "designs.json", dict(backup=alternative, solver=answer))
  write(folder / "adversarial.json", challenges)
  return dict(
    trace,
    status="pass",
    quality=cost,
    solver_lower=answer["certified_lower"],
    solver_optimal=answer["optimal"],
    controls=len(challenges),
    isolated=sorted(k for k in challenges if k.startswith("isolate_")),
  ), job


def part(folder, units, packet, engine):
  times = {}
  first = perf_counter()
  stats, pools, relation = assemble(units)
  signature = fingerprint(packet)
  code = "G" + signature[7:27].upper()
  times["extract_ms"] = round(1e3 * (perf_counter() - first), 4)
  raw = folder / "groups"
  rows = {}
  cases = []
  options = PROFILE["exercise"]
  require(len(pools) <= options["max_groups"], "Too many populations")
  start = perf_counter()
  for pool, proof in pools:
    case = code + "C" + fingerprint(proof)[7:15].upper()
    if case in rows:
      raise ValueError("Short ID collision")
    source = dict(label="Equipment group " + case, origin="urn:" + signature, seal=signature)
    trace = dict(source=signature, members=proof, scope="Explicit homogeneous inventory in this dossier")
    row = issue(raw / case, source, {"compute_pool": pool}, trace, engine)
    if row["stage"] == "quarantine":
      raise ValueError("Population controls disagree")
    rows[case] = {k: v for k, v in row.items() if not k.endswith("_ms")}
  semantic = fingerprint(rows)
  write(raw / "report.json", dict(format=STUDY, subjects=rows, selected="all", semantic_digest=semantic))
  probes = Counter()
  for job in source_cases(raw, semantic):
    name, profile, record, oracle, _ = job
    path = raw / record["code"] / profile["variant"]
    probes.update(certify(path, profile, oracle, record))
    cases.append(job)
  times["populations_ms"] = round(1e3 * (perf_counter() - start), 4)
  start = perf_counter()
  schedule, task = commission(folder / "physical", code, signature, engine, relation, options)
  if task:
    cases.append(task)
    probes.update(v["status"] for v in load(folder / "physical/adversarial.json").values())
  times["schedule_ms"] = round(1e3 * (perf_counter() - start), 4)
  index = {}
  for name, profile, record, design, controls in cases:
    require(name not in index and profile["digest"] == record["contract"], "Ambiguous task")
    index[name] = dict(contract=profile["digest"], family=record["kind"])
    write(folder / "jobs" / (name + ".json"), [name, profile, record, design, controls])
  decision = dict(
    format=STUDY,
    scope=code,
    packet=packet,
    seal=signature,
    engine=engine,
    stats=stats,
    populations={
      k: dict(stage=v["stage"], blockers=v["blockers"], variants=sorted(v["tasks"])) for k, v in rows.items()
    },
    schedule=schedule,
    eligible=bool(index),
    variants=len(index),
    index=index,
    controls=dict(probes),
  )
  write(folder / "summary.json", decision)
  return decision, times
