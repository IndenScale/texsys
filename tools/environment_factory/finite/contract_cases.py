"""Bind independently evaluated positive, negative and absent cases to one deliverable."""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "time_series"))
import series_paths as lib  # noqa:E402

STRUCTURAL = {"absent": "indeterminate", "missing": "indeterminate", "invalid": "error"}
ACCEPTED = {"reference", "conservation", "alternative"}


class Evaluated:
  def __init__(self, scope, source, implementation, public, verifier):
    self.SCOPE = scope
    self.__file__ = source
    self.rules = implementation
    self.kernel = public
    self.proof = verifier

  def solve(self, rule):
    return self.rules.solve(rule)

  def equivalence(self, rule, metrics, ticket):
    return self.rules.equivalence(rule, metrics, ticket)

  def judge(self, profile, certificate, candidate):
    data = None if candidate is None else lib.encode(candidate)
    report = lib.qualified.judge(profile, self.kernel, data)
    cost = self.proof.calculate(profile["recipe"], candidate)
    quality = report["quality"]
    lib.check(
      report["reward"] == int(cost is not None) and (quality["value"] if quality else None) == cost,
      "Candidate rescore disagrees",
    )
    return report, lib.qualified.earned(profile, report, certificate, self.proof)

  def packet(self, code, rule, lineage, ticket, answers):
    lib.check(answers.keys() >= (set(STRUCTURAL) | ACCEPTED | {"initial", "claim"}), "Incomplete controls")
    profile = lib.qualified.bind(rule, lineage, self.kernel)
    cert = lib.qualified.certificate(profile, ticket, self.proof)
    controls = {}
    grades = {}
    for name, design in answers.items():
      report, merit = self.judge(profile, cert, design)
      expected = "pass" if name in ACCEPTED else STRUCTURAL.get(name, "fail")
      lib.check(
        report["status"] == expected
        and merit["rewards"]["at_bound"] == int(name in {"reference", "conservation"})
        and merit["quality_available"] == (expected == "pass"),
        "Control " + name + " failed",
      )
      controls[name] = {k: report[k] for k in ("candidate", "digest", "status", "metrics", "reward")}
      grades[name] = merit
    title = self.SCOPE["title"] + " " + code
    return dict(
      name=code.lower() + "-" + self.SCOPE["project"],
      profile=profile,
      record=lib.delivery.record(profile, rule["field"], code, title, answers["initial"]),
      certificate=cert,
      choices=answers,
      controls=controls,
      grades=grades,
    )
