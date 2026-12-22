"""Measure a larger wall budget separately. Run the same locked workers, never admit interrupted output."""

from __future__ import annotations
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter
import traceback

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import attempts  # noqa:E402
from attempts import before, check, read, compact, file_sha  # noqa:E402
from before import factory  # noqa:E402
import runtime  # noqa:E402

DEADLINE = 10800


def limits():
  return dict(
    format="texsys.wall.measurement/1",
    worker_timeout_s=DEADLINE,
    workers=2,
    launcher=file_sha(Path(__file__)),
    worker=file_sha(runtime.HERE / "worker.py"),
    evaluator=before.METHOD,
    protocol=file_sha(HERE / "resources.md"),
  )


def launch(name, request):
  # Runtime child uses the same request, interpreter, environment, working directory and worker.
  # A separate controller owns only the outer expiry. The signed engine is unmodified.
  project = runtime.BASE / runtime.LANES[name][0]
  env = dict(
    os.environ,
    HARBOR_DISABLE_TELEMETRY="1",
    HARBOR_ALLOW_TELEMETRY="0",
    LITELLM_LOCAL_MODEL_COST_MAP="true",
    OPENBLAS_NUM_THREADS="1",
    OMP_NUM_THREADS="1",
    VECLIB_MAXIMUM_THREADS="1",
    NUMEXPR_NUM_THREADS="1",
  )
  for k in ("VIRTUAL_ENV", "PYTHONPATH", "PYTHONHOME", "UV_PROJECT_ENVIRONMENT"):
    env.pop(k, None)
  with TemporaryDirectory() as tmp:
    src = Path(tmp) / "request.json"
    dst = Path(tmp) / "response.json"
    runtime.write(src, request)
    proc = subprocess.run(
      [
        "uv",
        "run",
        "--locked",
        "--offline",
        "--project",
        str(project),
        "python",
        "-I",
        "-B",
        str(runtime.HERE / "worker.py"),
        name,
        str(src),
        str(dst),
      ],
      env=env,
      cwd=runtime.ROOT,
      capture_output=True,
      timeout=DEADLINE,
    )
    check(
      proc.returncode == 0 and dst.is_file(),
      "Worker failed " + name + " " + proc.stderr.decode(errors="replace")[-600:],
    )
    return runtime.load(dst, max_bytes=64 * 1024**2)


def build(raw, out):
  start = perf_counter()
  spec = limits()
  lock = runtime.freeze()
  check(
    runtime.fingerprint(lock) == before.METHOD and not out.exists() and not out.is_symlink(), "Wrong engine or target"
  )
  factory.separate(raw, out)
  out.parent.mkdir(exist_ok=True, parents=True)
  with TemporaryDirectory(dir=out.parent) as directory:
    root = Path(directory)
    package = root / "package"
    run = package / "run"
    stage = root / "stage"
    view, metrics = factory.derive.prepare(raw, stage)
    runtime.write(run / "engine.json", lock)
    runtime.write(run / "plan.json", view)

    def worker(n):
      t = perf_counter()
      job = dict(action="build", src=str(stage / n), out=str(run / "work" / n), lock=lock["engines"][n])
      val = launch(n, job)
      check(val.get("content") and type(val["classes"]) is int, "Missing worker receipt")
      return n, val, dict(ms=factory.elapsed(t), mode="cold")

    t = perf_counter()
    with ThreadPoolExecutor(spec["workers"]) as pool:
      items = list(pool.map(worker, sorted(view["views"], key=lambda k: (k != "declaration", k))))
    metrics.update(
      worker_wall_ms=factory.elapsed(t), workers=spec["workers"], resource_study=spec, lanes={n: v for n, _, v in items}
    )
    proofs = {n: v for n, v, _ in items}
    runtime.write(run / "proofs.json", proofs)
    factory.derive.verify_view(stage, view)
    t = perf_counter()
    runtime.write(run / "report.json", factory.aggregate.collect(stage, run / "work", view, proofs))
    metrics["index_ms"] = factory.elapsed(t)
    factory.derive.validate_source(raw, view)
    check(runtime.freeze() == lock and limits() == spec, "Dependency changed")
    tree = factory.fingerprint_tree(run)
    metrics.update(total_ms=factory.elapsed(start), parent=None, human_seconds=None)
    runtime.write(package / "metrics.json", metrics)
    runtime.write(
      package / "receipt.json",
      dict(
        format=factory.FORMAT,
        tree=tree,
        metrics=file_sha(package / "metrics.json"),
        engine=before.METHOD,
        resource_study=spec,
        product_release=False,
      ),
    )
    receipt = file_sha(package / "receipt.json")
    factory.trusted(package, receipt, lock)
    check(not out.exists() and not out.is_symlink(), "Occupied output")
    package.rename(out)
  return dict(receipt=receipt, tree=tree["semantic"], status="complete", ms=metrics["total_ms"], resource_study=spec)


