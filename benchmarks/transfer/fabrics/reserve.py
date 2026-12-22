"""Open one registered collection at a time, holding the engineering policy and evidence joins fixed."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
import sys
from time import monotonic

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import faults  # noqa:E402
from faults import api, batch, check, fingerprint  # noqa:E402
import inventory_ports as inventory  # noqa:E402
from inventory_ports import PHASES, file_sha, pinned, dump  # noqa:E402

POOL = "sha256:4dcec1940da1943258eafd471674cb770491883885658a4ed8b0498abcb7d637"
BEFORE = "sha256:9391b0b2286256d7feae42f81bc07d44761ef5ef4c833055309191b84c555b00"
EARLIER = dict(
  dev="sha256:2834cc589dbf48fd73c685c08b41da1fad4564ef78adf885f3158d58a0d1a2fa",
  first="sha256:a9ed304989bb62ab14c751e064a8dceff5d9cf4485f5036239910d4d4d84ad7f",
  second="sha256:e9c20a964baf6593e7d995b4b11f01d64e6a0fe9f2ab9e9ebf31624349620f69",
)


def method():
  files = [
    Path(__file__),
    Path(faults.__file__),
    Path(inventory.__file__),
    HERE / "protocol.md",
    HERE / "contract.md",
    HERE / "marginal.py",
    HERE / "history/orig43code.patch",
    HERE / "history/prebridge43.patch",
  ]
  return dict(
    format="texsys.fabrics/1",
    pool=POOL,
    baseline=BEFORE,
    prior=EARLIER,
    code={p.name: file_sha(p) for p in files},
    policy=api.policy(),
  )


def roots(w, phase):
  book = pinned(w / "population.json", POOL)
  before = pinned(w / "original.json", BEFORE)
  check(
    before["compiler"] == inventory.COMPILER
    and before["population"] == POOL
    and before["shards"].keys() == book["batches"].keys()
    and book["reader"] == file_sha(w / "upstream.py.txt")
    and book["membership"] == file_sha(Path(inventory.__file__))
    and book["protocol"] == file_sha(HERE / "protocol.md"),
    "Wrong population or earlier engine",
  )
  requests = {k: r for k, r in book["entries"].items() if r["phase"] == phase}
  paths = {}
  missed = []
  old = {}
  for shard in sorted({r["batch"] for r in requests.values()}):
    directory = w / "originals" / shard
    ids = book["batches"][shard]
    inventory.confirm(directory, requests, ids)
    paths[shard] = directory
    record = pinned(w / "original" / (shard + ".json"), before["shards"][shard])
    check(
      record["groups"].keys() == set(ids)
      and record["batch"] == shard
      and record["population"] == POOL
      and record["compiler"] == inventory.COMPILER
      and not old.keys() & set(ids),
      "Earlier membership",
    )
    old.update(record["groups"])
  check(old.keys() == requests.keys(), "Dropped collection")
  past = {}
  for when in sorted({r["earlier"] for r in requests.values() if r["earlier"]}):
    previous = pinned(w.parent / "panel31" / ("group-" + when + ".json"), EARLIER[when])
    check(previous["phase"] == when and previous["index"] == inventory.PRIOR, "Unlinked equipment")
    for k, r in requests.items():
      if r["earlier"] == when:
        past[k] = previous["members"][r["prior"]]
        check(past[k]["kind"] == "device", "Wrong original domain")
  for k, row in requests.items():
    if row["missing"]:
      missed.append(row["batch"] + "/" + k)
    check((k in past) == (row["kind"] == "declaration"), "Earlier coverage unknown")
  return paths, missed, requests, old, past


def earlier(w, phase, pin, method_pin):
  index = PHASES.index(phase)
  if not index:
    check(not pin, "Unexpected previous phase")
    return
  name = PHASES[index - 1]
  prior = pinned(w / "results" / (name + ".json"), pin)
  check(
    prior["method"] == method_pin
    and prior["phase"] == name
    and prior["receipt"] == file_sha(w / "release" / name / "receipt.json")
    and prior["complete"],
    "Previous phase not released",
  )


def summarize(items):
  submitted = [r for r in items if r["task"]]
  return dict(
    n=len(items),
    prior=sum(r["existing"] for r in items),
    observed=sum(r["read"] == "pass" for r in items),
    feasible=sum(r["status"] == "pass" or r["reason"] == "no_quality_alternative" for r in items),
    issued=len(submitted),
    added=sum(not r["existing"] for r in submitted),
    classes=len({r["form"] for r in submitted}),
    inputs=len({r["source"] for r in submitted}),
    shared=sum(r["shared"] for r in submitted),
    blockers=dict(Counter(r["reason"] for r in items if not r["task"])),
    views=dict(Counter(r["view"] for r in submitted)),
    states=dict(Counter(r["status"] for r in items)),
  )


def compare(requests, old, past, observed, links):
  rows = {}
  for key, row in links.items():
    shard, k = key.split("/")
    record = requests[k]
    check(shard == record["batch"] and k not in rows, "Wrong origin")
    baseline = old[k]
    earlier = past.get(k)
    seen = earlier["decision"]["status"] == "pass" if earlier else False
    identity = earlier.get("entity") if earlier else None
    obs = observed[row["source"]]
    shared = False
    view = None
    if obs["status"] == "pass":
      view = obs["origin"]["view"]
      shared = any(len(group) > 1 for group, _ in obs["facts"]["classes"])
      check((view == "template") == bool(earlier), "Unexpected reading domain")
      if earlier:
        parts = [api.reader.baseline.identity(text) for text in obs["origin"]["model"]]
        if all(parts):
          profile = fingerprint(["device", parts])
          check(not identity or profile == identity, "Identity conflict")
          identity = profile
    rows[k] = dict(
      **row,
      kind=record["kind"],
      entity=identity,
      baseline=baseline["admission"],
      old_tasks=len(baseline["tasks"]),
      rack=seen,
      existing=bool(baseline["tasks"] or seen or (earlier and earlier["old_tasks"])),
      view=view,
      shared=shared,
    )
  check(rows.keys() == requests.keys(), "Missing verdicts")
  return rows


def execute(w, phase, meta, previous):
  start = monotonic()
  m = pinned(w / "method.json", meta)
  check(m == method(), "Methods changed")
  earlier(w, phase, previous, meta)
  directories, missing, requests, old, past = roots(w, phase)
  out = w / "release" / phase
  p = m["policy"]
  if not out.exists():
    receipt = batch.build(directories, missing, out, api, (w / "upstream.py.txt").read_bytes(), fingerprint(p))
    print("compiled", receipt, flush=True)
    dump(w / "runs" / (phase + ".json"), dict(method=meta, phase=phase, receipt=receipt, previous=previous))
  run = batch.read(w / "runs" / (phase + ".json"))
  check(run["method"] == meta and run["phase"] == phase and run["previous"] == previous, "Wrong previous attempt")
  g, stamp, data, links, body = batch.trusted(out, run["receipt"], p, api.study, (directories, missing))
  rows = compare(requests, old, past, data, links)
  summary = {kind: summarize([v for v in rows.values() if v["kind"] == kind]) for kind in ("declaration", "ports")}
  for kind, v in summary.items():
    print(kind, v, flush=True)
  audit = faults.audit(g, stamp, data)
  print("controls", len(audit), flush=True)
  dest = w / "packages"
  dest.mkdir(exist_ok=True)
  tag = "v43-planes-" + phase
  packaged = batch.trial_set.archive(g.restored(stamp), g, stamp, tag, dest) if audit else None
  stashed = batch.seal(w / "results" / phase / "stamp.json", stamp)
  exercised = batch.seal(w / "results" / phase / "exercise.json", audit)
  check(pinned(w / "method.json", meta) == method(), "Policy changed during compilation")
  batch.trusted(out, run["receipt"], p, api.study, (directories, missing))
  check(
    set(audit) == {v["source"] for v in rows.values() if v["task"]}
    and all(v["task"] is None or v["status"] == "pass" for v in rows.values()),
    "Unregistered exercise",
  )
  result = dict(
    **run,
    stamp=stashed,
    exercise=exercised,
    seconds=round(monotonic() - start, 6),
    clock=batch.read(out / "clock.json"),
    human_seconds=None,
    rows=rows,
    summary=summary,
    body=body,
    complete=not body["states"].get("error"),
    package=packaged,
    product_release=False,
  )
  print(dump(w / "results" / (phase + ".json"), result), flush=True)


if __name__ == "__main__":
  parser = ArgumentParser(description=__doc__)
  parser.add_argument("home", type=Path)
  parser.add_argument("phase", choices=("freeze", *PHASES))
  parser.add_argument("--method")
  parser.add_argument("--previous")
  args = parser.parse_args()
  home = args.home.resolve()
  if args.phase == "freeze":
    print(dump(home / "method.json", method()))
  else:
    execute(home, args.phase, args.method, args.previous)
