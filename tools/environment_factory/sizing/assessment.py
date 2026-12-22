"""Strict, offline arithmetic verifier. Contracts are distributed in a sealed, separate Harbor environment."""

from __future__ import annotations
import os
from pathlib import Path
import stat

from criteria import compile_recipe
from texsys.environments.contracts import require, Outside, implementation
from texsys.environments.verify import need, Rejected
from texsys.evidence import canonical_json_digest as fingerprint, file_digest
from texsys.strict_json import loads

FORMAT = "texsys.capacity.decision/1"
BUDGET = dict(bytes=262144, cpu=2, wall_s=600, memory_mb=1024)
FILES = ("assessment.py", "criteria.py", "linear.py", "grade.py")


def runtime():
  return fingerprint(dict(engine=implementation(), code={n: file_digest(Path(__file__).with_name(n)) for n in FILES}))


def bind(recipe, source):
  require(
    type(source) is dict
    and set(source) == {"origin", "seal", "extractor", "evidence", "facts"}
    and all(type(x) is str and x for x in source.values())
    and source["facts"] == fingerprint(recipe["observed"])
    and source["origin"] == "urn:" + source["seal"],
    "missing facts or references",
  )
  model = compile_recipe(recipe)
  data = dict(
    format=FORMAT,
    source=source,
    variant=recipe["family"],
    recipe=recipe,
    program=model.signature(),
    budget=BUDGET,
    runtime=runtime(),
  )
  return dict(data, digest=fingerprint(data))


def current(profile):
  require(type(profile) is dict, "invalid contract")
  expected = bind(profile["recipe"], profile["source"])
  require(fingerprint(profile) == fingerprint(expected), "contract drift")
  return compile_recipe(profile["recipe"])


def evaluate(profile, raw):
  report = dict(
    format="texsys.environment.score/1",
    contract=profile.get("digest") if isinstance(profile, dict) else None,
    candidate=None,
    metrics={},
    quality=None,
    checks=[],
    product_release=False,
    issue=None,
    reward=0,
  )
  try:
    model = current(profile)
    if raw is None or not raw.strip():
      raise Outside("no submission")
    need(len(raw) <= BUDGET["bytes"], "size budget")
    doc = loads(raw.decode("utf-8"))
    if type(doc) is not dict:
      raise ValueError("expected object")
    report["candidate"] = fingerprint(doc)
    need(set(doc) <= {"plan"}, "unexpected declaration")
    if doc.get("plan") is None:
      raise Outside("missing plan")
    observations, quality = model.check(doc["plan"])
    report["checks"] = observations
    if quality:
      report.update(status="pass", quality=quality, reward=1, metrics={quality["metric"]: quality["value"]})
    else:
      report["status"] = "fail"
  except Outside as exc:
    report.update(status="indeterminate", issue=str(exc)[:160])
  except Rejected as exc:
    report.update(status="fail", issue=str(exc)[:160])
  except (AttributeError, TypeError, ValueError, KeyError, IndexError, OverflowError, RecursionError, OSError) as exc:
    report.update(status="error", issue=str(exc)[:160])
  report["digest"] = fingerprint(report)
  return report


def from_file(profile, path):
  try:
    prior = path.lstat()
    if not stat.S_ISREG(prior.st_mode) or prior.st_nlink != 1:
      return evaluate(profile, None)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
      before = os.fstat(f.fileno())
      if not os.path.samestat(prior, before) or before.st_nlink != 1:
        return evaluate(profile, None)
      raw = f.read(BUDGET["bytes"] + 1)
      after = os.fstat(f.fileno())
      if before.st_mtime_ns != after.st_mtime_ns or before.st_size != after.st_size or after.st_nlink != 1:
        return evaluate(profile, None)
    return evaluate(profile, raw)
  except FileNotFoundError:
    return evaluate(profile, None)
  except OSError:
    return evaluate(profile, b"!")
