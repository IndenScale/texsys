"""Audit blind runs, alternate protocol and counterproposals with a separate, explicit engineering calculation."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import json
import math
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "tools/environment_factory"))
from intake import digest, encode, file_sha, write  # noqa: E402


def load(path):
  return json.loads(path.read_bytes())


def require(condition, name):
  if not condition:
    raise ValueError(name)


def judge(recipe, design):
  """Return an independent objective value for valid numeric designs, None otherwise."""
  if not isinstance(design, dict) or design.keys() != {"plan"}:
    return None
  plan = design["plan"]
  if not isinstance(plan, list) or not plan:
    return None
  f, o = recipe["observed"], recipe["study"]
  kind = recipe["family"]
  if kind == "fixture":
    if len(plan) != len(f["sites"]) or not all(type(i) is int and 0 <= i < o["frame_limit"] for i in plan):
      return None
    occupied = defaultdict(set)
    for (r, c), slot in zip(f["sites"], plan, strict=True):
      terminals = {("r", r), ("c", c)}
      if occupied[slot] & terminals:
        return None
      occupied[slot].update(terminals)
    return len(occupied)
  if kind == "diagnose":
    if not all(type(p) is int and p in range(len(o["probes"])) for p in plan) or len(plan) != len(set(plan)):
      return None
    neighbors = [set() for _ in o["endpoints"]]
    for p in plan:
      u, v = o["probes"][p]
      neighbors[u].add(v)
      neighbors[v].add(u)
    if not all(neighbors):
      return None
    for i, adjacent in enumerate(neighbors):
      if len(adjacent) == 1 and neighbors[next(iter(adjacent))] == {i}:
        return None
    return len(plan)
  width = {"fabric": 4, "transfer": 2, "thermal": 3}[kind]
  if any(not isinstance(x, list) or len(x) != width or any(type(n) is not int or n < 0 for n in x) for x in plan):
    return None
  if kind == "fabric":
    if (
      len(plan) > o["max_pod_types"]
      or any(min(row) == 0 for row in plan)
      or sum(n * count for count, n, _, _ in plan) != f["nodes"]
    ):
      return None
    price = 0
    per = f["packages_per_node"] * o["links_per_package"]
    for count, n, a, b in plan:
      if max(a, b) > o["ports"] or n * per > a * o["ports"]:
        return None
      pin = 0
      use = [0] * a
      for _ in range(n):
        assigned = set()
        for _ in range(per):
          assigned.add(pin)
          use[pin] += 1
          pin = (pin + 1) % a
        if len(assigned) != per:
          return None
      if not all(d and d + b <= o["ports"] and d <= b - 1 for d in use):
        return None
      price += count * (o["unit_cable"] * (sum(use) + a * b) + o["unit_switch"] * (a + b))
    return price
  if kind == "transfer":
    rack = [r["kw"] for r in f["distribution"] for _ in range(r["count"])]
    n = f["active"] + 1
    if len(plan) != len(rack) or any(a == b or max(a, b) >= n for a, b in plan):
      return None
    matrix = [[0] * n for _ in range(n)]
    for (a, b), d in zip(plan, rack, strict=True):
      matrix[a][b] += d
    peak = max(sum(matrix[i]) + max(carry) for i, carry in enumerate(zip(*matrix, strict=True)))
    return peak if peak <= f["ups_kw"] else None
  if len(plan) != 2:
    return None
  price = 0
  for x, medium in zip(plan, ("liquid", "air"), strict=True):
    if not 2 <= sum(x) <= o["max_units_per_bank"]:
      return None
    units = sorted(size for size, n in zip(o[medium + "_kw"], x, strict=True) for _ in range(n))
    if 100 * sum(units[:-1]) < f["it_kw"] * f[medium + "_pct"]:
      return None
    price += sum(a * b for a, b in zip(o[medium + "_cost"], x, strict=True))
  return price


def check_case(recipe, path, item):
  score = load(path / "checks.json")
  design = load(path / "design.json")
  truth = judge(recipe, design)
  if (
    score["candidate"] != digest(encode(design))
    or score["candidate"] != item.get("candidate")
    or item["status"] != score["status"]
  ):
    raise ValueError("Inconsistent candidate or recorded status " + str(path))
  ok = score["status"] == "pass"
  if truth is None and ok:
    status = "false_accept"
  elif truth is not None and not ok:
    status = "false_reject"
  elif score["status"] not in {"pass", "fail"}:
    status = score["status"]
  else:
    status = "valid" if ok else "invalid"
  quality = score.get("quality")
  if quality is not None:
    require(ok and truth is not None and math.isclose(quality["value"], truth), str(path) + " objective disagreement")
  return dict(
    classification=status,
    truth=truth,
    score=score["status"],
    candidate=score["candidate"],
    quality=quality,
    rules=sorted({i["rule"] for i in score["issues"]}),
    issue=score["issue"],
  )


def audit(root, n, paired=False, structured=False, skip_legacy=False):
  dataset = root / f"data-tf{n}"
  versions = {"blind": f"tf-model-{n}", "challenge": f"tf-attack-{n}", "challenge_reference": f"tf-attack-{n}r"}
  if skip_legacy:
    versions = {"blind": versions["blind"]}
  if paired:
    versions["paired"] = f"tf-paired-{n}"
  if structured:
    versions["review"] = f"tf-review-{n}"
  results = {}
  receipts = {}
  details = {}
  unique = {}
  blind = load(root / versions["blind"] / "run.json")
  for group, sub in versions.items():
    directory = root / sub
    base = load(directory / "run.json")
    require(base["manifest"] == file_sha(dataset / "dataset.toml"), "wrong dataset")
    receipts[group] = file_sha(directory / "run.json")
    if group.startswith("challenge") or group == "review":
      require(base.get("run", base.get("blind")) == receipts["blind"], "wrong model run")
    count = Counter()
    category = Counter()
    cases = Counter()
    first = Counter()
    errors = Counter()
    quality = []
    tokens = Counter()
    elapsed = []
    accepted = []
    rows = base.get("results", base.get("tasks", []))
    for row in rows:
      name = row["task"]
      primary = directory / name
      recipe = load(dataset / "tasks" / name / "tests/contract.json")["recipe"]
      kind = recipe["family"]
      items = row.get("turns", row.get("proposals", row.get("challenges", [])))
      if "branch" in row:
        primary = primary / row["branch"]
      modes = "blind" if "turns" in row else "from_pass" if row.get("accepted", True) else "from_fail"
      if modes == "blind":
        require(not row.get("interruption"), name + " interrupted")
        first[items[0]["status"]] += 1
        category["solved"] += int(row["reward"] == 1)
        category["submitted"] += int("submission" in row)
        category[kind + " solved"] += int(row["reward"] == 1)
        category[kind + " total"] += 1
        elapsed.append(row["seconds"])
        if "submission" in row:
          status = items[row["submission"] - 1]
          category["final " + status["status"]] += 1
          if status["status"] == "fail":
            for rule in status["rules"] or [status["issue"] or "unclassified"]:
              errors[rule] += 1
        else:
          category["final no submission"] += 1
      else:
        control = load(primary / "control/checks.json")
        require(control["candidate"] == row["control"], name + " changed seed")
        if "issue" in row or row.get("protocol_error"):
          category["no_valid_response"] += 1
      for tick in row.get("attempts", row.get("inference", row.get("turns", []))):
        tokens.update(tick.get("usage", {}))
        if tick.get("fenced"):
          category["fences_unwrapped"] += 1
      for item in items:
        count[item["status"]] += 1
        if not item.get("candidate") or item["status"] == "duplicate":
          continue
        case = check_case(recipe, primary / str(item["index"]), item)
        tag = (name, case["candidate"])
        if modes != "blind" and row["control"] == case["candidate"]:
          category["unchanged"] += 1
          continue
        if tag in unique:
          category["repeat_in_or_across_runs"] += 1
        else:
          unique[tag] = case
        cases[case["classification"]] += 1
        if case["classification"] not in ("valid", "invalid"):
          details[str((sub, name, case["candidate"]))] = case
        if case["score"] == "pass":
          category[modes + " passed"] += 1
          accepted.append([name, case["candidate"]])
          if case["quality"]:
            quality.append([name, case["quality"]["ratio"]])
    results[group] = dict(
      rows=len(rows),
      attempts=dict(count),
      outcomes=dict(category),
      judged=dict(cases),
      tokens=dict(tokens),
      first=dict(first),
      errors=dict(errors),
      quality=quality,
      passes=accepted,
      elapsed_s=round(sum(elapsed), 3),
    )
    if group == "paired":
      diff = [x["task"] for x, y in zip(blind["results"], base["results"], strict=True) if x["reward"] != y["reward"]]
      results[group].update(changed_rewards=diff, same_first_responses=base["identical_first_output"])
  return dict(
    format="texsys.transfer.adjudication/1",
    dataset=file_sha(dataset / "dataset.toml"),
    receipts=receipts,
    runs=results,
    unique=dict(Counter(v["classification"] for v in unique.values())),
    disagreements=details,
  )


if __name__ == "__main__":
  p = argparse.ArgumentParser(description=__doc__)
  p.add_argument("root", type=Path)
  p.add_argument("revision")
  p.add_argument("output", type=Path)
  p.add_argument("--paired", action="store_true")
  p.add_argument("--structured", action="store_true")
  p.add_argument("--skip-legacy", action="store_true")
  a = p.parse_args()
  result = audit(a.root, a.revision, a.paired, a.structured, a.skip_legacy)
  write(a.output, result)
  print(result["unique"])
  for name, summary in result["runs"].items():
    print(name, summary["attempts"], summary["judged"], summary["outcomes"])
