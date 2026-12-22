"""Transfer the locked KiCad and mask workflow unchanged to another raw registry."""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor, ProcessPoolExecutor
from pathlib import Path
from time import monotonic
import multiprocessing
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mixed  # noqa:E402
from cohorts import check, read, sign, file_sha, reader, verify  # noqa:E402
import panel_inputs as twin  # noqa:E402
import profile_traces as review  # noqa:E402

PREVIOUS = "sha256:8c2d71f9581546bf377cdb4c4dfe3dffb4d8a81f6197a48556fe54480a0d713d"


def policy(w, full=False):
  old = w.parent / "links32"
  control = old / "geometry/controls.json"
  method = old / "sheets/method.json"
  check(file_sha(method) == PREVIOUS and file_sha(control) == twin.CONTROL, "Changed prior release")
  d = read(method)
  c = read(control)
  check(
    d["geometry"] == twin.CONTROL and d["previous"] == twin.pcb.PREVIOUS and c["tools"] == review.method(),
    "Changed geometry",
  )
  check(twin.cluster.Group(twin.study, {}, w / "empty").engine == d["engine"], "Panel engine changed")
  if full:
    check(c == review.calibrate(old), "Control mismatch")
  return dict(
    format="texsys.media.transfer/1",
    prior=PREVIOUS,
    reader=c["tools"]["reader"],
    program=file_sha(Path(__file__)),
    study=d["engine"],
    controls=twin.CONTROL,
    mixed=mixed.method(w),
  )


def observations(w, pin, phase, method, workers):
  pool = verify(w, pin, [phase])
  paths, content = twin.pcb.listing(w, pool, phase)
  cache = w / "profiles" / phase
  cache.mkdir(exist_ok=True, parents=True)
  start = monotonic()

  def measure(k):
    card, _ = twin.pcb.measure(cache, k, content[k], method["reader"])
    return card

  with ThreadPoolExecutor(workers) as jobs:
    rows = {r["source"]: r for r in jobs.map(measure, sorted(content))}
  check(rows.keys() == content.keys() and policy(w) == method, "Incomplete projection")
  receipt = sign(
    w / "profiles" / (phase + ".json"),
    dict(format="texsys.board.observation/1", pool=pin, policy=method, phase=phase, paths=paths, records=rows),
  )
  print(phase, "measured", receipt, round(monotonic() - start, 3), flush=True)
  geometry = {}
  timings = {}
  t = monotonic()
  with ProcessPoolExecutor(max_workers=5, mp_context=multiprocessing.get_context("spawn")) as jobs:
    for key, data, ms in jobs.map(
      review.verify, [(cache, k, r, method["reader"]) for k, r in rows.items()], chunksize=3
    ):
      geometry[key] = data
      timings[key] = ms
  check(rows.keys() == geometry.keys() and policy(w) == method, "Incomplete comparison")
  report = dict(
    format="texsys.board.trace/1",
    pool=pin,
    phase=phase,
    native=receipt,
    policy=method,
    records=geometry,
    summary=review.summarize(geometry),
  )
  stamp = sign(w / "geometry" / (phase + ".json"), report)
  if not (w / "geometry" / (phase + "-clock.json")).exists():
    sign(
      w / "geometry" / (phase + "-clock.json"),
      dict(
        phase=phase,
        profiles=receipt,
        verified=stamp,
        workers=workers,
        seconds=round(monotonic() - start, 4),
        read_seconds=round(t - start, 4),
        ms=timings,
      ),
    )
  print(phase, "compared", stamp, round(monotonic() - t, 4), flush=True)
  return stamp


def records(w, phase, trace, pool, method):
  g = w / "geometry" / (phase + ".json")
  q = w / "profiles" / (phase + ".json")
  check(file_sha(g) == trace, "Unregistered geometry")
  data = read(g)
  check(data["phase"] == phase and data["policy"] == method and file_sha(q) == data["native"], "Inconsistent reader")
  raw = read(q)
  paths, sources = twin.pcb.listing(w, pool, phase)
  check(
    raw["pool"] == data["pool"] == file_sha(w / "pool.json")
    and raw["policy"] == method
    and raw["phase"] == phase
    and raw["paths"] == paths
    and raw["records"].keys() == sources.keys() == data["records"].keys(),
    "Changed sources",
  )
  items = {}
  for k, r in data["records"].items():
    folder = w / "profiles" / phase / k[7:]
    check(read(folder / "observed.json") == raw["records"][k], "Substituted observation")
    twin.pcb.observation(folder, k, method["reader"])
    if r["status"] != "pass":
      continue
    check(twin.fingerprint(r["facts"]) == r["audit"]["contract"], "Different geometry")
    items[k] = twin.traced.material(
      twin.study.SCOPE["family"],
      k,
      "board_outline",
      r["facts"],
      twin.CONTROL,
      dict(drawing=raw["records"][k]["record"], comparison=r["audit"]),
    )
  return items, paths, data


def issue(w, phase, prior, trace, method):
  pool, old = mixed.confirmed(w, prior, phase)
  items, paths, data = records(w, phase, trace, pool, method)
  projects = mixed.current.groups(pool, phase)
  group = twin.cluster.Group(twin.study, items, w / "sheets" / phase, method["study"])
  stamp = group.assemble()
  coverage = twin.projects_summary(paths, projects, old, data, stamp["entries"])
  d = dict(
    format="texsys.board.transfer/1",
    policy=method,
    prior=prior,
    phase=phase,
    geometry=trace,
    native=data["native"],
    group=stamp,
    coverage=coverage,
  )
  return twin.seal(w / "sheets" / (phase + ".json"), d)


def main():
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("action", choices=["freeze", "measure", "issue"])
  p.add_argument("--pin")
  p.add_argument("--policy")
  p.add_argument("--traces")
  p.add_argument("--workers", type=int, choices=range(1, 6), default=3)
  a = p.parse_args()
  w = a.home.resolve()
  method = policy(w, a.action == "freeze")
  path = w / "method.json"
  if a.action == "freeze":
    print(sign(path, method))
    return
  check(file_sha(path) == a.policy and read(path) == method, "Unknown method")
  if a.action == "measure":
    phases = {phase: observations(w, a.pin, phase, method, a.workers) for phase in reader.PHASES}
    print(sign(w / "traces.json", dict(phases=phases, pool=a.pin, policy=a.policy)))
  else:
    check(file_sha(w / "traces.json") == a.traces, "Changed observations")
    d = read(w / "traces.json")
    check(d["policy"] == a.policy and d["pool"] == file_sha(w / "pool.json"), "Changed registration")
    for phase in reader.PHASES:
      print(phase, issue(w, phase, a.pin, d["phases"][phase], method), flush=True)


if __name__ == "__main__":
  main()
