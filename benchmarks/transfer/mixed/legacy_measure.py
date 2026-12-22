"""Only for measurement. The old generator never reads a group label or outcome table."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter, defaultdict
import json
from pathlib import Path
from statistics import median
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from before import PANEL, ENGINE, lib, partition  # noqa:E402

check = lib.check
pipeline = lib.dossier.pipeline


def read(p):
  return json.loads(p.read_bytes())


def summarize(items):
  states = Counter()
  reasons = Counter()
  for v in items:
    states[v["state"]] += 1
    if not v["tasks"]:
      reasons.update(set(v["issues"]))
  cost = [v["wall_ms"] for v in items if v["files"]]
  return dict(
    groups=len(items),
    identities=len({v["identity"] for v in items}),
    received=sum(bool(v["files"]) for v in items),
    files=sum(v["files"] for v in items),
    recognized=sum(bool(v["recognized"]) for v in items),
    observed=sum(bool(v["observed"]) for v in items),
    verified=sum(bool(v["verified"]) for v in items),
    released=sum(bool(v["tasks"]) for v in items),
    representative_groups=sum(v["primary_copy"] for v in items),
    instances=sum(len(v["tasks"]) for v in items),
    classes=len({t for v in items for t in v["tasks"].values()}),
    decisions=dict(states),
    blocked=dict(reasons),
    median_read_and_qa_ms=round(median(cost), 4) if cost else None,
  )


def run(dest, split, expected):
  panel = dest / "panel"
  path = dest / ("legacy-" + split)
  check(
    lib.file_sha(panel / "pool.json") == PANEL and lib.file_sha(path / "receipt.json") == expected,
    "Prior evidence changed",
  )
  registry = read(panel / "pool.json")
  run = read(path / "receipt.json")
  summary = run["summary"]
  check(
    run["panel"] == PANEL
    and run["split"] == split
    and run["repeat"]["content"] == summary["content"]
    and summary["engine"] == ENGINE == lib.fingerprint(pipeline.freeze()),
    "Incompatible generator",
  )
  src = panel / "raw" / split
  data = partition.verify(src, path / "eligible", read(panel / (split + "-inventory.json")))
  archive = path / "archive"
  release = pipeline.read_receipt(archive, summary["content"])
  index = read(release / "inputs.json")
  check(index == pipeline.discover(data)[1], "Release is detached")
  info = read(release / "compiled/report.json")["subjects"]
  elapsed = read(archive / "timings.json")["units"]
  tasks = read(release / "tasks.json")["items"]
  check(summary["harbor"] and summary["variants"] == len(tasks), "Missing task package")
  units = defaultdict(list)
  for name, d in index["entries"].items():
    units[name.split("/")[0]].append(d["subject"])
  held = defaultdict(list)
  for name, d in read(panel / (split + "-inventory.json"))["held"].items():
    held[name.split("/")[0]].append(d["reason"])
  records = {}
  for k, meta in registry["records"].items():
    if meta["split"] != split:
      continue
    ids = sorted(set(units[k]))
    rows = [info[key] for key in ids]
    accepted = {key + "/" + tag for key in ids for tag in info[key]["tasks"]}
    codes = {tag: tasks[tag]["representative"] for tag in sorted(accepted)}
    for tag, token in codes.items():
      task = tasks[tag]
      check(
        task["source"] in meta["members"]
        and tasks[token]["representative"] == token
        and (release / "harbor" / task["track"] / "tasks" / task["task"] / "task.toml").is_file(),
        "Uncovered task",
      )
    verdicts = {r["admission"] for r in rows}
    blockers = [s for r in rows for s in r["blockers"]] + held[k]
    if not meta["members"]:
      blockers.append("no_scoped_input")
    state = next((i for i in ("error", "fail", "pass") if i in verdicts), "indeterminate")
    records[k] = dict(
      kind=meta["kind"],
      identity=meta["identity"],
      state=state,
      files=len(meta["members"]),
      units=ids,
      recognized=sum(r["medium"] not in {"unrecognized", "unknown", "ambiguous_json"} for r in rows),
      observed=sum(bool(r["observations"]) for r in rows),
      verified=sum(r["stage"] == "verified" for r in rows),
      tasks=codes,
      primary_copy=any(key == value for key, value in codes.items()),
      issues=sorted(set(blockers)),
      wall_ms=round(sum(elapsed[key]["wall_ms"] for key in ids), 5),
    )
  check(set().union(*[set(row["tasks"]) for row in records.values()]) == tasks.keys(), "Unassigned task")
  totals = summarize(list(records.values()))
  breakdown = {
    name: summarize([v for v in records.values() if v["kind"] == name])
    for name in sorted({v["kind"] for v in records.values()})
  }
  result = dict(
    format="texsys.portfolio.legacy/1",
    engine=ENGINE,
    panel=PANEL,
    raw=expected,
    measure=lib.file_sha(Path(__file__)),
    receipt=run,
    summary=totals,
    breakdown=breakdown,
    records=records,
  )
  output = dest / ("legacy-" + split + ".json")
  if output.exists():
    check(result == read(output), "Changed legacy outcome")
  else:
    lib.write(output, result)
  print(lib.file_sha(output), totals)
  for name, v in breakdown.items():
    print(
      name,
      v["observed"],
      v["released"],
      v["groups"],
      v["classes"],
      sorted(v["blocked"].items(), key=lambda pair: -pair[1])[:3],
    )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("dest", type=Path)
  p.add_argument("split", choices=("dev", "reserve", "shadow"))
  p.add_argument("expected")
  a = p.parse_args()
  run(a.dest.resolve(), a.split, a.expected)
