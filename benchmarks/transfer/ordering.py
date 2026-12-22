"""Does list order change a generated algorithm's outcome on the same physical problem?

No additional product is counted. Transform the public view only, invert the action
and use the original authority as well as an independent judge of the permuted graph.
"""

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
import copy
from pathlib import Path
from random import Random

from reuse import assignment, digest, encode, evaluate, file_sha, judge, load, program, seeds, write


def permute(record, mode, seed):
  data = copy.deepcopy(record)
  is_frame = data["kind"] == "fixture"
  if not is_frame and data["kind"] != "diagnose":
    raise ValueError("not an indexed plan")
  scope = data["observed"] if is_frame else data["study"]
  key = "sites" if is_frame else "probes"
  order = list(range(len(scope[key])))
  if mode == "shuffle":
    Random(seed).shuffle(order)
  elif mode == "reverse":
    order.reverse()
  elif mode != "repeat":
    raise ValueError("unknown transform")
  scope[key] = [scope[key][i] for i in order]
  plan = data["initial"]["plan"]
  if is_frame:
    data["initial"]["plan"] = [plan[i] for i in order]
  else:
    data["initial"]["plan"] = [order.index(i) for i in plan]
  return data, order


def inverse(kind, design, order):
  alternate = copy.deepcopy(design)
  plan = design.get("plan") if isinstance(design, dict) else None
  if not isinstance(plan, list):
    return alternate
  if kind == "fixture" and len(plan) == len(order):
    for i, p in enumerate(order):
      alternate["plan"][p] = plan[i]
  if kind == "diagnose":
    alternate["plan"] = [order[i] if type(i) is int and i in range(len(order)) else i for i in plan]
  return alternate


def execute(key, info, program_code, mode, image, out):
  signature, contract, record, _ = info
  data, order = permute(record, mode, signature)
  row = dict(order=digest(encode(order)), record=digest(encode(data)))
  try:
    _, candidate = program.sandbox(program_code, data, image)
  except (ValueError, TypeError, RecursionError, UnicodeError, OverflowError) as exc:
    return dict(row, status="action_error", error=type(exc).__name__)
  variant = dict(contract["recipe"], observed=data["observed"], study=data["study"])
  objective = judge(variant, candidate)
  normalized = inverse(data["kind"], candidate, order)
  result = evaluate(contract, encode(normalized))
  if (
    (objective is not None) != bool(result["reward"])
    or objective != judge(contract["recipe"], normalized)
    or objective is not None
    and objective != result["quality"]["value"]
  ):
    raise ValueError((key, mode, "permutation disagrees"))
  write(out / mode / key / "design.json", normalized)
  return dict(row, status=result["status"], objective=objective, candidate=result["candidate"], score=result["digest"])


def run(args):
  image = program.runtime()
  frozen = load(args.report)
  algorithms = seeds(args.traces, image)
  study = assignment(args.studies)
  tasks = frozen["tasks"]
  measure = load(args.measure)["runs"][args.revision]
  if tasks.keys() != study.keys() or any(
    frozen["seeds"][k]["signature"] != v["signature"] for k, v in algorithms.items()
  ):
    raise ValueError("wrong seed set")
  groups = defaultdict(list)
  for key in sorted(tasks):
    if tasks[key]["contract"] != study[key][0]:
      raise ValueError("study drift")
    groups[measure["equivalents"].get(key, key)].append(key)
  population = sorted(
    v[0]
    for v in groups.values()
    if all(tasks[k]["section"] == "external" for k in v) and tasks[v[0]]["kind"] in ("diagnose", "fixture")
  )
  transforms = ["repeat", "reverse", "shuffle"]
  report = dict(
    format="texsys.transfer.order/1",
    input=file_sha(args.report),
    measure=file_sha(args.measure),
    runner=file_sha(Path(__file__)),
    transforms=transforms,
    seed="contract digest",
    representatives=population,
  )
  out = args.out
  out.mkdir(parents=True, exist_ok=False)
  write(out / "freeze.json", report)
  ledger = defaultdict(dict)
  requests = [(k, t) for k in population for t in transforms]

  def call(pair):
    k, t = pair
    return execute(k, study[k], algorithms[tasks[k]["kind"]]["code"], t, image, out)

  with ThreadPoolExecutor(max_workers=args.threads) as pool:
    for n, ((k, t), result) in enumerate(zip(requests, pool.map(call, requests), strict=True), 1):
      ledger[k][t] = result
      if n % 200 == 0:
        print(n, flush=True)
  counts = defaultdict(Counter)
  for k, rows in ledger.items():
    before = tasks[k]
    c = counts[before["kind"]]
    c["n"] += 1
    c["original_pass"] += int(before["status"] == "pass")
    c["repeat_different"] += int(
      before["status"] != rows["repeat"]["status"] or before.get("candidate") != rows["repeat"].get("candidate")
    )
    status = {r["status"] for r in rows.values()}
    c["all_pass"] += int(status == {"pass"})
    c["changed_feasibility"] += int(len(status) > 1 and "pass" in status)
    c["changed_cost_if_always_pass"] += int(status == {"pass"} and len({x["objective"] for x in rows.values()}) > 1)
    for mode, x in rows.items():
      c[mode + " " + x["status"]] += 1
  write(out / "report.json", dict(report, counts=dict(counts), results=dict(ledger)))
  print({k: dict(v) for k, v in counts.items()})


if __name__ == "__main__":
  p = argparse.ArgumentParser(description=__doc__)
  p.add_argument("out", type=Path)
  p.add_argument("report", type=Path)
  p.add_argument("measure", type=Path)
  p.add_argument("--traces", type=Path, nargs=2, required=True)
  p.add_argument("--studies", type=Path, nargs="+", required=True)
  p.add_argument("--revision", default="v5")
  p.add_argument("--threads", type=int, choices=(1, 2, 3, 4), default=2)
  run(p.parse_args())
