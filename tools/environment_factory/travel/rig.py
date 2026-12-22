"""Compile an arbitrary directory of measured load-displacement loops into lever test-stand challenges."""

from __future__ import annotations
from pathlib import Path
import sys

HOME = Path(__file__).resolve().parent
sys.path.insert(0, str(HOME))
from travel_paths import lib, source_batch, partition, check, require, fingerprint, digest  # noqa: E402
from texsys.strict_json import loads  # noqa: E402
import lever as kernel  # noqa: E402
import lever_proof as proof  # noqa: E402
import instrument_read as reader  # noqa: E402
import stroke  # noqa: E402

SCOPE = dict(
  project="stroke-rig",
  version="14.0.0",
  title="Dimension a measurement stand against recorded force and travel",
  family="lever",
)


def dependencies():
  paths = [HOME / f for f in ("travel_paths.py", "instrument_read.py", "stroke.py")]
  paths += [HOME.parent / "time_series" / f for f in ("series_paths.py", "pyproject.toml", "uv.lock")]
  paths += [Path(source_batch.__file__), Path(partition.__file__)]
  return dict(core=lib.dossier.freeze(), parts={str(p.relative_to(lib.ROOT)): lib.file_sha(p) for p in paths})


def extract(path, meta):
  require(not path.is_symlink() and 0 < path.stat().st_size <= reader.LENGTH, "force_input_budget")
  data = path.read_bytes()
  check(digest(data) == meta["seal"], "Changed force data")
  run = reader.read(data)
  result = dict(series=run.trace)
  try:
    loop = stroke.convert(run)
    result["loop"] = loop.meta
    observed = stroke.supports(loop)
    result["supports"] = fingerprint(observed)
  except lib.Outside as exc:
    return dict(result, blocker=str(exc)), []
  return result, [(run.trace["raw_pairs"], dict(observed=observed, series=run.trace, trace=loop.meta))]


def recipe(observed):
  return dict(field="instrument", family=SCOPE["family"], study=kernel.STUDY, observed=observed)


def observe(raw):
  item = loads(raw.decode())
  body = item["body"]
  check(item["format"] == source_batch.FORMAT and item["member"] == body["series"]["raw_pairs"], "Invalid measurement")
  facts = body["observed"]
  kernel.validate(recipe(facts))
  audit = dict(series=body["series"], loop=body["trace"], supports=fingerprint(facts))
  check(item["dependency"] == fingerprint(audit), "Unbound support reduction")
  return facts, dict(
    source=digest(raw),
    facts=fingerprint(facts),
    measurement=item["source"],
    series=item["member"],
    method=item["engine"],
    loop=body["trace"]["series"],
    evidence=item["dependency"],
  )


def solve(r):
  ticket, witness = proof.solve(r)
  require(ticket, "infeasible_lab_catalogue")
  options, _, single = proof.feasible(r)
  require(options[0][0] < options[-1][0], "no_quality_tradeoff")
  tests = dict(reference=witness, alternative=dict(plan=list(options[-1][1:])))
  for idx, row in single:
    tests["omit_" + kernel.RULES[idx]] = dict(plan=list(row[1:]))
  count = sum(1 for _ in proof.domain(r["study"]))
  return (
    dict(
      domain=count,
      feasible=len(options),
      optimal=ticket["optimal"],
      value=options[0][0],
      least_efficient=options[-1][0],
      witnesses=[kernel.RULES[i] for i, _ in single],
    ),
    ticket,
    tests,
  )


def equivalence(rule, measurement, certificate):
  # Identical masks under this fixed catalogue imply identical admission and quality for every candidate.
  return fingerprint(dict(study=rule["study"], masks=certificate["masks"]))


def judge(profile, certificate, candidate):
  hard = lib.qualified.judge(profile, kernel, None if candidate is None else lib.encode(candidate))
  value = proof.calculate(profile["recipe"], candidate)
  check(
    hard["reward"] == int(value is not None) and (hard["quality"]["value"] if hard["quality"] else None) == value,
    "Unreconciled fixture decision",
  )
  return hard, lib.qualified.earned(profile, hard, certificate, proof)


