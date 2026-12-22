"""Replay registered strategies and counterfactuals over a complete prior library. No model invocation."""

from argparse import ArgumentParser
from pathlib import Path
from time import monotonic
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import decision_archive as archive  # noqa:E402
from decision_archive import check, pin, emit, digest  # noqa:E402
import layout_decisions as layout  # noqa:E402


def modules(family):
  if family == "clearcut":
    study = layout
  else:
    import joint_decisions as study
  return study


def policy(family):
  files = [Path(__file__), archive.HERE / "protocol.md"]
  files.extend(
    Path(m.__file__)
    for m in (archive, archive.rebuild, archive.methods, archive.qualified, modules(family), *archive.ENGINES[family])
  )
  files.extend(archive.BASE / "collection" / n for n in ("pyproject.toml", "uv.lock"))
  return dict(
    format="texsys.decision.audit/1",
    evaluator=family,
    baseline=archive.ANCHOR,
    programs={str(p.relative_to(archive.ROOT)): digest(p.read_bytes()) for p in files},
    budget=dict(cpu_s=2, submissions=1, feedback=0),
  )


def audit(root, family, phase, token):
  t0 = monotonic()
  method = policy(family)
  check(digest(archive.encode(method)) == token, "Unexpected method")
  study = modules(family)
  tasks, entries, table, path, evidence = archive.load_group(root, family, phase)
  former, history = archive.history_for(root, tasks, path)
  indexes = {}
  validated = set()
  if family == "clearcut":
    # Verify every original, including aliases omitted from the representative library.
    for name, (k, r) in entries.items():
      if r["observation"] not in validated:
        f = table[k]["facts"]
        grid = layout.allocation(f)
        layout.compare_grid(grid, f)
        indexes[r["observation"]] = layout.shape(grid)
        validated.add(r["observation"])
      check(indexes[r["observation"]] == r["form"], "Non-representative membership drift")
  else:
    for task in tasks.values():
      check(task.form == study.signature(task.rule), "Unconfirmed transfer signature")
      indexes[pin(task.rule["observed"])] = task.form
  check(all(indexes[row["observation"]] == row["form"] for k, row in entries.values()), "Unaudited records")
  stage = monotonic()
  data = {}
  costs = {}
  for j, (key, t) in enumerate(sorted(tasks.items())):
    optimum = t.verify()
    comparison, clock = archive.compare(t, former.get(key))
    inputs = layout.allocation(t.rule["observed"]) if family == "clearcut" else None
    effects = study.analyse(t, inputs, comparison)
    data[key] = dict(
      class_id=t.form,
      contract=t.profile["digest"],
      observation=pin(t.rule["observed"]),
      certificate=t.ticket["digest"],
      source=t.source,
      best=t.best,
      reference=optimum,
      choices=comparison,
      restrictions=effects,
      traces=former[key]["traces"] if key in former else {},
    )
    costs[key] = clock
    if (j + 1) % 50 == 0:
      print(phase, j + 1, len(tasks), flush=True)
  check(
    len(data) == evidence["representatives"]
    and set(former) <= data.keys()
    and digest(archive.encode(policy(family))) == token,
    "Campaign changed",
  )
  record = dict(
    method=token,
    phase=phase,
    evidence=evidence,
    history=history,
    observations=indexes,
    tasks=data,
    model_calls=0,
    product_release=False,
  )
  return record, dict(total_s=monotonic() - t0, preparation_s=stage - t0, cpu_s=costs, human_seconds=None)


def main():
  p = ArgumentParser(description=__doc__)
  p.add_argument("family", choices=archive.ENGINES)
  p.add_argument("root", type=Path)
  sub = p.add_subparsers(dest="action", required=True)
  sub.add_parser("freeze")
  for name in ("run", "verify"):
    q = sub.add_parser(name)
    q.add_argument("phase", choices=archive.ORDER)
    q.add_argument("--packages", type=Path, default=archive.ROOT / "build/engineering")
    q.add_argument("--expect", required=True)
    if name == "verify":
      q.add_argument("--result", required=True)
  a = p.parse_args()
  home = a.root.resolve() / a.family
  if a.action == "freeze":
    doc = policy(a.family)
    print(emit(home / "method.json", doc))
    return
  check(
    digest(archive.encode(policy(a.family))) == a.expect and archive.sealed(home / "method.json", a.expect),
    "Changed frozen policy",
  )
  result, clock = audit(a.packages.resolve(), a.family, a.phase, a.expect)
  path = home / (a.phase + ".json")
  if a.action == "run":
    ref = emit(path, result)
    tm = emit(home / (a.phase + "-timing.json"), dict(result=ref, **clock))
    print("record", ref, "clock", tm, "elapsed", round(clock["total_s"], 4))
  else:
    check(archive.sealed(path, a.result) == archive.encode(result), "Changed domain or scores")
    print("verified", a.result, len(result["tasks"]))


if __name__ == "__main__":
  main()
