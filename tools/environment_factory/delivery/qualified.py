"""Shared, file-only delivery for laboratory evaluators. The installed entry point selects trusted Python callables."""

from __future__ import annotations

from argparse import ArgumentParser
from fractions import Fraction
import json
import os
from pathlib import Path
import stat

from texsys.environments.contracts import require, Outside, implementation
from texsys.environments.verify import need, Rejected
from texsys.evidence import canonical_json_digest as fingerprint, file_digest, write_json
from texsys.strict_json import load, loads

BUDGET = dict(bytes=262144, cpu=2, wall_s=600, memory_mb=1024)
VERSION = "texsys.qualified/1"


def bind(recipe, source, kernel):
  require(
    type(source) is dict
    and set(source) == {"origin", "seal", "extractor", "evidence", "facts"}
    and all(type(s) is str and s for s in source.values())
    and source["origin"] == "urn:" + source["seal"]
    and fingerprint(recipe["observed"]) == source["facts"],
    "evidence binding",
  )
  kernel.validate(recipe)
  runtime = fingerprint(
    dict(core=implementation(), transport=file_digest(Path(__file__)), kernel=file_digest(Path(kernel.__file__)))
  )
  body = dict(format=VERSION, source=source, recipe=recipe, variant=recipe["family"], runtime=runtime, budget=BUDGET)
  return dict(body, digest=fingerprint(body))


def judge(profile, kernel, raw):
  report = dict(
    format="texsys.environment.score/1",
    contract=profile.get("digest") if type(profile) is dict else None,
    candidate=None,
    metrics={},
    quality=None,
    checks=[],
    product_release=False,
    issue=None,
    reward=0,
  )
  try:
    current = bind(profile["recipe"], profile["source"], kernel)
    require(fingerprint(profile) == fingerprint(current), "contract drift")
    require(raw is not None and raw.strip(), "no submission")
    need(len(raw) <= BUDGET["bytes"], "size budget")
    obj = loads(raw.decode("utf-8"))
    if type(obj) is not dict:
      raise ValueError("Expected one object")
    report["candidate"] = fingerprint(obj)
    need(set(obj) <= {"plan"}, "unexpected declaration")
    require(obj.get("plan") is not None, "missing plan")
    checks, quality = kernel.assess(profile["recipe"], obj["plan"])
    if not checks or any(c["status"] not in {"pass", "fail"} for c in checks):
      raise ValueError("Incomplete observations")
    good = all(c["status"] == "pass" for c in checks)
    if good != (quality is not None):
      raise ValueError("quality eligibility drift")
    if quality is not None:
      if quality["direction"] != "min" or type(quality["value"]) is not int or quality["value"] < 1:
        raise ValueError("Invalid objective")
      report.update(quality=quality, metrics={quality["metric"]: quality["value"]})
    report.update(status="pass" if good else "fail", reward=int(good), checks=checks)
  except Outside as exc:
    report.update(status="indeterminate", issue=str(exc)[:160])
  except Rejected as exc:
    report.update(status="fail", issue=str(exc)[:160])
  except (
    TypeError,
    ValueError,
    KeyError,
    AttributeError,
    IndexError,
    OverflowError,
    RecursionError,
    OSError,
    ZeroDivisionError,
  ) as exc:
    report.update(status="error", issue=str(exc)[:160])
  return dict(report, digest=fingerprint(report))


def certificate(profile, proof, module):
  data = dict(
    format="texsys.attained/1", contract=profile["digest"], method=file_digest(Path(module.__file__)), proof=proof
  )
  return dict(data, digest=fingerprint(data))


def earned(profile, hard, cert, module):
  body = {k: v for k, v in hard.items() if k not in {"digest", "issues"}}
  if not (
    fingerprint(body) == hard["digest"]
    and hard["contract"] == profile["digest"]
    and hard["product_release"] is False
    and hard["status"] in {"pass", "fail", "error", "indeterminate"}
    and type(hard["reward"]) is int
    and hard["reward"] == int(hard["status"] == "pass")
    and fingerprint(cert) == fingerprint(certificate(profile, cert["proof"], module))
  ):
    raise ValueError("Contract, hard score or certificate changed")
  lower = module.prove(profile["recipe"], cert["proof"])
  if type(lower) is not int or lower < 1:
    raise ValueError("Unproved objective")
  n = None
  q = None
  if hard["reward"]:
    n = hard["quality"]["value"]
    if (
      type(n) is not int
      or n < lower
      or hard["quality"]["direction"] != "min"
      or not hard["checks"]
      or any(t["status"] != "pass" for t in hard["checks"])
    ):
      raise ValueError("Inconsistent qualified score")
    q = Fraction(lower, n)
  elif hard["quality"] is not None:
    raise ValueError("Unqualified objective")
  channels = dict(reward=hard["reward"], efficiency=float(q or 0), at_bound=int(n == lower))
  state = dict(
    format="texsys.efficiency/1",
    contract=profile["digest"],
    decision=hard["digest"],
    certificate=cert["digest"],
    status=hard["status"],
    quality_available=q is not None,
    bound=lower,
    value=n,
    gap=n - lower if n is not None else None,
    exact_ratio=[q.numerator, q.denominator] if q else None,
    rewards=channels,
  )
  return dict(state, digest=fingerprint(state))


def candidate(path):
  try:
    first = path.lstat()
    if not stat.S_ISREG(first.st_mode) or first.st_nlink != 1:
      return None
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
      before = os.fstat(stream.fileno())
      if not os.path.samestat(first, before) or before.st_nlink != 1:
        return None
      raw = stream.read(BUDGET["bytes"] + 1)
      after = os.fstat(stream.fileno())
      if after.st_nlink != 1 or (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        return None
      return raw
  except FileNotFoundError:
    return None
  except OSError:
    return b"!"


def main(kernel, proof=None):
  home = Path(__file__).resolve().parent
  p = ArgumentParser(description=__doc__)
  p.add_argument("--candidate", type=Path, default=Path("/work/out/design.json"))
  p.add_argument("--logs", type=Path)
  args = p.parse_args()
  profile = load(home / "contract.json")
  hard = judge(profile, kernel, candidate(args.candidate))
  bad = [e for e in hard["checks"] if e["status"] != "pass"]
  merit = earned(profile, hard, load(home / "certificate.json"), proof) if proof is not None else None
  if args.logs:
    target = args.logs
    target.mkdir(parents=True, exist_ok=True)
    write_json(target / "checks.json", dict(hard, issues=bad))
    if merit is not None:
      write_json(target / "efficiency.json", merit)
      write_json(target / "reward.json", merit["rewards"])
    else:
      (target / "reward.txt").write_text(str(hard["reward"]) + "\n")
  public = {k: hard[k] for k in ("status", "reward", "quality", "metrics", "issue", "digest")}
  print(json.dumps(dict(public, issues=bad[:6], rejected_observations=len(bad)), sort_keys=True))
