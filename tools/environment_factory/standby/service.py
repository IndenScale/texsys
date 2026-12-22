"""Compile unannotated project folders into service-bank designs with individual connections and one-bank transfers."""

from __future__ import annotations

from pathlib import Path
import sys

HOME = Path(__file__).resolve().parent
sys.path.insert(0, str(HOME))
import bank_design as design  # noqa:E402
from bank_design import lib, kernel, proof, recipe, solve, equivalence  # noqa:E402,F401
from texsys.strict_json import loads  # noqa:E402
import material_sets as lots  # noqa:E402
import source_batch as raw  # noqa:E402
import read_schedule  # noqa:E402
import partition  # noqa:E402

check = lib.check
SCOPE = dict(
  project="balanced-changeover",
  version="16.0.0",
  title="Three-bank service allocation under an outage",
  family="changeover",
)
extract_set = read_schedule.extract


def dependencies():
  paths = [HOME / f for f in ("nameplates.py", "read_schedule.py", "bank_design.py")]
  paths.extend(HOME.parent / "sizing" / f for f in ("linear.py", "optimizer.py"))
  paths.extend(HOME.parent / "time_series" / f for f in ("pyproject.toml", "uv.lock", "series_paths.py"))
  paths.extend(Path(b.__file__) for b in (raw, lots, partition))
  return dict(core=lib.dossier.freeze(), support={p.relative_to(lib.ROOT).as_posix(): lib.file_sha(p) for p in paths})


def observe(data):
  projection = loads(data.decode())
  body = projection["body"]
  trace = body["trace"]
  observed = body["observed"]
  kernel.validate(recipe(observed))
  check(
    projection["format"] == raw.FORMAT
    and projection["member"] == projection["dependency"] == lib.fingerprint(trace)
    and trace["facts"] == lib.fingerprint(observed)
    and observed["boundary"] == trace["boundary"]
    and trace["page"] in trace["members"],
    "Detached schedule",
  )
  return observed, dict(
    source=lib.digest(data),
    facts=trace["facts"],
    dossier=projection["source"],
    evidence=projection["member"],
    projection=projection["engine"],
    members=trace["members"],
  )


def judge(profile, certificate, proposal):
  hard = lib.qualified.judge(profile, kernel, None if proposal is None else lib.encode(proposal))
  reference = proof.calculate(profile["recipe"], proposal)
  check(
    hard["reward"] == int(reference is not None)
    and (hard["quality"]["value"] if hard["quality"] else None) == reference,
    "Disagreement between direct outage replay and aggregate arithmetic",
  )
  return hard, lib.qualified.earned(profile, hard, certificate, proof)


def choices_for(r, answers, initial):
  ref = answers["reference"]["plan"]

  def change(value):
    return dict(plan=[[value] + ref[0][1:], *ref[1:]])

  # Keep primary assignments intact while pointing each class to the same next bank.
  # This is a deterministic, load-blind alternative. Let the evaluator decide its status.
  concentrated = []
  rotated = []
  for row in ref:
    a, b, c, d, e, f = row
    concentrated.append([a + b, 0, 0, c + d, e + f, 0])
    permuted = {((p + 1) % 3, (b + 1) % 3): amount for (p, b), amount in zip(kernel.ROUTES, row, strict=True)}
    rotated.append([permuted[pair] for pair in kernel.ROUTES])
  result = dict(
    **answers,
    initial=initial,
    absent=None,
    missing={},
    invalid=[],
    short=dict(plan=ref[:-1]),
    wrong_width=dict(plan=[ref[0][1:], *ref[1:]]),
    negative=change(-1),
    fraction=change(float(ref[0][0])),
    boolean=change(True),
    claim=dict(plan=ref, status="pass"),
    excess=change(r["observed"]["tiers"][0][0] + 1),
    compound=dict(plan=[[-1]], reward=1),
    relabel=dict(plan=rotated),
    cyclic=dict(plan=concentrated),
  )
  return result


def packet(code, rule, source, ticket, answers):
  profile = lib.qualified.bind(rule, source, kernel)
  cert = lib.qualified.certificate(profile, ticket, proof)
  initial = dict(plan=[[n, 0, 0, 0, 0, 0] for n, _ in rule["observed"]["tiers"]])
  choices = choices_for(rule, answers, initial)
  controls = {}
  grades = {}
  expected = {
    "reference": "pass",
    "alternative": "pass",
    "relabel": "pass",
    "absent": "indeterminate",
    "missing": "indeterminate",
    "invalid": "error",
  }
  matrix = design.layout(rule)
  for name, proposal in choices.items():
    hard, grade = judge(profile, cert, proposal)
    if name != "cyclic":
      check(hard["status"] == expected.get(name, "fail"), "Control drift: " + name)
    if name in ("cyclic", "reference", "alternative", "relabel", "initial"):
      rows, value = matrix.check(proposal["plan"])
      check(
        value == hard["quality"] and all(row["status"] == "pass" for row in rows) == bool(hard["reward"]),
        "Integer model disagreement",
      )
    if name in ("reference", "alternative", "relabel"):
      check(grade["rewards"]["at_bound"] == int(name != "alternative"), "Quality ordering")
    controls[name] = {k: hard[k] for k in ("candidate", "digest", "status", "reward", "metrics")}
    grades[name] = grade
  return dict(
    name=code.lower() + "-transfer",
    profile=profile,
    record=lib.delivery.record(profile, "aidc", code, "Resilient service banks " + code, initial),
    certificate=cert,
    choices=choices,
    controls=controls,
    grades=grades,
  )


def prompt(record):
  return """Design a three-bank support system for the nameplate inventory in observed.tiers.
Each tier is [number of units, kW per unit]. For thermal_input, the three banks
supply equivalent rated fuel energy input in kWth. For electrical_output they
are independent test sinks receiving a generator's full stated electrical
output in kWe. Do not convert between these quantities. This off-site study
uses simultaneous nameplate duties and ideal switching with no losses. It
does not operate a real plant or rely on its advertised backup capacity.

Each unit needs exactly two distinct connections, one primary and one alternate.
Return plan as one row per tier in the given order. Each row has six nonnegative
integers. They count the units assigned respectively to ordered pairs of banks
[0,1],[0,2],[1,0],[1,2],[2,0],[2,1] as in study.pairs. Let N be the total number
of units and T the sum of all unit ratings. On each bank install at most ceil(N/3)
primary and at most ceil(2*N/3) TOTAL connections (primary plus alternate).
Every unit runs on its primary normally. Each bank may then handle at most 40%
of T. Check each single bank outage separately with the same fixed wiring.
Only units whose primary failed transfer to their own alternate. Live banks
may each handle at most 60% of T in those cases. All limits are exact.

Minimize the COMMON bank rating, the maximum kW carried by any bank in any of
the four states. Quality is measured only after all constraints pass. Tests do
not cover hydraulic losses, voltage, physical switching, or permit compliance."""


if __name__ == "__main__":
  raise SystemExit(lots.cli(sys.modules[__name__]))
