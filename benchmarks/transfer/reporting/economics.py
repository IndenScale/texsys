"""Replay accounting of every measured material insertion, including insertions yielding no task."""

from __future__ import annotations
from collections import Counter
from pathlib import Path
from statistics import median
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from trials import Evidence, demand, digest  # noqa:E402

POLICY = "sha256:0d6a8d121810aca85f17999e82e33770e63d25115f6aa40cc8173f02b2c32437"


def summarize(rows):
  def times(series, field):
    return [r[series][field] + r["copy_ms"] for r in rows]

  old = times("existing", "full_ms")
  new = times("revised", "full_ms")
  zip_only = times("revised", "ready_ms")
  demand(rows and min(*old, *new, *zip_only) > 0, "Unmeasured costs")
  return dict(
    n=len(rows),
    counts=dict(Counter(r["status"] for r in rows)),
    faster=sum(a > b for a, b in zip(old, new, strict=True)),
    old_ms=sum(old),
    full_ms=sum(new),
    ready_ms=sum(zip_only),
    median_ms=[median(arr) for arr in (old, new, zip_only)],
    reused=sum((r["revised"]["work"] or {}).get("retained", 0) for r in rows),
    output=sum(r["revised"]["classes"] for r in rows),
  )


def study(ledger, archives=None):
  scope = "transfer-24/"
  policy = ledger.read(scope + "method.json", POLICY)
  spec = ledger.read(scope + "panels.json", policy["sources"])["panels"]
  final = ledger.read(scope + "replay.json")
  demand(final["method"] == POLICY and final["panels"].keys() == spec.keys() == policy["prior"].keys(), "Panel drift")
  summary = {}
  split = {"dev": [], "transfer": []}
  for key, t in spec.items():
    attest = final["panels"][key]
    old = ledger.read(scope + "old/" + key + ".json", policy["prior"][key])
    new = ledger.read(scope + "cost/" + key + ".json", attest["measurement"])
    demand(
      old["key"] == new["key"] == key
      and old["panels"] == new["panels"] == policy["sources"]
      and new["stamp"] == POLICY
      and new["original"] == policy["prior"][key],
      "Panel mismatch",
    )
    demand(old["human_seconds"] is new["human_seconds"] is None, "Human time changed")
    rows = new["measurements"]
    for r, previous in zip(rows, old["rows"], strict=True):
      first, second = r["existing"], r["revised"]
      demand(
        r["label"] == previous["label"]
        and r["status"] == previous["status"]
        and all(previous[m] == first[m] == second[m] for m in ("receipt", "classes", "tasks", "counts", "cached"))
        and not second["counts"].get("error")
        and r["copy_ms"] >= 0,
        "Results diverged",
      )
      ops = second["work"]
      demand(
        (ops is not None and ops["retained"] + ops["minted"] == second["classes"])
        or (ops is None and not second["classes"]),
        "Inconsistent reuse",
      )
    last = rows[-1]["revised"]
    digest_id = attest["archive"]
    demand(
      old["cold"]["receipt"] == new["cold"] == last["receipt"] == attest["exported"]["content"]
      and last["archive"] == digest_id
      and sum(last["counts"].values()) == t["count"],
      "Missing cold replay",
    )
    if archives:
      path = archives / (key + ".zip")
      demand(path.is_file() and not path.is_symlink() and digest(path.read_bytes()) == digest_id, "Artifact differs")
    usable = bool(last["classes"])
    required = {"mode"} if usable else set()
    demand(
      set(attest["rejected"]) == ({"drift", "deleted", "truncated"} | required)
      and attest["exit_code"] == (0 if usable else 3),
      "Controls missing",
    )
    expected = (
      {"reference": "pass", "self_report": "fail", "absent": "indeterminate", "unreadable": "error"} if usable else {}
    )
    demand({k: r["status"] for k, r in attest["probes"].items()} == expected, "Incomplete adversarial score set")
    arrivals = [r for r in rows if r["label"] is not None]
    demand([x["label"] for x in arrivals] == t["arrivals"], "Changed enrollment order")
    split[t["split"]].extend(arrivals)
    batch = summarize(arrivals)
    demand(
      batch["counts"] == new["summary"]["items"]
      and batch["faster"] == new["summary"]["full"]["faster"]
      and batch["median_ms"]
      == [new["summary"][k]["median_ms"] for k in ("existing_full", "revised_full", "revised_ready")],
      "Changed cost summary",
    )
    summary[key] = dict(
      stage=t["split"],
      costs=batch,
      n=t["count"],
      files=t["files"],
      verified=last["counts"].get("pass", 0),
      tasks=last["tasks"],
      classes=last["classes"],
      bytes=last["bytes"],
      expanded=last["expanded"],
      receipt=new["cold"],
      archive=digest_id,
      controls=len(attest["rejected"]),
      scores=len(attest["probes"]),
    )
  totals = {
    k: sum(v[k] for v in summary.values())
    for k in ("n", "files", "verified", "tasks", "classes", "bytes", "expanded", "controls", "scores")
  }
  return dict(
    totals=totals,
    panels=summary,
    costs={**{k: summarize(data) for k, data in split.items()}, "all": summarize(split["dev"] + split["transfer"])},
    human_seconds=None,
  )


if __name__ == "__main__":
  result = study(Evidence())
  print(result["totals"], result["costs"]["all"])
