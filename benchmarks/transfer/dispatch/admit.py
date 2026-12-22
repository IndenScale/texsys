"""Freeze the two-scope selector, replay minimal failures and collect unlabelled study decisions."""

from argparse import ArgumentParser
from pathlib import Path, PurePosixPath
import sys
from time import monotonic

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[2] / "tools/environment_factory/dispatch")]
import isolation  # noqa:E402
import intake_studies as engine  # noqa:E402
from both import pinned, inventory, read, dump, file_sha, fingerprint, check, summary, SOURCE  # noqa:E402

OLD = "sha256:07ce64f656e2eb9c3332feed2abdde1e3b8fa6d019ab847ee502256972b291fe"
INITIAL = "sha256:7be2774e02674785a1d884cbeecd7afc0c8a010e194eb0df03563fb32be790f8"
CONTROL = "sha256:fef0b45ad8fd9dda4f303bb39eda7b6eef8ed5e77b3b9179f66c4abc4d9d3f7d"
PHASES = inventory.PHASES


def method(w):
  pool, control = isolation.both.version(w)
  check(pinned(w / "control.json", CONTROL) == control, "Control was changed")
  before = pinned(w / "baseline.json", OLD)
  check(before["control"] == CONTROL and before["inputs"] == SOURCE, "Mismatched population")
  tests = pinned(w / "checks/initial/result.json", INITIAL)
  check(tests["source"] == file_sha(Path(isolation.__file__)) and tests["controls"] == control, "Changed pretests")
  policy = engine.policy()
  previous = read(w.parent / "focus40/method.json")["compiler"]
  check(
    policy["scopes"]["declared"]["engine"] == previous["engines"]["declared"]
    and policy["scopes"]["planes"] == inventory.ports.policy(),
    "Changed study",
  )
  return pool, dict(
    version="44.1.0",
    policy=policy,
    source=SOURCE,
    prior=OLD,
    initial=INITIAL,
    code={p.name: file_sha(p) for p in (Path(__file__), HERE / "selection.md", HERE / "test_dispatch.py")},
  )


def setup(w, ref):
  pool, binding = method(w)
  check(pinned(w / "method.json", ref) == binding, "Method drift")
  return pool, binding["policy"]


def prepare(w, folder, policy, inputs, prior=None):
  code = engine.batch.material.regular(w.parent / "planes43/upstream.py.txt")
  archive = w.parent / "corpus/qmk_firmware.tgz"
  start = monotonic()
  receipt = engine.build(inputs, folder, archive, code, fingerprint(policy), prior)
  elapsed = round(monotonic() - start, 6)
  judges, data, links, cert = engine.trusted(folder, receipt, policy, inputs)
  return judges, data, links, dict(receipt=receipt, clock=read(folder / "clock.json"), record=cert, elapsed=elapsed)


def control_test(w, ref):
  _, policy = setup(w, ref)
  doc = pinned(w / "checks/initial/result.json", INITIAL)
  path = w / "checks" / "initial" / "inbox"
  order = {"inbox/" + k: v for k, v in doc["ordered"].items()}
  dest = w / "checks" / "current"
  inputs = ({"inbox": path}, [], order)
  judges, _, links, result = prepare(w, dest, policy, inputs)
  check(
    {k for k, d in links.items() if d["task"]} == {"inbox/inherited", "inbox/complete", "inbox/template"},
    "Ambiguity or incompleteness was admitted",
  )
  outputs = {}
  for k, d in links.items():
    if not d["task"]:
      continue
    g, _, _, stamp = judges[d["scope"]]
    claim = stamp["entries"][d["source"]]
    packet = read(g.restored(stamp) / "parts" / claim["subject"] / "packet.json")
    outputs[k] = {}
    for name in ("reference", "missing", "invalid"):
      target = w / "checks" / "designs" / (d["task"] + "-" + name + ".json")
      dump(target, packet["choices"][name])
      verdict = engine.score(inputs, dest, result["receipt"], k, target)
      check(("deliverable" in verdict) == (verdict["status"] == "pass") == (name == "reference"), "Inconsistent output")
      outputs[k][name] = verdict
  print(dump(w / "checks/current.json", dict(method=ref, before=INITIAL, groups=links, outputs=outputs, **result)))


def hierarchy(row):
  archive = [(k, PurePosixPath(v["member"]).parent) for k, v in sorted(row["files"].items())]
  if len(archive) > 1 and all(a[1] in b[1].parents for a, b in zip(archive, archive[1:], strict=False)):
    return [name for name, _ in archive]
  return None


def inputs(w, pool, shard):
  raw = w / "raw" / shard
  inventory.verify(raw, pool, shard)
  chains = {}
  for key in pool["batches"][shard]:
    seq = hierarchy(pool["sources"][key])
    if seq:
      chains[shard + "/" + key] = seq
  return ({shard: raw}, [], chains)


