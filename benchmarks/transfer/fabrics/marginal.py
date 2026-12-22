"""Measure small additions on original bytes, then replace the new group and prove a scoped invalidation."""

from argparse import ArgumentParser
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
import shutil
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from reserve import api, batch, check, pinned, method, fingerprint, roots, PHASES, dump  # noqa:E402


def select(data, kind):
  known = set()
  for k, r in sorted(data["rows"].items()):
    if r["kind"] == kind and r["task"] and r["source"] not in known:
      yield k, r["source"]
      known.add(r["source"])
      if len(known) >= 6:
        return


def issue(out, root, spec, tools, prior=None):
  start = monotonic()
  token = batch.build({"set": root}, [], out, api, tools, fingerprint(spec), prior)
  duration = round(monotonic() - start, 6)
  clock = batch.read(out / "clock.json")
  _, stamp, _, links, body = batch.trusted(out, token, spec, api.study, ({"set": root}, []))
  info = dict(
    identity=body["identity"],
    seconds=duration,
    read=clock["read"],
    shared=clock["reused"],
    cached=clock["build"]["reuse"] if clock["build"] else 0,
    issued=stamp["summary"]["records"],
    created=clock["build"]["minted"] if clock["build"] else 0,
    links=links,
    reader_s=clock["reading"],
    release=stamp["release"],
    receipt=token,
  )
  return (out, token), info


def series(w, rows, chosen, policy):
  if len(chosen) < 2:
    return []
  events = []
  tools = (w / "upstream.py.txt").read_bytes()
  with TemporaryDirectory(dir=w) as d:
    folder = Path(d)
    raw = folder / "raw"
    raw.mkdir()
    prior = None
    for j, (k, source) in enumerate(chosen):
      shutil.copytree(w / "originals" / rows[k]["batch"] / k, raw / k)
      run = folder / str(j)
      current, info = issue(run / "added", raw, policy, tools, prior)
      check(
        info["issued"] == j + 1
        and info["shared"] == info["cached"] == j
        and info["read"] == 1
        and info["links"]["set/" + k]["source"] == source,
        "Changed add membership",
      )
      if j == 0:
        first = info
        prior = current
        continue
      _, cold = issue(run / "cold", raw, policy, tools)
      corrupted = run / "changed"
      shutil.copytree(raw, corrupted)
      # Only replace a private staged copy. No production input or signed trial can be changed.
      (corrupted / k).rename(run / "intact")
      (corrupted / k).mkdir()
      (corrupted / k / "unknown").write_bytes(b"withdrawn evidence")
      _, changed = issue(run / "invalidate", corrupted, policy, tools, current)
      _, fresh = issue(run / "repeat", corrupted, policy, tools)
      check(
        info["identity"] == cold["identity"] != fresh["identity"] == changed["identity"]
        and changed["read"] == 1
        and changed["cached"] == j
        and changed["issued"] == j
        and changed["links"]["set/" + k]["status"] == "indeterminate"
        and all(v == changed["links"][key] for key, v in info["links"].items() if key != "set/" + k),
        "Incremental reuse changed a decision or retained a removed problem",
      )
      events.append(
        dict(
          source=k, original=source, seed=first if j == 1 else None, added=info, cold=cold, changed=changed, fresh=fresh
        )
      )
      prior = current
      print(k, info["seconds"], cold["seconds"], changed["seconds"], fresh["seconds"], flush=True)
  return events


def measure(w, phase, token):
  report = pinned(w / "results" / (phase + ".json"), token)
  spec = pinned(w / "method.json", report["method"])
  check(report["phase"] == phase and report["complete"] and spec == method(), "Missing registry")
  dirs, missing, book, _, _ = roots(w, phase)
  batch.trusted(w / "release" / phase, report["receipt"], spec["policy"], api.study, (dirs, missing))
  groups = {}
  for kind in ("declaration", "ports"):
    chosen = list(select(report, kind))
    data = series(w, book, chosen, spec["policy"])
    groups[kind] = dict(chosen=chosen, measurements=data)
  check(pinned(w / "results" / (phase + ".json"), token) == report and method() == spec, "Drift during measurement")
  print(
    dump(w / "cost" / (phase + ".json"), dict(phase=phase, report=token, groups=groups, manual_seconds=None)),
    flush=True,
  )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("phase", choices=PHASES)
  p.add_argument("--report", required=True)
  args = p.parse_args()
  measure(args.home.resolve(), args.phase, args.report)
