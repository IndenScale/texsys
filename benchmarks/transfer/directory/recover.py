"""Materialize an additional input tree. Never edit the primary trial or its recorded verdicts."""

from argparse import ArgumentParser
from pathlib import Path
import shutil
import sys
from time import monotonic

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import attempts  # noqa:E402
import wall_budget as extra  # noqa:E402
import reception as lab  # noqa:E402
from reception import check, read, pinned, dump, file_sha  # noqa:E402


def mirror(source, target, names):
  for name in names:
    a = source / name
    b = target / name
    check(a.exists() and not a.is_symlink() and not b.exists(), "Unsafe copy")
    b.parent.mkdir(parents=True, exist_ok=True)
    if a.is_dir():
      shutil.copytree(a, b)
    else:
      shutil.copy2(a, b)
      check(file_sha(a) == file_sha(b), "Changed receipt")


def assemble(old, new, devpin, meta):
  start = monotonic()
  check(
    not new.exists() and not old.is_relative_to(new) and not new.is_relative_to(old), "Expected a fresh sibling trial"
  )
  method = pinned(old / "method.json", meta)
  check(lab.method() == method, "Changed trial")
  primary = pinned(old / "run/dev.json", devpin)
  prior = pinned(old / "prior.json", primary["prior"])
  book = pinned(old / "population.json", lab.POOL)
  check(
    primary["method"] == meta
    and primary["phase"] == "dev"
    and not primary["complete"]
    and primary["errors"]
    and prior["inputs"] == lab.POOL
    and prior["deployed"] == lab.OLD
    and prior["receipts"].keys() == book["batches"].keys(),
    "Invalid primary trial",
  )
  first = {}
  updates = {}
  revised = dict(prior["receipts"])
  adjustments = {}
  delayed = {}
  locations = {}
  for n, pin in prior["receipts"].items():
    item = pinned(old / "prior" / (n + ".json"), pin)
    check(
      item["method"] == lab.OLD and item["inputs"] == lab.POOL and item["results"].keys() == set(book["batches"][n]),
      "Original population changed",
    )
    if n not in primary["shards"]:
      continue
    v = pinned(old / "run/shards" / (n + ".json"), primary["shards"][n])
    check(v["prior"] == pin and ("error" in v) == (n in primary["errors"]), "Unlinked initial shard")
    first[n] = v
    if n in primary["errors"]:
      check(
        item["run"]["status"] == "error"
        and v["trace"] == file_sha(old / "run" / (n + ".error"))
        and item["run"]["trace"] == file_sha(old / "legacy" / (n + ".error")),
        "Incomplete trace",
      )
      path = old / "retry/status" / (n + ".json")
      result = read(path)
      check(
        result["shard"] == n
        and result["method"] == file_sha(Path(attempts.__file__))
        and result["initial"] == pin
        and result["first"] == item["run"],
        "Retry is not bound",
      )
      redo = pinned(old / "retry/prior" / (n + ".json"), result["repeat"])
      check(
        redo["results"].keys() == item["results"].keys()
        and all(redo[k] == item[k] for k in ("inputs", "code", "method"))
        and redo["run"] == result["second"],
        "Unknown retry provenance",
      )
      locations[n] = old / "retry"
      revised[n] = result["repeat"]
      if result["second"]["status"] == "error":
        extra.prerequisite(old, n, file_sha(path))
        home = locations[n] = old / "resource"
        current = home / "status" / (n + ".json")
        entry = read(current)
        policy = pinned(home / "method.json", entry["method"])
        check(
          policy == extra.limits()
          and entry["attempt"] == file_sha(path)
          and entry["shard"] == n
          and entry["result"]["status"] == "complete",
          "Unresolved worker deadline",
        )
        revised[n] = entry["prior"]
        redo = pinned(home / "prior" / (n + ".json"), entry["prior"])
        check(
          redo["run"] == entry["result"]
          and redo["resource_study"] == entry["method"]
          and redo["method"] == lab.OLD
          and redo["inputs"] == lab.POOL
          and redo["run"]["resource_study"] == policy
          and extra.cohort(home / "legacy" / n, redo["run"], book["batches"][n]) == redo["results"],
          "Unbound larger allowance",
        )
        delayed[n] = file_sha(current)
      check(redo["run"]["status"] == "complete", "Not recovered")
      lab.app.factory.trusted(locations[n] / "legacy" / n, redo["run"]["receipt"])
      updates[n] = file_sha(path)
      adjustments[n] = result["second"]["ms"]
    else:
      check(item["run"]["status"] == "complete", "Missing retry")
  check(updates.keys() == primary["errors"].keys(), "Missing aggregate error")
  mirror(old, new, ["population.json", "method.json", "originals", "sample-bank"])
  check(attempts.before.population(new) == book, "Replayed inputs differ")
  for n, pin in revised.items():
    source = locations.get(n, old)
    mirror(source, new, ["prior/" + n + ".json", "legacy/" + n])
    pinned(new / "prior" / (n + ".json"), pin)
  reused = set()
  for probe in primary["probes"]:
    ref = "partial/" + probe[7:] + ".json"
    part = pinned(old / ref, probe)
    mirror(old, new, [ref])
    for n, pin in part["new"].items():
      check(
        n not in updates and "error" not in first[n] and primary["shards"][n] == pin, "Misused interrupted preflight"
      )
      mirror(old, new, ["run/shards/" + n + ".json", "run/deploy/" + n])
      reused.add(n)
  # Preserve every completed primary shard verbatim, even if it arrived after preflight.
  later = {n: primary["shards"][n] for n in sorted(first.keys() - updates.keys() - reused)}
  supplemental = None
  if later:
    for n, pin in later.items():
      check("error" not in first[n] and first[n]["prior"] == revised[n], "Incomplete reuse")
      mirror(old, new, ["run/shards/" + n + ".json", "run/deploy/" + n])
      pinned(new / "run/shards" / (n + ".json"), pin)
    entry = dict(
      method=meta,
      stage="dev",
      new=later,
      cache=primary["cache"],
      seconds=primary["elapsed"],
      previous=devpin,
      origin="previously_completed",
    )
    temporary = new / "run" / "reuse.json"
    supplemental = dump(temporary, entry)
    target = new / "partial" / (supplemental[7:] + ".json")
    target.parent.mkdir(exist_ok=True)
    check(not target.exists(), "Unexpected duplicate reuse")
    temporary.rename(target)
  history = dict(
    supplemental=supplemental,
    extended=delayed,
    format="texsys.restoration/1",
    initial=primary["prior"],
    dev=devpin,
    initial_seconds=prior["elapsed"],
    repeat_ms=adjustments,
    updates=updates,
    restorer=file_sha(Path(__file__)),
    protocol=file_sha(HERE / "recovery.md"),
    copy_seconds=round(monotonic() - start, 6),
  )
  ref = dump(new / "recovery.json", history)
  check(
    primary == pinned(old / "run/dev.json", devpin) and prior == pinned(old / "prior.json", primary["prior"]),
    "Original runs changed",
  )
  return dump(new / "prior.json", dict(prior, receipts=revised, recovery=ref))


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("old", type=Path)
  p.add_argument("new", type=Path)
  p.add_argument("--dev", required=True)
  p.add_argument("--method", required=True)
  args = p.parse_args()
  print(assemble(args.old.resolve(), args.new.resolve(), args.dev, args.method))
