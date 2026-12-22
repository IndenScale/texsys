"""重建 DC05 和 DC06 双柜虚拟联动研究，按冻结工况判定并重放整包。"""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from texsys.evidence import file_digest, write_json
from texsys.status import status_exit_code
from unit_coupling import basis, views
from unit_coupling.audit import assess
from unit_coupling.capacity import explore
from unit_coupling.network import Loop
from unit_coupling.simulation import simulate
from unit_coupling.summary import summary, report
from unit_coupling.timeline import chart


def run_all(ctx, root):
  loops = {}
  result = {}
  (root / "traces").mkdir()

  def run(scenario, step, mesh):
    active = scenario.get("active", "XDU-01")
    if (active, mesh) not in loops:
      loops[active, mesh] = Loop(ctx, active, mesh)
    return simulate(ctx, scenario, step=step, mesh=mesh, loop=loops[active, mesh])

  for case in ctx["e10"]["scenarios"]:
    nominal = run(case, 0.25, 1)
    coarse = run(case, 0.50, 1)
    refined = run(case, 0.25, 2)
    audit = assess(ctx, case, nominal, coarse, refined)
    name = case["id"]
    views.trace(root, nominal)
    if name == "hidden":
      (root / "D16.svg").write_text(chart(ctx, nominal, audit), encoding="utf-8")
    seq = nominal.pop("trace")
    result[name] = {
      **nominal,
      "scenario": case,
      "samples": len(seq),
      "visited": sorted({r["state"] for r in seq}),
      "trace_digest": file_digest(root / "traces" / (name + ".csv")),
      "audit": audit,
      "check_runs": [
        {
          "step_s": r["step_s"],
          "mesh": r["mesh"],
          "samples": len(r["trace"]),
          "states": r["states"],
          "balance": r["balance"],
          "truncated": r["truncated"],
        }
        for r in (coarse, refined)
      ],
    }
  write_json(
    root / "working-points.json", {key: [*loop.ops.values()] for (key, mesh), loop in loops.items() if mesh == 1}
  )
  write_json(root / "cases.json", result)
  return result


def generate(project, root):
  src = basis.snapshot(project)
  root.mkdir(parents=True, exist_ok=False)
  ctx = basis.prepare(project, root, src)
  views.control(root, ctx)
  views.tests(root, ctx)
  results = run_all(ctx, root)
  ledger = basis.ledger(ctx, root, results)
  write_json(root / "mdr.json", ledger)
  write_json(root / "basis.json", {"inputs": src, "input_digest": ctx["digest"], "verification": ctx["checks"]})
  result = summary(ctx, results, ledger)
  sweep = explore(ctx)
  write_json(root / "sensitivity.json", sweep)
  (root / "review.md").write_text(report(ctx, results, result, sweep), encoding="utf-8")
  if basis.snapshot(project) != src:
    raise ValueError("运行中工程、控制、原件或校审输入发生变化")
  result["files"] = basis.design.row._files(root)
  write_json(root / "summary.json", result)
  return result


def verify(project, root):
  if root.is_symlink() or not root.is_dir():
    raise ValueError("重放需要完整证据目录")
  before = basis.design.row._files(root)
  with TemporaryDirectory() as tmp:
    fresh = Path(tmp) / "fresh"
    result = generate(project, fresh)
    after = basis.design.row._files(fresh)
  if before != basis.design.row._files(root):
    raise ValueError("重放期间原记录变动")
  delta = [k for k in sorted(before.keys() | after.keys()) if before.get(k) != after.get(k)]
  if delta:
    return {"status": "indeterminate", "replay": "mismatch", "changed": delta, "engineering_release": False}
  return {**result, "replay": "identical"}


def main():
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--project", "-p", type=Path, default=basis.DEFAULT)
  mode = parser.add_mutually_exclusive_group(required=True)
  mode.add_argument("--output", type=Path)
  mode.add_argument("--verify", type=Path)
  args = parser.parse_args()
  project = args.project.resolve()
  try:
    result = verify(project, args.verify) if args.verify else {**generate(project, args.output), "replay": "created"}
    brief = {k: v for k, v in result.items() if k not in ("files", "decisions", "mdr", "authority", "coverage")}
  except (FileNotFoundError, KeyError) as exc:
    brief = {"status": "indeterminate", "missing": str(exc), "engineering_release": False}
  except Exception as exc:
    brief = {"status": "error", "error": f"{type(exc).__name__}: {exc}", "engineering_release": False}
  print(json.dumps(brief, ensure_ascii=False))
  return status_exit_code(brief["status"])


if __name__ == "__main__":
  raise SystemExit(main())
