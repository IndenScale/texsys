"""Acquire all KiCad origin, interchange, and position projections for one frozen partition without product filters."""

from __future__ import annotations
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
import sys
import subprocess

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "provenance"))
import native_profiles as pcb  # noqa:E402
from native_profiles import check, read, sign, file_sha, FACTORY  # noqa:E402

POOL = "sha256:4d91d0aa9f48d0419edb902a70f9427d38ad30147ee578ebd41e1cfb8046de74"
TRACES = "sha256:e72fab039a3c465df28f2681900503bcc2dca1b6cb6e70d38b8b9f324a85da46"
LEGACY = FACTORY / "native/observe.py"
ADAPTER = FACTORY / "registration/positions.py"
PHASES = ("dev", "first", "second")
sys.path.insert(0, str(LEGACY.parent))
import read_boards as prior  # noqa:E402


def method():
  core = pcb.closure()
  tools = prior.environment()
  check(tools["image"] == core["image"] and tools["kicad"] == core["kicad"], "Different native tools")
  return dict(
    format="texsys.physical.coordinates/2",
    tools=tools,
    registry=POOL,
    earlier=TRACES,
    environment=core,
    program=file_sha(Path(__file__)),
    adapter=file_sha(ADAPTER),
    native=file_sha(LEGACY),
  )


def sources(home, phase):
  root = home.parent / "stock35"
  f = root / "pool.json"
  check(file_sha(f) == POOL and file_sha(root / "traces.json") == TRACES, "Changed partition")
  pool = read(f)
  trace = root / "geometry" / (phase + ".json")
  placement = root / "profiles" / (phase + ".json")
  check(
    file_sha(trace) == read(root / "traces.json")["phases"][phase] and file_sha(placement) == read(trace)["native"],
    "Unpinned geometry",
  )
  links, objects = pcb.listing(root, pool, phase)
  raw = read(placement)
  check(
    raw["pool"] == POOL and raw["paths"] == links and raw["records"].keys() == objects.keys(), "Reader population drift"
  )
  return links, objects


def command(src, dest):
  # Reuse the image, offline flags, mounts, resource limits and locked Python environment of the outline reader.
  args = pcb.cmd(src, dest)
  args[args.index(f"{pcb.BRIDGE}:/input/profile.py:ro")] = f"{LEGACY}:/bridge/observe.py:ro"
  args[args.index(f"{src}:/source/item.kicad_pcb:ro")] = f"{src}:/input/design.kicad_pcb:ro"
  i = args.index(pcb.IMAGE)
  args[i:i] = ["-v", f"{ADAPTER}:/bridge/positions.py:ro", "-v", f"{prior.extension()}:/addons/kbplacer:ro"]
  args[-1:] = ["-I", "/bridge/positions.py"]
  args[args.index("--timeout") + 1] = "150"
  return args


def validate(folder, key, engine):
  receipt = read(folder / "observed.json")
  check(receipt["source"] == key and receipt["engine"] == engine, "Different source or bridge")
  data = folder / "layout.json"
  check(not data.is_symlink() and file_sha(data) == receipt["record"], "Changed output")
  v = read(data)
  check(v["status"] == receipt["status"] and v["source"] == key, "Invalid observation")
  if v["status"] == "pass":
    csv = folder / "positions.csv"
    check(
      v["system"] == pcb.VERSION and not csv.is_symlink() and file_sha(csv) == v["coordinates"], "Position mismatch"
    )
  return receipt, v


def observe(base, key, src, engine):
  dest = base / key[7:]
  if dest.exists():
    return validate(dest, key, engine)[0]
  start = monotonic()
  with TemporaryDirectory(dir=base) as temp:
    work = Path(temp) / "out"
    work.mkdir()
    out = work / "layout.json"
    if src.stat().st_size > pcb.LIMIT:
      sign(out, dict(status="indeterminate", reason="file_limit", source=key))
    else:
      with (work / "native.log").open("xb") as fp:
        result = subprocess.run(command(src, work), stdout=fp, stderr=subprocess.STDOUT, timeout=200)
      check(result.returncode != 125, "Container setup failed")
      if result.returncode:
        check(b"ModuleNotFoundError" not in (work / "native.log").read_bytes(), "Offline image lacks dependency")
        if out.exists():
          out.rename(work / "interrupted.json")
        sign(out, dict(status="error", reason="native_worker", exit=result.returncode, source=key))
    check(out.is_file() and not out.is_symlink() and 0 < out.stat().st_size < 36 * 1024**2, "Projection missing")
    r = read(out)
    stamp = dict(
      status=r["status"],
      source=key,
      engine=engine,
      record=file_sha(out),
      reason=r.get("reason"),
      ms=round(1000 * (monotonic() - start), 4),
    )
    sign(work / "observed.json", stamp)
    validate(work, key, engine)
    check(file_sha(src) == key, "Changed input")
    work.rename(dest)
    return stamp


def run(home, phase, pin, n):
  cfg = method()
  path = home / "method.json"
  check(file_sha(path) == pin and read(path) == cfg, "Bridge drift")
  links, files = sources(home, phase)
  base = home / "boards" / phase
  base.mkdir(exist_ok=True, parents=True)
  results = {}
  start = monotonic()
  with ThreadPoolExecutor(n) as pool:
    for r in pool.map(lambda k: observe(base, k, files[k], pin), sorted(files)):
      results[r["source"]] = r
      if len(results) % 40 == 0:
        print(phase, len(results), round(monotonic() - start, 4), flush=True)
  elapsed = round(monotonic() - start, 4)
  check((links, files) == sources(home, phase) and method() == cfg and results.keys() == files.keys(), "Changed sample")
  tag = sign(
    home / "boards" / (phase + ".json"),
    dict(format="texsys.coordinates/1", phase=phase, engine=pin, pool=POOL, links=links, records=results),
  )
  clock = home / "boards" / (phase + "-clock.json")
  if not clock.exists():
    sign(clock, dict(receipt=tag, elapsed=elapsed, workers=n, total_ms=sum(v["ms"] for v in results.values())))
  print(tag, flush=True)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("phase", choices=["freeze", *PHASES])
  p.add_argument("--method")
  p.add_argument("--workers", type=int, choices=range(1, 6), default=3)
  a = p.parse_args()
  if a.phase == "freeze":
    print(sign(a.home / "method.json", method()))
  else:
    run(a.home.resolve(), a.phase, a.method, a.workers)
