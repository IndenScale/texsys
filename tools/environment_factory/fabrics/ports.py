"""从未标注的原件目录按内容生成双平面端口预留问题，按原名导出已通过的预留表。"""

from argparse import ArgumentParser
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "scoped")]
import fiber_input as reader  # noqa:E402
import plane_study as study  # noqa:E402
import catalogue as batch  # noqa:E402
from catalogue import check, fingerprint, read  # noqa:E402


def policy():
  return batch.policy(reader, study, [Path(__file__)])


def deliver(observation, candidate, hard):
  r = study.recipe(observation["facts"])
  check(
    hard["status"] == "pass"
    and hard["candidate"] == fingerprint(candidate)
    and study.proof.calculate(r, candidate) == hard["quality"]["value"],
    "Unverified reservation",
  )
  plan = candidate["plan"]
  assignments = {"A": [], "B": []}
  used = set()
  for j, ((speeds, n), blocks) in enumerate(zip(r["observed"]["classes"], observation["names"], strict=True)):
    a, b = plan[j * 2 : j * 2 + 2]
    check(len(blocks) == n and a + b <= n, "Unavailable group")
    for i, names in enumerate(blocks[: a + b]):
      rows = []
      for name, rate in zip(names, speeds, strict=True):
        check(name not in used, "Repeated termination")
        used.add(name)
        rows.append(dict(name=name, gbps=rate))
      assignments["A" if i < a else "B"].append(dict(group=j + 1, members=rows))
  sheets = {}
  cost = 0
  for plane, rows in assignments.items():
    rates = [sum(link["gbps"] for link in row["members"]) for row in rows]
    ends = sum(len(row["members"]) for row in rows)
    nominal = sum(rates)
    after = min(nominal - q for q in rates)
    check(ends <= 24 and nominal >= 200 and after >= 100, "Schedule failed outage accounting")
    cost += ends * 100 + nominal
    sheets[plane] = dict(ends=ends, normal_gbps=nominal, remaining_gbps=after, blocks=rows)
  check(cost == hard["quality"]["value"], "Schedule does not realize objective")
  return dict(
    kind=r["observed"]["kind"],
    planes=sheets,
    provisioning_index=cost,
    decision=hard["digest"],
    observation=fingerprint(observation),
    product_release=False,
  )


def cli(args=None):
  parser = ArgumentParser(description=__doc__)
  task = parser.add_subparsers(dest="action", required=True)
  task.add_parser("freeze")
  for mode in ("build", "verify", "pack", "score"):
    p = task.add_parser(mode)
    p.add_argument("out", type=Path)
    p.add_argument("--raw", type=Path, action="append", required=True)
    p.add_argument("--missing", type=Path, help="缺件组列表，项目为 分片目录名/组目录名")
    if mode == "build":
      p.add_argument("--reader", type=Path, required=True)
      p.add_argument("--engine", required=True)
      p.add_argument("--reuse", type=Path)
      p.add_argument("--prior")
    else:
      p.add_argument("--expect", required=True)
    if mode == "score":
      p.add_argument("group")
      p.add_argument("candidate", type=Path)
    if mode == "pack":
      p.add_argument("dest", type=Path)
  a = parser.parse_args(args)
  api = sys.modules[__name__]
  if a.action == "freeze":
    print(fingerprint(policy()))
    return 0
  roots = {p.absolute().name: p.absolute() for p in a.raw}
  check(len(roots) == len(a.raw), "Repeated shard name")
  missing = read(a.missing) if a.missing else []
  check(
    type(missing) is list and all(type(k) is str for k in missing) and len(set(missing)) == len(missing),
    "Ambiguous missing file ledger",
  )
  if a.action == "build":
    check(bool(a.reuse) == bool(a.prior), "Both previous path and digest required")
    tools = batch.material.regular(a.reader)
    print(batch.build(roots, missing, a.out, api, tools, a.engine, (a.reuse, a.prior) if a.reuse else None))
    return 0
  if a.action == "score":
    result = batch.score(roots, missing, a.out, a.expect, api, a.group, a.candidate)
    print(json.dumps(result, sort_keys=True, ensure_ascii=False, allow_nan=False))
    return batch.lib.batches.status_exit_code(result["status"])
  g, stamp, _, _, receipt = batch.trusted(a.out, a.expect, policy(), study, (roots, missing))
  if a.action == "pack":
    check(stamp["summary"]["records"] > 0, "Empty collection")
    batch.lib.batches.separate(a.out, a.dest)
    for root in roots.values():
      batch.lib.batches.separate(root, a.dest)
    a.dest.mkdir(parents=True, exist_ok=True)
    batch.trial_set.archive(g.restored(stamp), g, stamp, "planes", a.dest)
  print(json.dumps(receipt, sort_keys=True))
  return 0


if __name__ == "__main__":
  raise SystemExit(cli())
