"""Change only the identity adapter. Always rebuild from raw bytes and retain the registrar-free dossier shape."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
import json
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dossier  # noqa: E402
from connectors import project  # noqa: E402
from dossier import HOME, ROOT, file_sha, write, load, fingerprint, separate, scan, part, catalog, emit, pipeline  # noqa: E402

FORMAT = "texsys.dossier/2"


def freeze():
  return dict(
    format=FORMAT,
    previous=dossier.freeze(),
    files={str(f.relative_to(ROOT)): file_sha(f) for f in (HOME / "connectors.py", HOME / "named.py")},
  )


def build(src, out, many=False, expected=None):
  start = perf_counter()
  separate(src, out)
  pipeline.valid_out(out)
  version = freeze()
  engine = fingerprint(version)
  if expected and expected != engine:
    raise ValueError("Changed compiler")
  suites, index = scan(src, many)
  clock = dict(scan_ms=pipeline.milliseconds(start), scopes={})
  with TemporaryDirectory(dir=out.parent) as tmp:
    stage = Path(tmp) / "artifact"
    root = stage / "release"
    write(root / "engine.json", version)
    write(root / "index.json", index)
    parts = root / "parts"
    groups = {}
    for key, (units, packet) in suites.items():
      t = perf_counter()
      views, adapted = project(units)
      adapt_ms = pipeline.milliseconds(t)
      summary, cost = part(parts / key, views, packet, engine)
      if summary["scope"] != key or summary["packet"] != packet or summary["engine"] != engine:
        raise ValueError("Receipt mismatch")
      write(parts / key / "identity.json", adapted)
      groups[key] = {k: v for k, v in summary.items() if k != "packet"}
      clock["scopes"][key] = dict(**cost, adapter_ms=adapt_ms, total_ms=pipeline.milliseconds(t))
    tasks, jobs = catalog(groups, parts)
    bundle = dict(format=FORMAT, groups=groups, engine=engine, tasks=tasks)
    write(root / "catalog.json", bundle)
    t = perf_counter()
    sizes = {
      track: emit(root / "harbor" / track, jobs, fingerprint(bundle), track)[0] for track in ("primary", "diagnostics")
    }
    clock["export_ms"] = pipeline.milliseconds(t)
    if sum(sizes.values()) != len(jobs):
      raise ValueError("Lost task")
    result = dict(
      format=FORMAT,
      engine=engine,
      files=index["files"],
      scopes=index["scopes"],
      distinct=len(groups),
      eligible=sum(r["eligible"] for r in groups.values()),
      scheduled=sum(r["schedule"]["status"] == "pass" for r in groups.values()),
      variants=len(tasks),
      classes=len(jobs),
      sizes=sizes,
      families=dict(Counter(v["family"] for v in tasks.values())),
      product_releases=0,
    )
    write(root / "summary.json", result)
    if scan(src, many)[1] != index or freeze() != version:
      raise ValueError("Changed caller or dossier")
    stamp = pipeline.identity(root)
    clock["total_ms"] = pipeline.milliseconds(start)
    write(stage / "timing.json", clock)
    write(stage / "receipt.json", dict(content=stamp, timing=file_sha(stage / "timing.json")))
    pipeline.valid_out(out)
    stage.rename(out)
  return dict(**result, content=stamp, elapsed_ms=clock["total_ms"])


def trusted(src, out, stamp):
  separate(src, out)
  data = load(out / "receipt.json")
  root = out / "release"
  if (
    not stamp
    or out.is_symlink()
    or data["content"] != stamp
    or pipeline.identity(root) != stamp
    or data["timing"] != file_sha(out / "timing.json")
    or load(root / "engine.json") != freeze()
  ):
    raise ValueError("Changed release")
  inventory = load(root / "index.json")
  if scan(src, inventory["many"])[1] != inventory:
    raise ValueError("Changed sources")
  return root


def verify(src, out, stamp):
  root = trusted(src, out, stamp)
  with TemporaryDirectory(dir=out.parent) as tmp:
    other = build(src, Path(tmp) / "fresh", load(root / "index.json")["many"])
    if other["content"] != stamp:
      raise ValueError("Reproduction failed")
  trusted(src, out, stamp)
  return other


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("mode", choices=["build", "verify", "freeze"])
  p.add_argument("src", nargs="?", type=Path)
  p.add_argument("out", nargs="?", type=Path)
  p.add_argument("--pin")
  p.add_argument("--many", action="store_true")
  a = p.parse_args()
  if a.mode == "freeze":
    print(fingerprint(freeze()))
  elif not a.src or not a.out:
    p.error("Specify the dossier and output")
  else:
    output = (
      build(a.src.absolute(), a.out.absolute(), a.many, a.pin)
      if a.mode == "build"
      else verify(a.src.absolute(), a.out.absolute(), a.pin)
    )
    print(json.dumps(output, sort_keys=True))
