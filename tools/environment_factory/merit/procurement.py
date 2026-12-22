"""Decisions about optional stock, kept explicit and separate from the observed equipment inventory."""

from __future__ import annotations
from copy import deepcopy
from pathlib import Path
from assessment import evaluate as standard, bind as core, runtime
from criteria import ratings
from texsys.environments.contracts import require, Outside, count
from texsys.evidence import canonical_json_digest as fingerprint, file_digest
from texsys.strict_json import loads

FILES = ("procurement.py",)


def incremental(r):
  f = r["observed"]
  original = r["study"]
  require(r["family"] == "procure" and r["field"] == "capacity", "not a procurement decision")
  k = original["each_spare_limit"]
  require(count(k, 8), "purchase range")
  capacities = sorted(set(ratings(f)))
  return [dict(count=k, va=v) for v in capacities]


def underlying(r):
  old = deepcopy(r)
  del old["study"]["each_spare_limit"]
  old["family"] = "reserve"
  return old


def expanded(r):
  data = underlying(r)
  data["observed"]["ups"].extend(incremental(r))
  return data


def translate(r, source):
  base = core(underlying(r), source)
  new = expanded(r)
  # Derived scenario availability does not overwrite the original observed nameplate schedule.
  derived = dict(
    source,
    facts=fingerprint(new["observed"]),
    evidence=fingerprint(dict(raw=source["evidence"], options=incremental(r))),
  )
  return base, core(new, derived)


def bind(r, source):
  base, scenario = translate(r, source)
  identity = fingerprint(dict(engine=runtime(), module=file_digest(Path(__file__))))
  info = dict(
    format="texsys.capacity.stock/1",
    source=source,
    variant=r["family"],
    recipe=r,
    base=base["digest"],
    expanded=scenario["digest"],
    budget=base["budget"],
    runtime=identity,
  )
  return dict(info, digest=fingerprint(info))


def charge(r, plan):
  full = ratings(expanded(r)["observed"])
  offset = len(ratings(r["observed"]))
  additions = [capacity for i, capacity in enumerate(full) if i >= offset and any(plan[i])]
  return dict(new_va=sum(additions), new_units=len(additions))


def evaluate(profile, raw):
  try:
    r = profile["recipe"]
    source = profile["source"]
    require(fingerprint(profile) == fingerprint(bind(r, source)), "procurement contract drift")
    _, scenario = translate(r, source)
    verdict = standard(scenario, raw)
    verdict["contract"] = profile["digest"]
    if verdict["reward"]:
      fees = charge(r, loads(raw.decode("utf-8"))["plan"])
      verdict["metrics"].update(fees)
      verdict["quality"] = dict(metric="new_va", unit="VA", direction="min", value=fees["new_va"])
    verdict.pop("digest")
  except (KeyError, TypeError, ValueError, OverflowError, RuntimeError, IndexError, AttributeError, OSError) as exc:
    verdict = dict(
      format="texsys.environment.score/1",
      contract=profile.get("digest") if isinstance(profile, dict) else None,
      candidate=None,
      metrics={},
      quality=None,
      checks=[],
      product_release=False,
      issue=str(exc)[:150],
      reward=0,
      status="indeterminate" if isinstance(exc, Outside) else "error",
    )
  return dict(verdict, digest=fingerprint(verdict))