def align(w, cohort, source, obs, entry, group, root):
  # This is a second projection of the same archive. It cannot affect issue, scores or ranking.
  row = cohort[source["identity"]]
  meta = pinned(w.parent / "views21/catalog/qmk" / (row["token"] + ".json"), row["view"])["metadata"]
  full = engine.triage.bridge.key_sites.collect(meta, {}, [])["declared"]
  facts = obs["facts"]
  if not full:
    return dict(relation="unsupported_full_view")
  if full == facts:
    return dict(relation="equal")
  if dict(full, matrix=facts["matrix"]) != facts:
    return dict(relation="different_placements")
  report = dict(relation="dimensions_only", size=full["matrix"], span=facts["matrix"])
  if "task" in entry:
    packet = read(root / "parts" / entry["subject"] / "packet.json")
    pairs = {}
    for k in ("reference", "conservation", "alternative"):
      x = packet["choices"][k]
      values = []
      for obj in (facts, full):
        rule = group.study.recipe(obj)
        group.study.kernel.validate(rule)
        verdict = group.study.kernel.assess(rule, x["plan"])
        cost = group.study.proof.calculate(rule, x)
        check(cost is not None and verdict[1]["value"] == cost, "Inconsistent secondary valuation")
        values.append(dict(value=cost, checks=fingerprint(verdict[0])))
      pairs[k] = values
    report["replayed"] = pairs
  return report


def condense(w, shard, pool, cohort, judges, data, links):
  results = {}
  roots = {k: g.restored(stamp) for k, (g, _, _, stamp) in judges.items()}
  for key in pool["batches"][shard]:
    d = links[shard + "/" + key]
    raw = pool["sources"][key]
    item = data[d["source"]]["result"]
    row = dict(d, observed=d["read"] == "pass", solved=d["stage"] in ("solved", "verified"))
    if row["observed"]:
      g, _, _, stamp = judges[row["scope"]]
      entry = stamp["entries"][d["source"]]
      if d["task"]:
        row["metrics"] = summary(entry)
      row["facts"] = fingerprint(item["facts"])
      if d["scope"] == "declared":
        row["layout"] = dict(
          extent=item["extent"],
          size=item["facts"]["matrix"],
          variants=item["variants"],
          wiring=item["wiring"],
          split=item["split"],
          model=item["model"],
          offset=item["offset"],
          schema=[p["other_schema"] for p in item["layers"]],
          order=item["precedence"],
        )
        if raw["kind"] == "qmk":
          row["comparison"] = align(w, cohort, raw, item, entry, g, roots[d["scope"]])
      else:
        row["ports"] = dict(origin=item["origin"], blocks=len(item["facts"]["classes"]))
    results[key] = row
  return results


def gate(w, ref, phase, permit):
  i = PHASES.index(phase)
  p = w / "results" / (PHASES[i - 1] + ".json") if i else w / "checks/current.json"
  prior = pinned(p, permit)
  check(prior["method"] == ref and (not i or prior["phase"] == PHASES[i - 1]), "Previous gate not satisfied")


def run(w, ref, phase, offset, count, permit):
  pool, spec = setup(w, ref)
  gate(w, ref, phase, permit)
  cohort = pinned(w.parent / "views21/pool.json", inventory.OLD["views21/pool.json"])["members"]["qmk"]
  start = monotonic()
  shards = {}
  folder = w / "results"
  chosen = [k for k in sorted(pool["batches"]) if k.startswith(phase + "-")]
  for shard in chosen[offset::count]:
    t = monotonic()
    params = inputs(w, pool, shard)
    dest = folder / shard
    judges, data, links, result = prepare(w, dest, spec, params)
    groups = condense(w, shard, pool, cohort, judges, data, links)
    inventory.verify(w / "raw" / shard, pool, shard)
    shards[shard] = dump(
      folder / (shard + ".json"),
      dict(method=ref, groups=groups, shard=shard, relations=params[2], seconds=round(monotonic() - t, 6), **result),
    )
    print(shard, result["record"]["states"], result["elapsed"], shards[shard], flush=True)
  print(
    dump(
      folder / (phase + f".worker-{offset}.json"),
      dict(
        method=ref,
        phase=phase,
        offset=offset,
        count=count,
        permit=permit,
        seconds=round(monotonic() - start, 6),
        shards=shards,
      ),
    )
  )


def close(w, ref, phase, permit):
  pool, _ = setup(w, ref)
  gate(w, ref, phase, permit)
  target = w / "results"
  keys = [k for k in sorted(pool["batches"]) if k.startswith(phase + "-")]
  n = read(target / (phase + ".worker-0.json"))["count"]
  shards = {}
  workers = {}
  for i in range(n):
    p = target / (phase + f".worker-{i}.json")
    run = read(p)
    check(
      (run["method"], run["phase"], run["offset"], run["count"]) == (ref, phase, i, n)
      and run["permit"] == permit
      and list(run["shards"]) == keys[i::n],
      "Worker population mismatch",
    )
    workers[str(i)] = file_sha(p)
    for k, v in run["shards"].items():
      batch = pinned(target / (k + ".json"), v)
      check(batch["method"] == ref and set(batch["groups"]) == set(pool["batches"][k]), "Incomplete source group")
      shards[k] = v
  check(sorted(shards) == keys, "Omitted batch")
  print(dump(target / (phase + ".json"), dict(method=ref, phase=phase, permit=permit, workers=workers, shards=shards)))


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("mode", choices=["freeze", "controls", "run", "close"])
  p.add_argument("--method")
  p.add_argument("--permit")
  p.add_argument("--phase", choices=PHASES)
  p.add_argument("--offset", type=int, default=0)
  p.add_argument("--count", type=int, default=1)
  a = p.parse_args()
  w = a.home.resolve()
  if a.mode == "freeze":
    print(dump(w / "method.json", method(w)[1]))
  elif a.mode == "controls":
    control_test(w, a.method)
  elif a.mode == "close":
    close(w, a.method, a.phase, a.permit)
  else:
    check(a.phase is not None and 0 <= a.offset < a.count <= 6, "Unknown partition")
    run(w, a.method, a.phase, a.offset, a.count, a.permit)
