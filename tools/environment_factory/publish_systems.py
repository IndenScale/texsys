"""Materialize tasks over a sealed batch of structured submissions. No product-specific code or annotation."""

from __future__ import annotations
import argparse
from collections import Counter
from pathlib import Path
from time import perf_counter

from intake import ROOT, STUDY, file_sha, configure, write

configure()
from issue import issue, fingerprint  # noqa: E402
from system_records import Frame, Unresolved, materialize  # noqa: E402
from texsys.strict_json import load  # noqa: E402

EXPERIMENT = STUDY / "structured"


def freeze():
  generator = load(STUDY / "evidence/transfer-5/freeze.json")["generator"]
  for name, value in generator.items():
    if file_sha(ROOT / name) != value:
      raise ValueError("Generator changed " + name)
  extra = [
    EXPERIMENT / k
    for k in (
      "profile.toml",
      "protocol.md",
      "sampling.md",
      "pyproject.toml",
      "uv.lock",
      "revisions.json",
      "collect.py",
      "sources.json",
    )
  ]
  extra.extend(
    [
      Path(__file__).resolve().with_name(k)
      for k in ("system_records.py", "allocation.py", "issue.py", "publish_systems.py")
    ]
  )
  return dict(
    format="texsys.training.inventory/1",
    parent=generator,
    bridge={str(p.relative_to(ROOT)): file_sha(p) for p in extra},
  )


def one(corpus, item, code, profile, out, pin, checked):
  seal = item["system"]
  path = corpus / "systems" / (code + ".json")
  log = item["run"]
  mark = perf_counter()
  if file_sha(path) != seal["seal"]:
    raise ValueError("Unbound declaration")
  raw = path.read_bytes()
  observed = None
  if checked and log and log.get("seal"):
    logfile = corpus / "logs" / (code + ".txt")
    if file_sha(logfile) != log["seal"] or logfile.stat().st_size != log["size"]:
      raise ValueError("Wrong run evidence")
    observed = logfile.read_bytes()
  row = dict(
    stage="unsupported",
    label=code,
    blockers=[],
    tasks={},
    qa={},
    extensions={},
    bytes=len(raw),
    log_bytes=len(observed or b""),
  )
  try:
    decision, facts, evidence = materialize(profile, raw, item, observed)
  except Unresolved as exc:
    row.update(stage="partial", blockers=[str(exc)])
  except ValueError as exc:
    row.update(
      stage="error", blockers=["syntax" if not str(exc).startswith("Duplicate JSON field:") else "duplicate_field"]
    )
  else:
    row.update(**decision)
    row["label"] = decision["fields"]["owner"] + " / " + decision["fields"]["model"]
    row["read_ms"] = (perf_counter() - mark) * 1000
    if "blocker" in decision:
      row["blockers"].append(decision["blocker"])
      if decision["blocker"] != "no_multi_node_problem":
        row["stage"] = "quarantine"
      write(out / code / "disposition.json", evidence)
    else:
      row.update(
        issue(out / code, dict(label=row["label"], origin=seal["origin"], seal=seal["seal"]), facts, evidence, pin)
      )
  total = round((perf_counter() - mark) * 1000, 4)
  row.setdefault("read_ms", total)
  row.update(wall_ms=total)
  return row


def run(corpus, version, out, authority=None, checked=True):
  snapshot = freeze()
  if (version != "5.1" and not authority) or (authority and snapshot != load(authority)):
    raise ValueError("Holdout requires a prior signed-off snapshot")
  source = load(EXPERIMENT / "sources.json")
  if any(file_sha(EXPERIMENT / k) != v for k, v in source["program"].items()):
    raise ValueError("Stale source sweep")
  expected = load(EXPERIMENT / "revisions.json")
  summary = {k: v for k, v in source["subjects"].items() if v["version"] == version}
  if not summary or any(v["revision"] != expected[version] for v in summary.values()):
    raise ValueError("Incorrect Git scope")
  profile = Frame.read(EXPERIMENT / "profile.toml")
  out.mkdir(parents=True, exist_ok=False)
  write(out / "freeze.json", snapshot)
  pin = fingerprint(snapshot)
  start = perf_counter()
  rows = {}
  for key, item in sorted(summary.items()):
    if not key.startswith("V") or not key[1:].isascii() or not key[1:].isdigit():
      raise ValueError("Invalid source ID")
    rows[key] = one(corpus, item, key, profile, out, pin, checked)
  elapsed = perf_counter() - start
  semantic = {k: {n: v for n, v in r.items() if not n.endswith("_ms")} for k, r in rows.items()}
  if freeze() != snapshot:
    raise ValueError("Changed verification scope")
  counts = Counter(r["stage"] for r in rows.values())
  doc = dict(
    format="texsys.structured.inventory/1",
    selected="all",
    frozen=pin,
    version=version,
    channel="paired" if checked else "declaration",
    semantic_digest=fingerprint(semantic),
    subjects=rows,
    counts=dict(counts),
    products=len(rows),
    released=0,
    tasks=sum(len(r["tasks"]) for r in rows.values() if r["stage"] == "verified"),
    observations=dict(Counter(r.get("comparison", "untyped") for r in rows.values())),
    wall_s=round(elapsed, 6),
  )
  write(out / "report.json", doc)
  print(
    version,
    doc["channel"],
    counts,
    doc["tasks"],
    doc["observations"],
    doc["wall_s"],
    doc["semantic_digest"],
    flush=True,
  )


if __name__ == "__main__":
  p = argparse.ArgumentParser(description=__doc__)
  p.add_argument("--freeze", type=Path)
  p.add_argument("--authority", type=Path)
  p.add_argument("--corpus", type=Path)
  p.add_argument("--out", type=Path)
  p.add_argument("--version", choices=list(load(EXPERIMENT / "revisions.json")))
  p.add_argument("--declaration", action="store_true")
  a = p.parse_args()
  if a.freeze:
    write(a.freeze, freeze())
  else:
    run(a.corpus, a.version, a.out, a.authority, not a.declaration)
