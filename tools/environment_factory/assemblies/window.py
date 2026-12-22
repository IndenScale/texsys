"""Constrained commissioning windows. No optimizer or source parser in the sealed judge."""

from __future__ import annotations
from collections import Counter
from pathlib import Path
import stat

from texsys.environments.contracts import Outside, count, require, implementation
from texsys.environments.verify import Rejected, need, nonnegative
from texsys.evidence import canonical_json_digest as fingerprint, file_digest
from texsys.strict_json import loads

FORMAT = "texsys.resources.windows/1"
BUDGET = dict(bytes=262144, cpu=2, wall_s=600, memory_mb=1024)


def minimum(f, policy):
  cap = policy["capacity"]
  weights = f["weights"]
  counts = Counter(r for used in f["exclusive"] for r in used)
  return max(max(counts.values()), (sum(weights) + cap - 1) // cap, sum(2 * v > cap for v in weights))


def recipe(facts, policy):
  require(isinstance(facts, dict) and set(facts) == {"weights", "exclusive"}, "observation schema")
  require(isinstance(policy, dict) and set(policy) == {"capacity", "windows", "unit"}, "study schema")
  require(
    policy["unit"] in ("mW", "operation") and count(policy["windows"], 1024) and count(policy["capacity"], 10**12),
    "study bounds",
  )
  weights, edges = facts["weights"], facts["exclusive"]
  require(
    isinstance(weights, list) and isinstance(edges, list) and 2 <= len(weights) == len(edges) <= 512,
    "joint cardinality",
  )
  require(all(count(w, 10**11) for w in weights), "positive work")
  require(
    all(
      isinstance(e, list) and 1 <= len(e) <= 32 and all(nonnegative(x, 4095) for x in e) and sorted(set(e)) == e
      for e in edges
    ),
    "resource sets",
  )
  return dict(field="windows", family="batch", observed=facts, study=policy)


def runtime():
  return fingerprint(dict(engine=implementation(), window=file_digest(Path(__file__))))


def clique_size(facts, policy, witness):
  require(
    isinstance(witness, list)
    and all(nonnegative(i, len(facts["weights"]) - 1) for i in witness)
    and witness == sorted(set(witness)),
    "invalid bound witness",
  )
  for j, b in enumerate(witness):
    for a in witness[:j]:
      require(
        facts["weights"][a] + facts["weights"][b] > policy["capacity"]
        or not set(facts["exclusive"][a]).isdisjoint(facts["exclusive"][b]),
        "inconsistent bound witness",
      )
  return len(witness)


def bind(facts, policy, source, witness=None):
  require(
    all(source.get(k) for k in ("origin", "seal", "extractor", "evidence", "facts"))
    and source["facts"] == fingerprint(facts),
    "unbound physical evidence",
  )
  data = dict(
    format=FORMAT, source=source, variant="batch", runtime=runtime(), budget=BUDGET, recipe=recipe(facts, policy)
  )
  data["witness"] = [] if witness is None else witness
  clique_size(facts, policy, data["witness"])
  return dict(data, digest=fingerprint(data))


def current(profile):
  r = profile["recipe"]
  expected = bind(r["observed"], r["study"], profile["source"], profile["witness"])
  require(fingerprint(expected) == fingerprint(profile), "study or runtime drift")
  return r


def inspect(f, o, plan, observe):
  n = len(f["weights"])
  need(isinstance(plan, list) and len(plan) == n, "exactly one window per job")
  need(all(nonnegative(k, o["windows"] - 1) for k in plan), "invalid window")
  totals, usage = Counter(), Counter()
  for k, w, resources in zip(plan, f["weights"], f["exclusive"], strict=True):
    totals[k] += w
    usage.update((k, r) for r in resources)
  for (k, r), v in sorted(usage.items()):
    observe("resource_exclusive", f"resource {r}", f"window {k}", v, 1, "job")
  for k, demand in sorted(totals.items()):
    observe("aggregate_budget", "all jobs", f"window {k}", demand, o["capacity"], o["unit"])
  return dict(jobs=n, windows=len(totals), peak=max(totals.values()), unit=o["unit"])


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

  def observe(rule, target, case, value, limit, unit):
    report["checks"].append(
      dict(
        rule=rule,
        target=target,
        case=case,
        value=value,
        op="<=",
        limit=limit,
        unit=unit,
        margin=limit - value,
        status="pass" if value <= limit else "fail",
      )
    )

  try:
    r = current(profile)
    if raw is None or not raw.strip():
      raise Outside("no submission")
    need(len(raw) <= BUDGET["bytes"], "size budget")
    doc = loads(raw.decode("utf-8"))
    if not isinstance(doc, dict):
      raise ValueError("expected object")
    report["candidate"] = fingerprint(doc)
    need(set(doc) <= {"plan"}, "unexpected submission fields")
    if doc.get("plan") is None:
      raise Outside("missing plan")
    facts, study = r["observed"], r["study"]
    metrics = inspect(facts, study, doc["plan"], observe)
    require(report["checks"], "no observations")
    if all(v["status"] == "pass" for v in report["checks"]):
      lower = max(minimum(facts, study), len(profile["witness"]))
      n = metrics["windows"]
      if n < lower:
        raise ValueError("inconsistent certificate")
      quality = dict(objective="windows", direction="min", value=n, lower=lower, attained=n == lower)
      report.update(status="pass", reward=1, quality=quality, metrics=metrics)
    else:
      report.update(status="fail")
  except Outside as exc:
    report.update(status="indeterminate", issue=str(exc)[:200])
  except Rejected as exc:
    report.update(status="fail", issue=str(exc)[:200])
  except (KeyError, TypeError, ValueError, IndexError, AttributeError, OverflowError, RecursionError, OSError) as exc:
    report.update(status="error", issue=str(exc)[:200])
  report["digest"] = fingerprint(report)
  return report


def from_file(profile, path):
  try:
    entry = path.lstat()
    if not stat.S_ISREG(entry.st_mode) or entry.st_nlink != 1:
      return evaluate(profile, None)
    with path.open("rb") as f:
      return evaluate(profile, f.read(BUDGET["bytes"] + 1))
  except FileNotFoundError:
    return evaluate(profile, None)
  except OSError:
    return evaluate(profile, b"!")
