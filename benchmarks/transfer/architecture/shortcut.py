"""Replay frozen model moves and constructive routing shortcuts. Full allocations are always judged by the frozen engine."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter, defaultdict
from copy import deepcopy
from decimal import Decimal
from itertools import combinations
from pathlib import Path
from statistics import median
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from replay_books import prepare, c, read, file_sha, save, check, paired  # noqa:E402
from transfer_books import fingerprint  # noqa:E402

POLICY = "sha256:0a4553692d6a2fd1536b34a828b4a7668805d91eeb6d98423cff7244cfa95530"
STUDIES = {
  "dev": (
    "sha256:ac6038b61698762696bf2b1562113cd8ebd2b73afd162accb9f86b6d5b858d08",
    "sha256:23e363a608732aff2d6cd482affecb0ce969f7c76d53e73eaf47a38bef6091c8",
    "sha256:82dba146d01fb37d998ada2ace9145e667dab100b165fd6aade02371425beb40",
  ),
  "first": (
    "sha256:8566d594d457ca7e9c719141b098fa42802288a3e38aa91b474d34487e2363d2",
    "sha256:810d3f427c90e3e5063a372c5c73be56e3b21341fadfda690ff829af9559c2e9",
    "sha256:199c3247099f7c5c364f67941df6676a056fbb5e40e3301649ddc67719bf36eb",
  ),
}


def catalogue(terms):
  d = Decimal(terms["diameter_um"] + terms["diameter_tolerance_um"]) / 1000
  circle = Decimal("3.14159265358979323846264338328") * d**2 / 4
  offers = [(0, 0, 0)]
  for n in terms["stacks"]:
    for w, h, weight, t in terms["sections"]:
      ceiling = min(int(Decimal(w * h) / 2 / circle), weight // terms["linear_mass_g_m"])
      square = int(Decimal(w) / d) * int(Decimal(h) / d)
      check(square >= ceiling, "Area-only condition does not fit even in the idealized grid")
      offers.append((n * ceiling, n * t, n * square))
  return offers


def inspect(rule, choice):
  if type(choice) is not dict or set(choice) != {"plan"}:
    return None
  rows = choice["plan"]
  q = [n for _, n in rule["observed"]["populations"]]
  if type(rows) is not list or len(rows) != 1 + len(q):
    return None
  if not all(
    type(row) is list and len(row) == 3 and all(type(x) is int and 0 <= x <= 100000 for x in row) for row in rows
  ):
    return None
  terms = rule["study"]
  price = 0
  options = catalogue(terms)
  for wanted, line in zip(q, rows[1:], strict=True):
    if sum(line) != wanted or any((a + b) * 2 < wanted for a, b in combinations(line, 2)):
      return None
  for length, kit, loads in zip(terms["lengths_m"], rows[0], zip(*rows[1:], strict=True), strict=True):
    if kit >= len(options):
      return None
    capacity, fee, geometric = options[kit]
    quantity = sum(loads)
    if quantity > capacity or quantity > geometric:
      return None
    price += length * (fee + quantity * terms["cable_charge_per_m"])
  return price


def cheap(rule, thirds):
  lots = rule["observed"]["populations"]
  offers = catalogue(rule["study"])
  plan = []
  for _, n in lots:
    if thirds:
      plan.append([(n + 2) // 3, (n + 1) // 3, n // 3])
    else:
      plan.append([n // 2, n // 2, n % 2])
  kits = []
  for lane in zip(*plan, strict=True):
    ok = [(fee, i) for i, (cap, fee, _) in enumerate(offers) if cap >= sum(lane)]
    if not ok:
      return None
    kits.append(min(ok)[1])
  return dict(plan=[kits, *plan])


def corrupt(candidate):
  # Preserve every lane total, every population total, every kit and total installed cost.
  out = deepcopy(candidate)
  a, b = out["plan"][1:3]
  need = sum(a) // 2 + 1 - a[0]
  for i in (1, 2):
    n = min(need, a[i], b[0])
    b[0] -= n
    a[0] += n
    b[i] += n
    a[i] -= n
    need -= n
  if need:
    return None
  before = candidate["plan"][1:]
  after = out["plan"][1:]
  check(
    list(map(sum, before)) == list(map(sum, after))
    and list(map(sum, zip(*before, strict=True))) == list(map(sum, zip(*after, strict=True))),
    "Material changed",
  )
  return out


def audit(home):
  tests = {}
  errors = []
  details = []
  totals = defaultdict(Counter)
  output = defaultdict(Counter)
  for stage, (stamp, manifest, token) in STUDIES.items():
    reg, root, packets, source, links = prepare(home, stage, stamp, manifest, POLICY)
    review = root / "audit/review.json"
    check(file_sha(review) == token and read(review)["inputs"] == manifest, "Missing original trial")
    actions = read(review)["groups"][stage]["actions"]
    trial = root / "model" / stage
    model = paired.verified(source, trial, reg["controls"], links)
    for task, packet in packets.items():
      rule = packet["profile"]["recipe"]
      group = fingerprint(sorted(v for _, v in rule["observed"]["populations"]))
      info = tests.setdefault(
        task, dict(stage=stage, terms=group, contract=packet["profile"]["digest"], choices={}, submitted=[])
      )

      def inspect_one(role, design, expected=None):
        result, grade = c.judge(packet["profile"], packet["certificate"], design)
        if expected:
          check(result["digest"] == expected, "Changed original verdict")
        score = inspect(rule, design)
        if (score is not None) != bool(result["reward"]) or (result["reward"] and result["quality"]["value"] != score):
          errors.append(dict(name=task, role=role, choice=design, hard=result, independent=score))
        counts = totals[role]
        counts["trials"] += 1
        counts[result["status"]] += 1
        counts["best"] += grade["rewards"]["at_bound"]
        entry = dict(
          role=role,
          value=score,
          verdict=result["status"],
          decision=result["digest"],
          efficiency=grade["rewards"]["efficiency"],
        )
        if role in paired.SLOTS:
          info["submitted"].append(entry)
        else:
          info["choices"][role] = dict(**entry, design=design)
        return entry

      fixed = actions[task]
      inspect_one("reference", packet["choices"]["reference"], fixed["oracle"]["decision"])
      for role in ("all_three", "constant", "nominal", "area_only", "mass_only", "normal_only"):
        item = fixed[role]
        inspect_one(role, item["choice"], item["decision"])
      inspect_one("balanced", cheap(rule, True))
      inspect_one("short_paths", cheap(rule, False))
      diversion = corrupt(fixed["all_three"]["choice"])
      if diversion:
        check(inspect_one("same_inventory", diversion)["verdict"] == "fail", "Lost a tier")
      for role in paired.SLOTS:
        stats = output[role]
        stats["tasks"] += 1
        submitted = False
        for turn in model[role][task]["turns"]:
          stats["turns"] += 1
          stats[turn["status"]] += 1
          stats["finish_" + turn["finish"]] += 1
          if turn["status"] == "protocol":
            check(not turn["reward"], "Protocol failure rewarded")
            msg = str(turn.get("error", ""))
            for kind in ("TypeError", "SyntaxError"):
              stats[kind] += int(kind in msg)
            continue
          submitted = True
          item = trial / role / task / str(turn["index"])
          original = read(item / "checks.json")
          check(original["digest"] == read(item / "authoritative.json")["digest"], "Changed feedback record")
          inspect_one(role, read(item / "design.json"), original["digest"])
          if original.get("issue"):
            stats["issue_" + original["issue"]] += 1
          for k in {x["rule"] for x in original["checks"] if x["status"] != "pass"}:
            stats[k] += 1
        if not submitted:
          stats["none"] += 1
    check(
      file_sha(review) == token and model == paired.verified(source, trial, reg["controls"], links),
      "Drifting model evidence",
    )
  for role in ("all_three", "balanced", "short_paths"):
    ratios = [
      r["choices"][role]["value"] / r["choices"]["reference"]["value"]
      for r in tests.values()
      if r["choices"][role]["value"]
    ]
    if ratios:
      details.append(
        dict(role=role, count=len(ratios), minimum=min(ratios), median=median(ratios), maximum=max(ratios))
      )
  summary = dict(
    format="texsys.corridor.counterexamples/1",
    audit=file_sha(Path(__file__)),
    policy=POLICY,
    studies=STUDIES,
    classes=len({r["terms"] for r in tests.values()}),
    totals=dict(totals),
    model=dict(output),
    ratios=details,
    cases=tests,
    disagreements=errors,
  )
  print(save(home / "shortcut.json", summary), summary["classes"], details, dict(totals["same_inventory"]), len(errors))
  check(not errors, "Independent reviewer disagrees")


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  audit(p.parse_args().home.resolve())
