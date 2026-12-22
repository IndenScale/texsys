"""Reconcile frozen Harbor decisions across releases without duplicating shared controls or re-awarding scores."""

from __future__ import annotations

from collections import Counter
from hashlib import sha256
from pathlib import Path
import json
import math
import re
from uuid import UUID

ROOT = Path(__file__).resolve().parents[1] / "evidence"
STATES = ("pass", "fail", "indeterminate", "error")
ROLES = {"oracle", "nop", "constant", "direct", "program"}
RUNS = (
  (9, "merit/harbor"),
  *((v, "harbor") for v in (10, 11, 12, 13, 14, 16, 17, 18)),
  (19, "older-a/harbor"),
  (19, "unseen-a/harbor"),
  *((20, f"audit-{part}/harbor") for part in ("dev", "first", "second")),
  *((21, f"trial-{part}/audit/harbor") for part in ("first", "second")),
  (22, "audit/harbor"),
  *((23, f"{part}/audit/harbor") for part in ("trial-dev", "validated-dev", "validated-first")),
  *((28, f"trial-{part}/audit/harbor") for part in ("dev", "first", "second")),
  *(
    (29, f"trial-{part}-{track}/audit/harbor")
    for part, track in (
      ("dev", "wiring"),
      ("dev", "fixture"),
      ("first", "wiring"),
      ("first", "fixture"),
      ("second", "wiring"),
      ("second", "fixture"),
      ("dev", "revised-wiring"),
      ("second", "revised-wiring"),
      ("second", "revised-fixture"),
    )
  ),
  *((30, f"round-{iteration}/audit/harbor") for iteration in ("a", "b", "c")),
  *(
    (31, f"trial-{phase}-{family}/audit/harbor")
    for phase in ("dev", "first", "second")
    for family in ("directbanks", "racksteps")
  ),
)


def demand(value, why):
  if not value:
    raise ValueError(why)


def digest(raw):
  return "sha256:" + sha256(raw).hexdigest()


