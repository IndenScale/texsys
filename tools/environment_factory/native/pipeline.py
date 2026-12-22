"""Freeze the KiCad observation bridge and test transfer to the unchanged task engine."""

from __future__ import annotations
import argparse
from collections import Counter
from pathlib import Path
import sys
from time import perf_counter

from read_boards import ROOT, STUDY, environment, file_hash

sys.path.insert(0, str(ROOT / "tools/environment_factory"))
from intake import configure, write  # noqa: E402

configure()
from circuits import drc_gate, observable  # noqa: E402
from issue import issue, fingerprint  # noqa: E402
from texsys.environments.contracts import Outside  # noqa: E402
from texsys.strict_json import load  # noqa: E402


def freeze():
  previous = load(ROOT / "benchmarks/transfer/evidence/transfer-5/freeze.json")
  known = previous["generator"]
  for name, value in known.items():
    if file_hash(ROOT / name) != value:
      raise ValueError("Frozen generator changed " + name)
  return dict(
    format="texsys.native.bridge/1",
    environment=environment(),
    base=known,
    bridge={
      str(p.relative_to(ROOT)): file_hash(p)
      for p in [
        Path(__file__).resolve(),
        ROOT / "tools/environment_factory/issue.py",
        Path(__file__).parent.resolve() / "circuits.py",
      ]
    },
  )


def run(work, collection, out, group, authority=None):
  start = perf_counter()
  version = freeze()
  if group != "M" and authority is None:
    raise ValueError("Holdout requires a prior seal")
  if authority is not None and version != load(authority):
    raise ValueError("Unfrozen generator")
  doc = load(STUDY / "sources.json")
  observed = load(collection / "readback.json")
  if (
    observed["environment"] != file_hash(collection / "environment.json")
    or observed["sources"] != file_hash(STUDY / "sources.json")
    or version["environment"] != load(collection / "environment.json")
  ):
    raise ValueError("Untrusted readback")
  subjects = {k: v for k, v in doc["subjects"].items() if k.startswith(group)}
  if not subjects or subjects.keys() != observed["items"].keys():
    raise ValueError("Incomplete set")
  out.mkdir(exist_ok=False, parents=True)
  write(out / "freeze.json", version)
  rows = {}
  for key, item in subjects.items():
    where = collection / key
    original = observed["items"][key]
    t = perf_counter()
    row = dict(
      stage="unsupported",
      label=item["label"],
      origin=item.get("origin"),
      tasks={},
      qa={},
      extensions={},
      blockers=[],
      native_s=original.get("wall_s"),
    )
    rows[key] = row
    if original["status"] != "read":
      row.update(stage=original["status"], blockers=["native_load"], exit=original.get("exit"))
      continue
    report = load(where / "report.json", max_bytes=48 * 1024**2)
    if (
      file_hash(work / "boards" / (key + ".kicad_pcb")) != report["source"]
      or report["source"] != original["source"]
      or report["source"] != item["seal"]
      or original["files"] != {f.name: file_hash(f) for f in where.iterdir()}
    ):
      raise ValueError("Material changed " + key)
    row.update(
      placed=len(report["placement"]),
      classified=len(report["matrix"]["switches"]),
      native=drc_gate(report),
      drc=report.get("drc"),
      exports=report["export"]["code"],
    )
    try:
      facts, evidence = observable(report)
      row.update(contacts=len(evidence["contacts"]), shape=[len(a) for a in evidence["banks"]])
      row.update(issue(out / key, item, facts, evidence, fingerprint(version)))
    except Outside as err:
      row["blockers"].append(str(err))
    row["wall_ms"] = round((perf_counter() - t) * 1000, 4)
  semantic = {
    key: {k: v for k, v in row.items() if not k.endswith("_ms") and not k.endswith("_s")} for key, row in rows.items()
  }
  counts = Counter(row["stage"] for row in rows.values())
  if version != freeze():
    raise ValueError("Snapshot changed")
  verdict = dict(
    format="texsys.native.transfer/1",
    group=group,
    selected="all",
    subjects=rows,
    counts=dict(counts),
    semantic_digest=fingerprint(semantic),
    frozen=fingerprint(version),
    observations=file_hash(collection / "readback.json"),
    products=len(rows),
    products_released=0,
    logical=sum(bool(row["tasks"]) for row in rows.values()),
    native_clean=sum(row.get("native") == "pass" and bool(row["tasks"]) for row in rows.values()),
    wall_s=round(perf_counter() - start, 5),
    native_wall_s=observed["wall_s"],
  )
  write(out / "report.json", verdict)
  print(group, counts, verdict["logical"], verdict["native_clean"], verdict["semantic_digest"])
  return int(bool(counts["quarantine"] or counts["error"]))


if __name__ == "__main__":
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--freeze", type=Path)
  parser.add_argument("--work", type=Path)
  parser.add_argument("--collection", type=Path)
  parser.add_argument("--out", type=Path)
  parser.add_argument("--group", choices=["M", "N"])
  parser.add_argument("--authority", type=Path)
  a = parser.parse_args()
  if a.freeze:
    write(a.freeze, freeze())
  else:
    raise SystemExit(run(a.work, a.collection, a.out, a.group, a.authority))
