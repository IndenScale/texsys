"""Launch the same frozen raw-input compiler across preregistered partitions, retaining failed shards."""

from argparse import ArgumentParser
from pathlib import Path
from time import monotonic
import sys
import traceback

sys.path.insert(0, str(Path(__file__).resolve().parent))
import reception as lab  # noqa:E402
from reception import check, read, file_sha, dump, pinned, STAGES, bank, POOL, OLD  # noqa:E402


def verify_partition(w, rows, batches, prior, shards, policy):
  for name, keys in batches.items():
    cases = {k: rows[k] for k in keys}
    pin = shards[name]
    lab.verify_raw(w / "originals" / name, cases)
    row = pinned(w / "run/shards" / (name + ".json"), pin)
    check(row["prior"] == prior[name] and row["phase"] == name, "Old result changed")
    earlier = pinned(w / "prior" / (name + ".json"), row["prior"])
    if "error" in row:
      check(
        file_sha(w / "run" / (name + ".error")) == row["trace"] and set(row["groups"]) == set(cases),
        "Missing failure evidence",
      )
      continue
    root = w / "run/deploy" / name
    reopened = lab.analyze(w / "originals" / name, root, row["receipt"], cases, earlier, policy)
    check(reopened == {k: row[k] for k in reopened}, "Replay did not recover the same release")


def part(w, name, rows, old, cache, method, policy):
  root = w / "run"
  try:
    pin, summary = lab.execute(w, root, name, rows, old, cache, method, policy)
  except Exception as exc:
    error = root / (name + ".error")
    error.parent.mkdir(parents=True, exist_ok=True)
    with error.open("x") as f:
      f.write(traceback.format_exc())
    event = dict(
      phase=name, policy=method, prior=old, groups=sorted(rows), error=type(exc).__name__, trace=file_sha(error)
    )
    pin = dump(root / "shards" / (name + ".json"), event)
    summary = dict(error=event["error"], groups=len(rows))
  print(name, pin, summary, flush=True)
  return pin


def open_stage(w, phase, method, prior, cache, previous, probes, partial):
  start = monotonic()
  declaration = pinned(w / "method.json", method)
  check(lab.method() == declaration, "Compiler or experiment changed")
  rows, batches = lab.cohort(w, phase)
  meta = declaration["compiler"]
  root = w / "run"
  previous_phase = dict(first="dev", second="first").get(phase)
  if previous_phase:
    base = pinned(root / (previous_phase + ".json"), previous)
    check(
      base["phase"] == previous_phase and base["method"] == method and base["complete"] and not partial and not cache,
      "Missing earlier experiment or unsealed reader",
    )
  if partial:
    check(phase == "dev" and not prior and not previous, "Only earlier material may run before the older queue drains")
    available = {k: file_sha(w / "prior" / (k + ".json")) for k in batches if (w / "prior" / (k + ".json")).is_file()}
  else:
    original = pinned(w / "prior.json", prior)
    check(
      original["deployed"] == OLD
      and original["inputs"] == POOL
      and original["receipts"].keys() == pinned(w / "population.json", POOL)["batches"].keys(),
      "Missing prior receipt",
    )
    available = {k: original["receipts"][k] for k in batches}
  resolved = {}
  for probe in probes:
    entry = pinned(w / "partial" / (probe[7:] + ".json"), probe)
    check(
      entry["method"] == method
      and entry["stage"] == phase
      and entry["cache"] == cache
      and not resolved.keys() & entry["new"].keys(),
      "Conflicted partial results",
    )
    resolved.update(entry["new"])
  check(resolved.keys() <= available.keys(), "Wrong shard")
  folder = None
  if phase == "dev":
    folder = w / "sample-bank", cache
    bank.trusted(*folder, lab.READER)
  minted = {}
  for name in sorted(available.keys() - resolved.keys()):
    selected = {k: rows[k] for k in batches[name]}
    minted[name] = part(w, name, selected, available[name], folder, method, meta)
  resolved.update(minted)
  check(lab.method() == declaration, "Tools changed")
  if partial:
    check(minted, "No unprocessed materials in the earlier queue")
    record = dict(method=method, stage=phase, new=minted, cache=cache, seconds=round(monotonic() - start, 6))
    f = root / ("partial-" + lab.fingerprint(record)[7:] + ".json")
    pin = dump(f, record)
    out = w / "partial" / (pin[7:] + ".json")
    out.parent.mkdir(exist_ok=True)
    check(not out.exists(), "Existing registration")
    f.rename(out)
    return pin
  check(resolved.keys() == batches.keys(), "Lost shards")
  verify_partition(w, rows, batches, available, resolved, meta)
  errors = {
    k: read(root / "shards" / (k + ".json"))["error"]
    for k in resolved
    if "error" in read(root / "shards" / (k + ".json"))
  }
  return dump(
    root / (phase + ".json"),
    dict(
      method=method,
      phase=phase,
      prior=prior,
      previous=previous,
      cache=cache,
      population=POOL,
      shards=resolved,
      complete=not errors,
      errors=errors,
      probes=probes,
      elapsed=round(monotonic() - start, 6),
    ),
  )


if __name__ == "__main__":
  a = ArgumentParser(description=__doc__)
  a.add_argument("home", type=Path)
  a.add_argument("phase", choices=[*STAGES, "freeze"])
  a.add_argument("--method")
  a.add_argument("--prior")
  a.add_argument("--cache")
  a.add_argument("--previous")
  a.add_argument("--partial", action="store_true")
  a.add_argument("--probe", action="append", default=[])
  b = a.parse_args()
  w = b.home.resolve()
  if b.phase == "freeze":
    print(dump(w / "method.json", lab.method()))
  else:
    print(open_stage(w, b.phase, b.method, b.prior, b.cache, b.previous, b.probe, b.partial), flush=True)
