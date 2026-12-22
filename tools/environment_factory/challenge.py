"""Alternate oracle and metamorphic checks for generated environments. Do not import solver or judge logic here."""

from __future__ import annotations

import copy
import itertools
import json
from random import Random


def fixture(f, o, plan):
  if len(plan) != len(f["sites"]):
    return False
  for i, frame in enumerate(plan):
    if frame not in range(o["frame_limit"]):
      return False
    for j in range(i):
      if plan[j] == frame and any(a == b for a, b in zip(f["sites"][i], f["sites"][j], strict=True)):
        return False
  return True


def fabric(f, o, plan):
  if not 0 < len(plan) <= o["max_pod_types"] or sum(line[0] * line[1] for line in plan) != f["nodes"]:
    return False
  for count, n, leaves, spines in plan:
    if min(count, n, leaves, spines) <= 0 or leaves > o["ports"] or spines > o["ports"]:
      return False
    # Explicitly populate each endpoint under cyclic cable assignment. No ceiling formula.
    units = f["packages_per_node"] * o["links_per_package"]
    wired = [0] * leaves
    for node in range(n):
      connections = {(node * units + package) % leaves for package in range(units)}
      if len(connections) != units:
        return False
      for port in connections:
        wired[port] += 1
    for down in wired:
      if down == 0 or down + spines > o["ports"] or down > spines - 1:
        return False
  return True


def transfer(f, o, plan):
  loads = [block["kw"] for block in f["distribution"] for _ in range(block["count"])]
  n = f["active"] + f["reserve"]
  if len(plan) != len(loads):
    return False
  for a, b in plan:
    if a == b or a not in range(n) or b not in range(n):
      return False
  # Verify per primary plus the largest conditional influx. Only one source fails at once.
  for t in range(n):
    base = sum(w for w, (a, _) in zip(loads, plan, strict=True) if t == a)
    for p in range(n):
      extra = sum(w for w, pair in zip(loads, plan, strict=True) if pair == [p, t])
      if base + extra > f["ups_kw"]:
        return False
  return True


def thermal(f, o, plan):
  if len(plan) != 2:
    return False
  for i, key in enumerate(("liquid", "air")):
    entries = [size for n, size in zip(plan[i], o[key + "_kw"], strict=True) for _ in range(n)]
    if not entries or len(entries) > o["max_units_per_bank"] or min(plan[i]) < 0:
      return False
    if 100 * sum(sorted(entries)[:-1]) < f["it_kw"] * f[key + "_pct"]:
      return False
  return True


def diagnose(f, o, plan):
  if not all(type(i) is int and i in range(len(o["probes"])) for i in plan) or len(set(plan)) != len(plan):
    return False
  # Each state predicts which selected instruments report a loss. No information from the solver or judge.
  responses = {frozenset()}
  for i in range(len(o["endpoints"])):
    active = frozenset(p for p in plan if i in o["probes"][p])
    if active in responses:
      return False
    responses.add(active)
  return True


def alternate(recipe, answer):
  check = {"fixture": fixture, "fabric": fabric, "transfer": transfer, "thermal": thermal, "diagnose": diagnose}[
    recipe["family"]
  ]
  return check(recipe["observed"], recipe["study"], answer["plan"])


def broken(r, answer):
  plan = copy.deepcopy(answer["plan"])
  family = r["family"]
  if family == "fixture":
    plan = [0] * len(plan)
  elif family == "diagnose":
    plan = [0]
  elif family == "fabric":
    plan[0][3] = 1
  elif family == "transfer":
    plan = [[0, 1] for _ in plan]
  else:
    plan[0] = [0, 0, 0]
  return {"plan": plan}


def cases(r, reference, second):
  import itertools as it

  yield "reference", reference, True
  yield "alternative", second, True
  yield "fault", broken(r, reference), False
  yield "omission", {"plan": reference["plan"][:-1]}, False
  rng = Random(62314)
  kind = r["family"]
  if kind == "fixture":
    sites = r["observed"]["sites"]
    for axis in [0, 1]:
      by_terminal = next(
        ((i, j) for i, j in it.combinations(range(len(sites)), 2) if sites[i][axis] == sites[j][axis]), None
      )
      if by_terminal:
        i, j = by_terminal
        ans = copy.deepcopy(reference)
        ans["plan"][i] = ans["plan"][j]
        yield "row_alias" if axis == 0 else "column_alias", ans, False
  if kind == "diagnose":
    yield "repeat_probe", dict(plan=reference["plan"] + [reference["plan"][0]]), False
    yield "bad_probe", dict(plan=[len(r["study"]["probes"])]), False
    yield "permuted", dict(plan=list(reversed(reference["plan"]))), True
    for p, edge in enumerate(r["study"]["probes"]):
      conflict = [p] + [i for i, x in enumerate(r["study"]["probes"]) if not set(edge) & set(x)]
      if len({v for i in conflict for v in r["study"]["probes"][i]}) == len(r["study"]["endpoints"]):
        yield "covered_but_ambiguous", dict(plan=conflict), False
        break
  if kind == "transfer":
    # A normal-state feasible but contingency-unsafe traffic pattern, when available.
    f = r["observed"]
    count = f["active"] + f["reserve"]
    for failed, target in itertools.permutations(range(count), 2):
      ans = {"plan": [[a, target if a == failed else b] for a, b in reference["plan"]]}
      if not alternate(r, ans):
        yield "all_to_one_after_trip", ans, False
        break
  for idx in range(40):
    ans = copy.deepcopy(reference)
    plan = ans["plan"]
    i = rng.randrange(len(plan))
    if kind == "diagnose":
      if idx % 4 == 0:
        rng.shuffle(plan)
      elif idx % 4 == 1:
        del plan[i]
      else:
        plan[i] = rng.randrange(len(r["study"]["probes"]) + 1)
    elif kind == "fixture":
      if idx % 5 == 0:
        x, y = rng.sample(range(r["study"]["frame_limit"]), 2)
        ans["plan"] = [x if n == y else y if n == x else n for n in plan]
      else:
        plan[i] = rng.randrange(r["study"]["frame_limit"] + 1)
    else:
      row = plan[i]
      row[rng.randrange(len(row))] += rng.choice([-1, 1, 2, 3])
    yield f"change_{idx:02}", ans, alternate(r, ans)


def test(profile, reference, second, grade):
  results = {}
  for key, answer, expected in cases(profile["recipe"], reference, second):
    if alternate(profile["recipe"], answer) != expected:
      raise ValueError("independent_control_disagreement_" + key)
    wanted = "pass" if expected else "fail"
    actual = grade(profile, json.dumps(answer).encode())
    results[key] = [wanted, actual["status"]]
    if actual["reward"] != int(actual["status"] == "pass") or (not actual["reward"] and actual["metrics"]):
      raise ValueError("eligibility_leak")
  payload = json.dumps(reference).encode()
  for key, raw, wanted in (
    ("empty", b"", "indeterminate"),
    ("missing", b"{}", "indeterminate"),
    ("malformed", b"{", "error"),
    ("duplicate", b'{"plan":[],' + payload[1:], "error"),
    ("non_finite", b'{"plan":[1e309]}', "error"),
    ("boolean", b'{"plan":[true]}', "fail"),
    ("self_report", b'{"status":"pass",' + payload[1:], "fail"),
    ("huge", b"[" + b"1," * 140000 + b"0]", "fail"),
  ):
    data = grade(profile, raw)
    results[key] = [wanted, data["status"]]
  changed = copy.deepcopy(profile)
  changed["recipe"]["study"].clear()
  results["stale"] = ["indeterminate", grade(changed, payload)["status"]]
  return results
