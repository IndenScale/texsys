"""Pair each addition with a fresh build and the explicit withdrawal of one original document."""

from argparse import ArgumentParser
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import shutil

sys.path.insert(0, str(Path(__file__).resolve().parent))
import admit as a  # noqa:E402


def selection(rows):
  chosen = {}
  for k, r in sorted(rows.items()):
    if not r["task"]:
      continue
    chosen.setdefault(r["source"], k)
  return list(chosen.values())[:6]


def one(w, folder, policy, inputs, prior=None):
  _, _, links, d = a.prepare(w, folder, policy, inputs, prior)
  c = d["clock"]
  r = d["record"]
  issued = sum(s["records"] for s in r["summary"].values())
  summary = dict(
    receipt=d["receipt"],
    method=r["method"],
    identity=r["identity"],
    seconds=d["elapsed"],
    read=c["read"],
    reused=c["reused"],
    reader_s=c["reading"],
    created=sum(v["minted"] for v in c["build"].values()),
    cached=sum(v["reuse"] for v in c["build"].values()),
    issued=issued,
    human_seconds=c["human_seconds"],
    prior=c["prior"],
    links=links,
  )
  return (folder, d["receipt"]), summary


def integrate(w, pool, spec, keys, rows):
  result = []
  with TemporaryDirectory(dir=w) as tmp:
    home = Path(tmp)
    raw = home / "raw"
    raw.mkdir()
    relations = {}
    previous = None
    for i, k in enumerate(keys):
      config = pool["sources"][k]
      path = raw / k
      shutil.copytree(w / "raw" / config["batch"] / k, path)
      files = {p.name: a.file_sha(p) for p in path.iterdir()}
      a.check(files == {f: r["sha"] for f, r in config["files"].items()}, "Mismatched raw group")
      seq = a.hierarchy(config)
      key = "mixed/" + k
      if seq:
        relations[key] = seq
      inputs = ({"mixed": raw}, [], relations)
      f = home / str(i)
      new, add = one(w, f / "added", spec, inputs, previous)
      _, cold = one(w, f / "cold", spec, inputs)
      missing = f / "missing"
      shutil.copytree(raw, missing)
      leaf = sorted(files)[0]
      (missing / k / leaf).rename(f / "withheld")
      smaller = dict(relations)
      if seq:
        smaller.pop(key)
        if len(seq) > 2:
          smaller[key] = seq[1:]
      reduced = ({"mixed": missing}, [key], smaller)
      _, withdraw = one(w, f / "withdrawn", spec, reduced, new)
      _, fresh = one(w, f / "confirm", spec, reduced)
      a.check(
        add["identity"] == cold["identity"] != withdraw["identity"] == fresh["identity"]
        and add["issued"] == i + 1
        and withdraw["issued"] == i
        and add["reused"] == withdraw["reused"] == i
        and add["read"] == withdraw["read"] == 1
        and add["links"][key]["source"] == rows[k]["source"]
        and add["links"][key]["task"] == rows[k]["task"]
        and withdraw["links"][key]["reason"] == "missing_member"
        and not withdraw["links"][key]["task"],
        "Cache changed a decision or left stale evidence",
      )
      result.append(dict(key=k, removed=leaf, sha=files[leaf], added=add, cold=cold, withdrawn=withdraw, confirm=fresh))
      previous = new
  return result


def run(w, ref, phase, closed):
  pool, spec = a.setup(w, ref)
  seal = a.pinned(w / ("results/" + phase + ".json"), closed)
  a.check(seal["method"] == ref and seal["phase"] == phase, "Different delegation")
  rows = {}
  for shard, token in seal["shards"].items():
    src = a.pinned(w / ("results/" + shard + ".json"), token)
    rows.update(src["groups"])
  results = {}
  for kind in sorted({pool["sources"][k]["kind"] for k in rows}):
    subset = {k: v for k, v in rows.items() if pool["sources"][k]["kind"] == kind}
    keys = selection(subset)
    results[kind] = integrate(w, pool, spec, keys, rows)
    print(phase, kind, len(keys), flush=True)
  print(
    a.dump(
      w / "marginal" / (phase + ".json"),
      dict(code=a.file_sha(Path(__file__)), method=ref, phase=phase, record=closed, events=results),
    )
  )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("phase", choices=a.PHASES)
  p.add_argument("method")
  p.add_argument("record")
  args = p.parse_args()
  run(args.home.resolve(), args.method, args.phase, args.record)
