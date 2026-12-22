"""Attempt-level independent checks, equivalence and admissibility for both pilot task families."""

from __future__ import annotations
from copy import deepcopy
from collections import Counter
from itertools import product
from math import gcd, prod
from random import Random

from assessment import evaluate, fingerprint
from comparison import calculate, frontier, limits
from criteria import compile_recipe
from intake import encode
from optimizer import solve
from texsys.environments.contracts import require


class Conflict(RuntimeError):
  """A disagreement quarantines the problem. Never adjust an inventory to hide it."""


def check(cond, why):
  if not cond:
    raise Conflict(why)


def proof(r):
  if r["family"] == "recovery":
    choices = frontier(r)
    if not choices:
      return None
    ordered = sorted(choices, key=lambda item: (item[1], item[0]))
    # These are all feasible actions and their costs in the published column order.
    return dict(
      kind="enumeration",
      key=fingerprint(choices),
      lower=ordered[0][1],
      valid=len(choices),
      total=(1 + r["study"]["max_per_type"]) ** len(r["observed"]["equipment"]),
    )
  f, o = r["observed"], r["study"]
  stock = [t["va"] for t in f["ups"] for _ in range(t["count"])]
  base = gcd(*(v["w"] for v in f["racks"]), *stock)
  graph = dict(
    racks=sorted((v["count"], v["w"] // base) for v in f["racks"]), stock=sorted(v // base for v in stock), parameters=o
  )
  return dict(kind="discrete_capacity", key=fingerprint(graph), **limits(r))


def witnesses(r):
  p = compile_recipe(r)
  if r["family"] == "recovery" and prod(1 + u for u in p.maximum) > 100000:
    return dict(status="indeterminate", basis="enumeration_limit")
  cert = proof(r)
  if cert is None or r["family"] == "reserve" and cert["lower"] > r["study"]["parts"]:
    return dict(status="fail", basis="envelope_exceeded", proof=cert)
  result = solve(p, lower=cert["lower"] if r["family"] == "reserve" else 0)
  if result["status"] != "pass":
    check(not (result["status"] == "fail" and cert["kind"] == "enumeration"), "optimizer contradicted enumeration")
    return dict(result, proof=cert)
  if r["family"] == "recovery":
    check(cert["lower"] == result["value"], "optimum drift")
    candidates = sorted(frontier(r), key=lambda v: (v[1], v[0]))
    different = next(([a] for a, v in candidates if v != result["value"]), None)
    if different is None and len(candidates) > 1:
      different = next([a] for a, v in candidates if [a] != result["plan"])
    alternate = different
  else:
    # Search another assignment without imposing the optimum or the solver's tie-break on the verifier.
    n = len(r["observed"]["racks"])
    alternate = next(worsen(r, result["plan"]), None)
    if alternate is None:
      alternate = [row[n:] + row[:n] for row in result["plan"]]
  if not alternate or alternate == result["plan"]:
    return dict(status="indeterminate", basis="no_design_choice", proof=cert)
  second = calculate(r, dict(plan=alternate))
  check(
    second is not None
    and cert["lower"] <= second
    and cert["lower"] <= result["value"] == calculate(r, dict(plan=result["plan"])),
    "independent lower bound",
  )
  if second < result["value"]:
    check(not result["optimal"], "better than solver optimum")
    result["plan"], alternate = alternate, result["plan"]
    result["value"], second = second, result["value"]
  return dict(result, alternative=alternate, other_value=second, proof=cert, at_bound=result["value"] == cert["lower"])


def moves(p):
  for j, row in enumerate(p):
    for i, n in enumerate(row):
      if not n:
        continue
      for k in range(len(p)):
        if j == k:
          continue
        test = deepcopy(p)
        test[j][i] -= 1
        test[k][i] += 1
        yield test


def worsen(r, plan):
  cost = calculate(r, dict(plan=plan))
  for i, alt in enumerate(moves(plan)):
    if i >= 500:
      break
    other = calculate(r, dict(plan=alt))
    if other is not None and other > cost:
      yield alt


def verify(profile, proposal, decision):
  truth = calculate(profile["recipe"], proposal)
  valid = truth is not None
  check(valid == bool(decision["reward"]) == (decision["status"] == "pass"), "independent feasibility disagreement")
  if valid:
    check(decision["quality"]["value"] == truth, "independent cost disagreement")
  else:
    check(decision["quality"] is None, "quality granted before pass")


def pack_controls(profile, solution, first):
  x = solution["plan"]
  reference = dict(plan=x)
  alternative = dict(plan=solution["alternative"])
  r = profile["recipe"]
  p = compile_recipe(r)
  controls = {}
  ledger = {}

  def check_one(name, payload, expected=None, raw=False):
    vector = payload if raw else encode(payload)
    ans = evaluate(profile, vector)
    if expected:
      check(ans["status"] == expected, name + " classification")
    if not raw:
      verify(profile, payload, ans)
    faults = sorted({c["rule"] for c in ans["checks"] if c["status"] != "pass"})
    row = {k: ans[k] for k in ("status", "reward", "digest", "candidate", "metrics")}
    ledger[name] = dict(**row, rules=faults, issue=ans["issue"])
    return row

  for name, value, expected in [
    ("reference", reference, "pass"),
    ("alternative", alternative, "pass"),
    ("initial", first, "fail"),
    ("invalid", [], "error"),
    ("forged", dict(reference, status="pass"), "fail"),
  ]:
    controls[name] = check_one(name, value, expected)
  controls["absent"] = check_one("absent", b"", "indeterminate", True)
  for name, raw in [
    ("duplicate", b'{"plan":[],"plan":[[]]}'),
    ("not_finite", b'{"plan":NaN}'),
    ("trailing", encode(reference) + b"!"),
    ("bad_encoding", b"\x81"),
  ]:
    check_one(name, raw, "error", True)
  check_one("oversized", b"x" * 262145, "fail", True)
  check_one("missing", {}, "indeterminate")
  check_one("empty", dict(plan=[]), "fail")
  check_one("joint", dict(plan=[[-1]], quality=100), "fail")
  for name, v in [("bool", True), ("negative", -1), ("real", 0.0), ("wrong_type", "0"), ("huge", 2**50)]:
    y = deepcopy(x)
    y[0][0] = v
    check_one(name, dict(plan=y), "fail")
  for tag in ("source", "runtime", "program", "digest"):
    other = deepcopy(profile)
    if tag == "source":
      other["source"]["seal"] = "other"
    else:
      other[tag] = "altered"
    ans = evaluate(other, encode(reference))
    check(ans["status"] == "indeterminate" and not ans["reward"], "stale result")
    ledger["stale_" + tag] = dict(status=ans["status"], reward=0, digest=ans["digest"])
  rng = Random(90210)
  cases = []
  if r["family"] == "recovery":
    # Include the best effort with one module removed, and every extreme point.
    for j, n in enumerate(x[0]):
      if n:
        one = deepcopy(x)
        one[0][j] -= 1
        cases.append(one)
    cases.extend([list(y)] for y in product(*[(0, k) for k in p.maximum]))
    for _ in range(48):
      cases.append([[rng.randrange(v + 1) for v in p.maximum]])
  else:
    for i, v in enumerate(moves(x)):
      if i >= 80:
        break
      cases.append(v)
    # Single omission and its dual, plus an equivalent complete branch interchange.
    n = len(x[0]) // 2
    j, i = next((j, i) for j, u in enumerate(x) for i, t in enumerate(u) if t > 0)
    for d in (-1, 1):
      y = deepcopy(x)
      y[j][i] += d
      cases.append(y)
    swap = [q[n:] + q[:n] for q in x]
    check_one("exchange", dict(plan=swap), "pass")
    for _ in range(32):
      y = deepcopy(x)
      for _ in range(rng.randint(1, 3)):
        y[rng.randrange(len(x))][rng.randrange(2 * n)] += rng.randint(1, 4)
      cases.append(y)
  for i, y in enumerate(cases):
    check_one(f"probe_{i:03d}", dict(plan=y))
  require(
    set(v["status"] for v in ledger.values()) == {"pass", "indeterminate", "fail", "error"}, "incomplete_controls"
  )
  return controls, dict(
    assignments=ledger,
    counts=dict(Counter(x["status"] for x in ledger.values())),
    distinct_designs=len({v["candidate"] for v in ledger.values() if v.get("candidate")}),
  )
