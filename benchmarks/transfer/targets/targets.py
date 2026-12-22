"""Compare request-scoped issuance with the original full run on the same sources and fixed observations."""

from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
import sys
from time import monotonic
import traceback

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parents[2] / "tools/environment_factory/targets"
sys.path[:0] = [str(TOOLS), str(HERE.parent / "directory")]
import focus  # noqa:E402
from focus import full, read, check, file_sha, dump, fingerprint  # noqa:E402
import reception as previous  # noqa:E402

TERMS = "sha256:17a3cee13e949c3354f83cb5ed856e3df50db344c826e565fdf9ae85444971dd"
TOTAL = previous.POOL
GOALS = {n: [n] for n in sorted(focus.MODELS)} | dict(combined=sorted(focus.MODELS))
FRESH = {"layouts": ["declared"], "auxiliary": ["joint"]}


def method(w):
  old = w.parent / "bundle38"
  original = previous.pinned(old / "method.json", TERMS)
  policy, compiler = focus.freeze()
  check(
    original == previous.method() and compiler == original["compiler"] and previous.POOL == original["population"],
    "Prior changed",
  )
  history = {p.name: file_sha(p) for p in sorted((w / "origin").glob("*.json"))}
  start = read(w / "origin/receipt.json")
  check(history["timing.json"] == start["timing"] and start["engine"] == policy["source"], "Initial cost changed")
  return dict(
    compiler=policy,
    engine=fingerprint(policy),
    input=TOTAL,
    submission=TERMS,
    goals=GOALS,
    controls=FRESH,
    origin=history,
    scripts={
      p.name: file_sha(p)
      for p in (
        Path(__file__),
        HERE / "protocol.md",
        HERE / "timing.py",
        TOOLS / "test_focus.py",
        HERE.parent / "directory/scale.py",
      )
    },
  )


def compare(root, original, target, candidate):
  selected = candidate["scope"]["selected"]
  active = candidate["scope"]["order"]
  expected = {k: v for k, v in original["tasks"].items() if v["scope"] in selected}
  product = candidate["tasks"]
  before = expected.keys()
  after = product.keys()
  edits = sorted(k for k in before & after if product[k] != expected[k])
  seen = {}
  subgroups = Counter()
  for name in active:
    a = read(root / "scoped" / name / "record.json")
    b = read(target / "scoped" / name / "record.json")
    check(
      fingerprint(b) == candidate["scoped"][name]["record"] and original["components"][name] == a["release"],
      "Stale output",
    )
    old = a["entries"]
    new = b["entries"]
    pairs = old.keys() & new.keys()
    changed = {k for k in pairs if old[k] != new[k]}
    seen[name] = dict(
      before=fingerprint(a),
      after=fingerprint(b),
      full=a["release"],
      local=b["release"],
      old=len(old),
      new=len(new),
      missing=sorted(old.keys() - new.keys()),
      extra=sorted(new.keys() - old.keys()),
      changed=sorted(changed),
      released=sum("task" in x for x in new.values()),
      withheld=sum("task" not in x for x in new.values()),
    )
    if name in selected:
      for term in new.values():
        subgroups[term["admission"]] += 1
  discrepancies = {}
  check(original["groups"].keys() == candidate["groups"].keys(), "Dropped folder")
  for k, prior in original["groups"].items():
    current = candidate["groups"][k]
    have = sorted(set(prior["tasks"]) & before)
    if have != current["tasks"]:
      discrepancies[k] = [have, current["tasks"]]
    for goal, decision in current["targets"].items():
      check(
        goal in selected
        and set(decision["jobs"]) == {id for id in current["tasks"] if product[id]["scope"] == goal}
        and decision["status"] == ("error" if decision["errors"] else "pass" if decision["jobs"] else "indeterminate"),
        "Wrong goal evidence",
      )
  no_change = (
    expected == product
    and not discrepancies
    and all(m["before"] == m["after"] and m["full"] == m["local"] for m in seen.values())
  )
  return dict(
    identical=no_change,
    prior=len(before),
    issued=len(after),
    missing=sorted(before - after),
    extra=sorted(after - before),
    changed=edits,
    bindings=discrepancies,
    components=seen,
    admission=dict(subgroups),
    contracts=fingerprint(product),
  )


def observe(raw, classified, frozen, aims, saved, engine, source):
  token = focus.build(raw, saved, aims, engine=engine, workers=2, source=source)
  target = saved / "run"
  out = read(target / "index.json")
  closure = out["scope"]
  check(
    sorted(set(aims)) == closure["selected"] and not out["product_release"] and not out["portfolio_evaluated"],
    "Wrong request",
  )
  required = set(closure["readers"])
  whole = read(classified / "plan.json")
  expected = {(r, key) for g in whole["groups"].values() for r, v in g["read"].items() if r in required for key in v}
  old = read(classified / "bank/index.json")["entries"]
  entries = read(target / "bank/index.json")["entries"]
  check({(r, k) for r, v in entries.items() for k in v} == expected, "Omitted or extraneous reader")
  delta = sorted([r, k] for r, k in expected if old[r][k]["file"] != entries[r][k]["file"])
  compared = compare(classified, frozen, target, out)
  check(not source or not delta, "Controlled inputs changed")
  clock = read(saved / "timing.json")
  check(
    clock["read"]["reused"] == (len(expected) if source else 0)
    and clock["scopes"].keys() == set(closure["order"])
    and clock["requests"] == len(expected),
    "Unobserved activity",
  )
  return dict(
    **token,
    readings=dict(Counter(r for r, _ in expected)),
    delta=delta,
    check=compared,
    prior=source[1] if source else None,
    cost=clock,
  )