def packet(code, r, lineage, ticket, answers):
  profile = lib.qualified.bind(r, lineage, kernel)
  certificate = lib.qualified.certificate(profile, ticket, proof)
  initial = dict(plan=[32, 32, 0, 0, 0])
  plan = answers["reference"]["plan"]
  choices = dict(
    **answers,
    initial=initial,
    absent=None,
    missing={},
    invalid=[],
    short=dict(plan=plan[:-1]),
    boolean=dict(plan=plan[:2] + [True] + plan[3:]),
    fraction=dict(plan=[float(plan[0])] + plan[1:]),
    negative=dict(plan=plan[:2] + [-1] + plan[3:]),
    invalid_arm=dict(plan=[0] + plan[1:]),
    large=dict(plan=plan[:-1] + [3]),
    claim=dict(plan=plan, quality=1, status="pass"),
    compound=dict(plan=[False] * 5, force=0),
  )
  controls = {}
  grades = {}
  for key, proposal in choices.items():
    hard, merit = judge(profile, certificate, proposal)
    expected = (
      "pass"
      if key in {"reference", "alternative"}
      else "indeterminate"
      if key in {"absent", "missing"}
      else "error"
      if key == "invalid"
      else "fail"
    )
    check(
      hard["status"] == expected and merit["rewards"]["at_bound"] == int(key == "reference"),
      "Unexpected fixture control",
    )
    if key.startswith("omit_"):
      check([x["rule"] for x in hard["checks"] if x["status"] == "fail"] == [key[5:]], "Single-condition witness drift")
    controls[key] = {k: hard[k] for k in ("candidate", "digest", "status", "reward", "metrics")}
    grades[key] = merit
  return dict(
    name=code.lower() + "-lever",
    profile=profile,
    record=lib.delivery.record(profile, "keyboard", code, "Recorded switch test stand " + code, initial),
    certificate=certificate,
    choices=choices,
    controls=controls,
    grades=grades,
  )


def prompt(record):
  return """Design a quasistatic test stand for one measured switch or spring cycle.
Return plan = [a,b,i,j,k]. Choose both actual lever arm lengths a and b from
study.arms_mm. Choose zero-based indices into study.heads, stages, readout.
Heads are [range in mgf, stiffness K in mgf/um, force error U in mgf, fee].
Stages are [travel in um, thrust in mN, storage in uJ, loss in uJ, fee].
Readouts are [pitch p in um, fee]. mgf denotes milligram-force. The exact
conversion g from mgf to mN is study.mn_factor[0] / study.mn_factor[1].
All limits and prices are exercise assumptions. Use exact inequalities.

An ideal rigid lever of ratio r = a/b drives a probe. At probe travel x and
load F, head load is F/r and carriage travel is r*x + F/(r*K). The observed
support lists preserve all constraints below over the sampled cycle.
Enforce every condition, including recovery.
1. a+b <= max_span_mm and b*1000 >= min_arm_per_stroke * observed.travel_um.
2. P = observed.peak_mgf * load_percent / (100*r). P must not exceed head
range and g*P must not exceed stage thrust.
3. U*r <= force_error_mgf and (p/2+U/K)/r <= position_error_um.
4. For every [x,F] in observed.stroke, carriage travel <= stage travel.
5. Every [w,q] in observed.energy records twice the cumulative integral of
F dx in mgf*um and the local squared load. Count head spring energy too.
Require g*(w+q/(K*r*r))/2000 <= stage storage for each pair, and
g*observed.loss_2/2000 <= stage loss for the complete cycle.
6. Every [dx,drop] in observed.separation bounds a force drop across two
positions on the same branch at least observed.gap_um apart. Require
r*dx-drop/(r*K) >= p+2*U/K for every pair.

Minimize lever_fee*(a+b) plus the three selected fees. Unqualified designs
earn no quality credit. Friction, actuator dynamics, unsampled peaks and
electrical contact behavior are outside this finite measurement exercise."""


if __name__ == "__main__":
  raise SystemExit(source_batch.cli(sys.modules[__name__]))