def canonical(item):
  return json.dumps(item, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def unique(pairs):
  data = dict(pairs)
  demand(len(data) == len(pairs), "Duplicate key")
  return data


def unbounded(value):
  raise ValueError(f"Non-finite value {value}")


def identity(value):
  demand(isinstance(value, str) and re.fullmatch("sha256:[0-9a-f]{64}", value), "Missing content reference")
  return value


def bit(value):
  demand(type(value) is int and value in (0, 1), "Expected a binary indicator")
  return value


def trial_id(value):
  demand(str(UUID(value)) == value, "Invalid trial identifier")
  return value


def inspect(item, graded, *, compact=False):
  status = item["status"]
  demand(status in STATES, "Unknown status")
  passed = status == "pass"
  demand((item["quality"] is not None) == passed, "Quality without eligibility")
  if passed and not compact:
    identity(item["candidate"])
  if not graded:
    identity(item["digest"])
    demand(bit(item["reward"]) == passed, "Hard verdict mismatch")
    return None
  if compact:
    identity(item["digest"])
    demand(set(item) == {"status", "digest", "quality", "rewards"}, "Unexpected compact fields")
  else:
    identity(item["decision"])
    identity(item["merit"])
  marks = item["rewards"]
  fraction = marks["efficiency"]
  hit = bit(marks["at_bound"])
  demand(
    bit(marks["reward"]) == passed
    and type(fraction) in {int, float}
    and math.isfinite(fraction)
    and 0 <= fraction <= 1
    and (fraction > 0) == passed
    and hit == int(fraction == 1),
    "Inconsistent multichannel decision",
  )
  if passed:
    quality = item["quality"]
    value = quality["value"]
    demand(type(value) is int and value > 0, "Unrecognized objective")
    if "lower_bound" in quality:
      old = quality["lower_bound"]
      fields = {"lower_bound", "metric", "ratio", "value"}
      if "direction" in quality or "unit" in quality:
        # The multi-controller driver retains the matrix proof and adds explicit units.
        demand(
          quality.get("direction") == "min" and quality.get("unit") == quality.get("metric") == "frames",
          "Mismatched frame objective",
        )
        fields.update({"direction", "unit"})
      demand(
        set(quality) == fields
        and type(old) is int
        and 1 <= old <= value
        and type(quality["ratio"]) in (int, float)
        and quality["ratio"] == round(old / value, 8),
        "Stale original bound",
      )
    else:
      demand(quality["direction"] == "min", "Unrecognized direction")
    lower = round(value * fraction)
    demand(
      1 <= lower <= value and fraction in (lower / value, round(lower / value, 12)) and hit == int(lower == value),
      "Efficiency inconsistent with integral goal",
    )
    if "lower_bound" in quality:
      demand(quality["lower_bound"] <= lower, "Regression of lower bound")
    return quality["metric"], quality.get("unit"), lower
  return None


def tally(rows, graded, *, compact=False):
  states = Counter(v["status"] for v in rows.values())
  checks = [inspect(v, graded, compact=compact) for v in rows.values()]
  return dict(
    n=len(rows),
    statuses=dict(states),
    passed=states["pass"],
    optimal=sum(v["rewards"]["at_bound"] for v in rows.values()) if graded else None,
  ), dict(zip(rows, checks, strict=True))


def paired(rows, graded):
  if not rows.keys() >= {"direct", "program"}:
    return None
  a = rows["direct"]
  b = rows["program"]

  def compare(f):
    cells = Counter((f(a[i]), f(b[i])) for i in a)
    return dict(
      both=cells[True, True],
      neither=cells[False, False],
      only_direct=cells[True, False],
      only_program=cells[False, True],
    )

  return dict(
    qualified=compare(lambda v: v["status"] == "pass"),
    optimal=compare(lambda v: bool(v["rewards"]["at_bound"])) if graded else None,
  )


class Evidence:
  def __init__(self, root=ROOT):
    self.root = root
    self.inputs = {}
    self.rows = []
    self.missing = []
    self.identifiers = set()

  def read(self, name, pin=None):
    p = self.root / name
    content = p.read_bytes()
    value = digest(content)
    demand(
      not p.is_symlink() and (pin is None or pin == value) and self.inputs.setdefault(name, value) == value,
      f"Receipt differs {name}",
    )
    return json.loads(content, object_pairs_hook=unique, parse_constant=unbounded)

  def register(self, ids):
    ids = list(ids)
    demand(len(ids) == len(set(ids)) and not self.identifiers.intersection(ids), "Duplicate Harbor invocation")
    self.identifiers.update(ids)

  def add(self, version, source, group, rows, graded):
    pool = rows["oracle"].keys()
    demand(pool and all(r.keys() == pool for r in rows.values()), "Unequal task sets")
    stats = {}
    lower = {}
    for role, items in rows.items():
      stats[role], refs = tally(items, graded, compact=version == 18 and graded)
      for task, obj in refs.items():
        if obj:
          demand(lower.setdefault(task, obj) == obj, "Inconsistent objective or bound across strategies")
    demand(
      stats["oracle"]["passed"] == len(pool) and stats["nop"]["statuses"] == {"indeterminate": len(pool)},
      "Baseline control differs",
    )
    self.rows.append(
      dict(
        version=version,
        receipt=source,
        group=group,
        graded=graded,
        count=len(pool),
        trials=len(pool) * len(stats),
        roles=stats,
        paired=paired(rows, graded),
        tasks=digest(canonical(sorted(pool))),
      )
    )

  def legacy(self, version, track):
    prefix = f"transfer-{version}/harbor/{track}-"
    root = prefix + ("paired.json" if version > 5 else "reuse.json")
    control = self.read(root) if version > 5 else None
    policies = (["reuse"] if version <= 6 else []) + (["direct", "program"] if version > 5 else [])
    jobs = {}
    signature = None
    for role in policies:
      pin = None if role == "reuse" else control["receipts"][role]
      trial = self.read(prefix + role + ".json", pin)
      demand(
        trial["format"] == "texsys.transfer.harbor/1"
        and trial["isolated"] is True
        and set(trial["jobs"]) == {"nop", "oracle", "replay"}
        and trial["trials"] == trial["tasks"] * 3,
        "Changed isolation or roster",
      )
      view = trial["manifest"], trial["contracts"], trial["study"]
      if signature is None:
        signature = view
      demand(signature == view and len(trial["contracts"]) == trial["tasks"], "Mixed studies")
      for key, job in trial["jobs"].items():
        name = role if key == "replay" else key
        demand(jobs.setdefault(name, job) == job, "Non-identical shared controls")
        stats, _ = tally(job["results"], False)
        demand(
          job["errors"] == 0
          and stats["n"] == trial["tasks"]
          and job["counts"] == stats["statuses"]
          and stats["passed"] == job["rewards"],
          "Inconsistent legacy counts",
        )
    for job in jobs.values():
      self.register((trial_id(job["id"]), k) for k in job["results"])
    if control:
      demand(
        control["format"] == "texsys.paired.harbor/1"
        and control["track"] == track
        and control["trials"] == 4 * control["classes"] == 4 * len(jobs["oracle"]["results"]),
        "Pair count differs",
      )
      for name in ("direct", "program", "oracle", "nop"):
        demand(
          jobs[name]["counts"] == control["counts"][name] and jobs[name]["rewards"] == control["rewards"][name],
          "Inconsistent paired records",
        )
    self.add(version, root, track, {k: j["results"] for k, j in jobs.items()}, False)

  def signed(self, version, run):
    path = f"transfer-{version}/{run}.json"
    if not (self.root / path).exists():
      self.missing.append(path)
      return
    report = self.read(path)
    graded = version != 18
    total = 0
    combined = Counter()
    kind = "texsys.evaluation.multichannel/1" if graded else "texsys.portfolio.harbor/1"
    demand(report["format"] == kind and report["groups"], "Missing run")
    if graded:
      upstream = str(Path(path).with_name("campaign.json" if version < 18 else "review.json"))
      scored = self.read(upstream, identity(report["pin"]))["groups"]
      demand(scored.keys() == report["groups"].keys(), "Missing or additional evaluations")
    for label, jobs in report["groups"].items():
      demand(set(jobs) == ROLES, "Unexpected role set")
      submissions = {}
      for name, job in jobs.items():
        if graded:
          rows = job["results"]
          actions = scored[label]["actions"]
          demand(
            rows.keys() == actions.keys()
            and all(
              all(
                canonical(v[key]) == canonical(actions[task][name][key])
                for key in ("status", "decision", "merit", "rewards")
              )
              for task, v in rows.items()
            ),
            "Reviewer and Harbor do not agree",
          )
          self.register(trial_id(item["trial"]) for item in rows.values())
          stats, _ = tally(rows, True)
          demand(
            (stats["n"], stats["passed"], stats["optimal"], stats["statuses"])
            == (job["count"], job["passed"], job["at_bound"], job["statuses"]),
            "Changed role totals",
          )
        else:
          rows = job["verified"]
          demand(job["ids"].keys() == rows.keys(), "Missing terminal trials")
          self.register(trial_id(key) for key in job["ids"].values())
          combined.update(name + "/" + r["status"] for r in rows.values())
        total += len(rows)
        submissions[name] = rows
      self.add(version, path, label, submissions, graded or label == "notice-review-release-retained-primary")
    demand(total == report["trials"], "Missing trials")
    if not graded:
      demand(combined == report["counts"] and not report["errors"], "Portfolio counts disagree")

  def compute(self):
    for version in (5, 6, 7, 8, 9):
      for track in ["primary"] if version == 9 else ["primary", "diagnostics"]:
        self.legacy(version, track)
    import shipping

    for version, run in (*RUNS, *shipping.RUNS):
      self.signed(version, run)
    counts = Counter()
    for row in self.rows:
      for role in row["roles"].values():
        counts.update(role["statuses"])
    n = sum(counts.values())
    demand(n == len(self.identifiers) == sum(r["trials"] for r in self.rows), "Trial identifiers overlap")
    return dict(
      format="texsys.transfer.trials/1",
      included=dict(self.inputs),
      pending=list(self.missing),
      invocations=n,
      observed=dict(counts),
      series=self.rows,
    )


if __name__ == "__main__":
  doc = Evidence().compute()
  print(doc["invocations"], doc["observed"], len(doc["series"]), len(doc["pending"]), digest(canonical(doc)))