def trial(w, shard, pin, policy, engine, mode):
  legacy = w.parent / "bundle38"
  path = legacy / "run/deploy" / shard
  raw = legacy / "originals" / shard
  m = previous.pinned(legacy / "run/shards" / (shard + ".json"), pin)
  check("error" not in m and m["policy"] == TERMS and m["phase"] == shard, "Original is incomplete")
  root, record, index = full.trusted(path, m["receipt"], engine, raw)
  check(
    m["tasks"] == index["tasks"] and m["summary"] == index["summary"] and record["content"] == m["content"],
    "Different baseline",
  )
  frozen = (root / "bank", record["bank"])
  cases = (
    GOALS
    if mode == "same"
    else {
      k: v for k, v in FRESH.items() if k != "auxiliary" or any(r["kind"] == "publication" for r in m["rows"].values())
    }
  )
  result = {}
  start = monotonic()
  for name, aims in cases.items():
    dst = w / "products" / mode / shard / name
    result[name] = observe(raw, root, index, aims, dst, policy["engine"], frozen if mode == "same" else None)
    print(
      mode,
      shard,
      name,
      result[name]["summary"]["tasks"],
      result[name]["check"]["identical"],
      round(result[name]["elapsed"], 3),
      flush=True,
    )
  full.trusted(path, m["receipt"], engine, raw)
  return dict(
    shard=shard, source=pin, original=m["receipt"], mode=mode, results=result, elapsed=round(monotonic() - start, 6)
  )


def gate(w, phase, reference, partial):
  base = w.parent / "bundle38"
  if partial:
    check(phase == "dev", "Cannot partially expose a new cohort")
    p = previous.pinned(base / "partial" / (reference[7:] + ".json"), reference)
    check(p["stage"] == phase and p["method"] == TERMS, "Unexpected partial study")
    shards = p["new"]
  else:
    p = previous.pinned(base / "run" / (phase + ".json"), reference)
    check(p["phase"] == phase and p["complete"] and p["method"] == TERMS, "Full study missing")
    shards = p["shards"]
  _, expected = previous.cohort(base, phase)
  check(shards.keys() <= expected.keys() and (partial or shards.keys() == expected.keys()), "Wrong partition")
  return shards


def run(w, args):
  stage = args.phase
  mode = args.mode
  pin = args.method
  policy = previous.pinned(w / "method.json", pin)
  check(policy == method(w), "Target method changed")
  if stage != "dev":
    earlier = {"first": "dev", "second": "first"}[stage]
    prev = previous.pinned(w / mode / (earlier + ".json"), args.previous)
    check(
      prev["phase"] == earlier and prev["method"] == pin and prev["complete"] and prev["mode"] == mode,
      "Missing preceding phase",
    )
  shards = gate(w, stage, args.input, args.partial)
  saved = {}
  failures = {}
  old_elapsed = 0
  for pref in args.probe:
    probe = previous.pinned(w / mode / "partial" / (pref[7:] + ".json"), pref)
    check(
      probe["phase"] == stage
      and probe["method"] == pin
      and probe["mode"] == mode
      and not probe["errors"]
      and not saved.keys() & probe["shards"].keys(),
      "Different pilot",
    )
    saved.update(probe["shards"])
    old_elapsed += probe["elapsed"]
  check(saved.keys() <= shards.keys(), "Wrong probe")
  base = full.freeze()
  start = monotonic()
  for k, source in sorted(shards.items()):
    dest = w / mode / "shards" / (k + ".json")
    if k not in saved:
      try:
        doc = trial(w, k, source, policy, base, mode)
      except Exception as exc:
        log = w / (mode + "-" + k + ".error")
        with log.open("x") as f:
          f.write(traceback.format_exc())
        doc = dict(shard=k, source=source, mode=mode, error=type(exc).__name__, trace=file_sha(log))
        failures[k] = doc["error"]
        print(k, failures[k], flush=True)
      saved[k] = dump(dest, doc)
    doc = previous.pinned(dest, saved[k])
    check(doc["shard"] == k and doc["source"] == source and doc["mode"] == mode, "Stale baseline")
  check(policy == method(w), "Method changed")
  summary = dict(
    method=pin,
    phase=stage,
    mode=mode,
    previous=args.previous,
    complete=not args.partial and not failures,
    source=args.input,
    partial=args.partial,
    shards=saved,
    errors=failures,
    probes=args.probe,
    earlier_seconds=old_elapsed,
    elapsed=round(monotonic() - start, 6),
  )
  if args.partial:
    target = w / mode / "partial" / (fingerprint(summary)[7:] + "-probe.json")
    h = dump(target, summary)
    result = target.parent / (h[7:] + ".json")
    check(not result.exists(), "Occupied")
    target.rename(result)
    return h
  return dump(w / mode / (stage + ".json"), summary)


if __name__ == "__main__":
  args = ArgumentParser(description=__doc__)
  args.add_argument("home", type=Path)
  args.add_argument("phase", choices=[*previous.STAGES, "freeze"])
  args.add_argument("--method")
  args.add_argument("--input")
  args.add_argument("--mode", choices=["same", "cold"], default="same")
  args.add_argument("--partial", action="store_true")
  args.add_argument("--probe", action="append", default=[])
  args.add_argument("--previous")
  s = args.parse_args()
  root = s.home.resolve()
  print(dump(root / "method.json", method(root)) if s.phase == "freeze" else run(root, s), flush=True)
