"""Attach independent Harbor deliveries and model runs to any observed physical source group."""

from __future__ import annotations
from pathlib import Path
from tempfile import TemporaryDirectory
import sys

HERE = Path(__file__).resolve().parent
LAB = HERE.parents[2] / "benchmarks/transfer"
sys.path[:0] = [str(HERE), str(LAB)]
import cluster  # noqa:E402
from cluster import check, file_sha, read, seal  # noqa:E402
import verified_runs as paired  # noqa:E402


def programs(paths):
  core = [Path(m.__file__) for m in (cluster, cluster.traced, paired, paired.paired, sys.modules[__name__])]
  core += [LAB / "intake/shipment.py", *paths]
  return {str(p.resolve().relative_to(cluster.lib.ROOT)): file_sha(p) for p in core}


def load_set(group, body, control):
  check(body["engine"] == control["engine"] == group.engine, "Evaluator drift")
  root = group.restored(body)
  check(body["entries"] and body["summary"]["records"] > 0 and root, "No executable observations")
  return root


def archive(root, group, body, tag, dest):
  folder = root / "harbor"
  target = dest / ("texsys-harbor-" + tag + ".tar.gz")
  proof = dest / ("bundle-" + tag + ".json")
  if proof.exists():
    r = read(proof)
    check(r["release"] == body["release"] and r["data"]["archive"] == file_sha(target), "Altered collection")
    return r
  info = paired.pack(folder, target)
  with TemporaryDirectory(dir=dest) as tmp:
    check(paired.pack(folder, Path(tmp) / target.name) == info, "Archive round trip changed")
  r = dict(
    format="texsys.scope.bundle/1",
    data=info,
    engine=group.engine,
    release=body["release"],
    selection=body["selection"],
    summary=body["summary"],
  )
  print(seal(proof, r), target.name, info["bytes"], flush=True)
  return r


def calibration(group, stamp):
  root = group.restored(stamp)
  return dict(engine=group.engine, model=paired.paired.settings(group.driver.proof), baseline=paired.common(root))


def session(group, stamp, control, policy, home, phase, fn, ver, subset=None):
  root = load_set(group, stamp, control)
  path = home / ("trial-" + phase)
  path.mkdir(exist_ok=True)
  if subset is not None and stamp["summary"]["classes"] > subset:
    items = group.sample(stamp, subset, ["texsys.capacity.sample/1", ver, phase])
    sub = cluster.Group(group.study, items, path / "selection", group.engine)
    record = path / "selected.json"
    if record.exists():
      pack = read(record)
    else:
      pack = sub.assemble()
      seal(record, pack)
    root = load_set(sub, pack, control)
    check(
      pack["summary"]["classes"] == len(items) == subset
      and all(stamp["entries"][k] == pack["entries"][k] for k in items),
      "Changed selection",
    )
    group = sub
  return paired.Evaluation(path, phase, root, group.driver, fn, control, policy, stamp["release"], ver)