def cohort(path, run, keys):
  folder = factory.trusted(path, run["receipt"])
  plan = read(folder / "plan.json")["groups"]
  data = read(folder / "report.json")["groups"]
  check(data.keys() == plan.keys() == {before.prev.alias(k) for k in keys}, "Membership changed")
  rows = {}
  for k in keys:
    group = before.prev.alias(k)
    a, b = plan[group], data[group]
    check(a["source"] == k == b["source"], "Shifted membership")
    rows[k] = {t: b[t] for t in ("admission", "issues", "observed", "verified", "solved", "tasks")}
    rows[k].update(routes=sorted(a["lanes"]), roles=a["roles"])
  return rows


def prerequisite(w, shard, status):
  check(shard.split("-")[0] in {"guides", "archives", "same"} and "/" not in shard, "Development only")
  path = w / "retry/status" / (shard + ".json")
  check(file_sha(path) == status, "No repeat record")
  attempt = read(path)
  check(attempt["shard"] == shard and attempt["method"] == file_sha(Path(attempts.__file__)), "Different retry")
  traces = []
  for stage, trial, token in [(w, "first", "initial"), (w / "retry", "second", "repeat")]:
    trace = stage / "legacy" / (shard + ".error")
    ref = stage / "prior" / (shard + ".json")
    check(
      attempt[trial]["status"] == "error"
      and file_sha(trace) == attempt[trial]["trace"]
      and file_sha(ref) == attempt[token]
      and read(ref)["run"] == attempt[trial],
      "Unconfirmed interruption",
    )
    traces.append(trace.read_text().splitlines()[-1])
  check(
    traces[0] == traces[1] and traces[0] in {"RuntimeError: " + n + " worker timed out" for n in runtime.LANES},
    "Not two matching wall timeouts",
  )
  return attempt


def trial(w, shard, status, policy):
  spec = limits()
  config = w / "resource/method.json"
  check(policy and file_sha(config) == policy and read(config) == spec, "Unexpected resource policy")
  attempt = prerequisite(w, shard, status)
  book = before.population(w)
  keys = book["batches"][shard]
  out = w / "resource"
  start = perf_counter()
  try:
    run = build(w / "originals" / shard, out / "legacy" / shard)
    rows = cohort(out / "legacy" / shard, run, keys)
    check(spec == limits() and before.population(w) == book and prerequisite(w, shard, status) == attempt, "Drift")
    ref = compact(
      out / "prior" / (shard + ".json"),
      dict(
        method=before.METHOD, inputs=before.INPUT, code=spec["launcher"], resource_study=policy, results=rows, run=run
      ),
    )
  except Exception as e:
    path = out / "legacy" / (shard + ".error")
    path.parent.mkdir(exist_ok=True, parents=True)
    with path.open("x") as f:
      f.write(traceback.format_exc())
    run = dict(status="error", reason=type(e).__name__, ms=factory.elapsed(start), trace=file_sha(path))
    ref = None
  print(
    compact(
      out / "status" / (shard + ".json"), dict(shard=shard, method=policy, attempt=status, result=run, prior=ref)
    ),
    run["status"],
    flush=True,
  )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("--shard")
  p.add_argument("--attempt")
  p.add_argument("--policy")
  a = p.parse_args()
  if not a.shard:
    print(compact(a.home / "resource/method.json", limits()))
  else:
    trial(a.home.resolve(), a.shard, a.attempt, a.policy)
