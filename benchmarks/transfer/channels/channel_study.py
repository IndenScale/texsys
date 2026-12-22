"""Re-evaluate every original duty and independently assess previously unobserved releases."""

from __future__ import annotations

from argparse import ArgumentParser
from contextlib import nullcontext
from copy import deepcopy
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

HERE = Path(__file__).resolve().parent
ENGINE = HERE.parents[2] / "tools/environment_factory/channels"
sys.path[:0] = [str(HERE), str(ENGINE)]
import archive_sources as archived  # noqa:E402
import logs  # noqa:E402
import channel_capture as v22  # noqa:E402
import renewal  # noqa:E402
from archive_sources import check, seal, save, read, run, version, PREVIOUS, acquisition  # noqa:E402
from measurements import grouped, source_batch, fingerprint  # noqa:E402
from supplement import audit  # noqa:E402

BASES = dict(
  dev="sha256:0e511a9001ae1c59e6315f62de6b246c2adf44939ea2c616ba883db51c86ee02",
  first="sha256:2c7a83797dbf55fa75a77287e2bd011831b5ba509a977422aa135d1522842938",
  second="sha256:4e37f579995368799cca119dc9e159614a76bd2abb26fb2faa3883d841244c51",
  archived="sha256:3bf1e06e0bbc85dec12a6adcdeafb2ebf018d6a5664915e1f24f653d70af3db5",
)
POLICY = "sha256:4caec54dc46a74dd9340047134f29d015a28226278cdabb6006ecaad033cd0d2"
AUX = "sha256:a27ff42ab4dd368b0387eac4abce4040521b5bf98039b80cde1343e6d033839e"
VERSION = "sha256:9a3b5a650a6805604328e2c24abb30bf694bc5e24ab0859ef8ddf54decf28bcd"
REVISIONS = {"base": (acquisition, PREVIOUS), "observed": (v22, VERSION)}


def roots(home, key):
  first = home.parent / "power20"
  return (
    (home, home / "initial", home / "inputs")
    if key == "archived"
    else (first, first / ("sum-" + key) / "compiled", first / ("sum-" + key) / "inputs")
  )


def lock(home):
  first = home.parent / "power20"
  renewal.authorize(first, POLICY)
  methods = [
    HERE / name for name in ("channel_study.py", "criteria.md", "protocol.md", "logs.py", "archive_sources.py")
  ]
  methods.extend(ENGINE / name for name in ("channel_capture.py", "test_channel_capture.py"))
  for key, pin in BASES.items():
    check(seal(roots(home, key)[1] / "study.json") == pin, "Previous outcomes changed")
  check(
    seal(home / "discovery/logs.json") == AUX and seal(home / "full.json") == logs.ARCHIVE,
    "Changed companion inventory",
  )
  check(read(home / "full.json")["extension"] == archived.registration(), "Changed external experiment")
  for tool, pin in REVISIONS.values():
    check(fingerprint(source_batch.freeze(tool)) == pin, "Changed reader")
  return dict(
    format="texsys.channel.registry/1",
    parents=BASES,
    previous=POLICY,
    engine=VERSION,
    acquisition=PREVIOUS,
    inputs=logs.ARCHIVE,
    controls=AUX,
    files={str(p.relative_to(HERE.parents[2])): seal(p) for p in methods},
  )


def verify(home, stamp):
  record = home / "channel-registration.json"
  check(stamp and seal(record) == stamp and read(record) == lock(home), "Invalid reproduction")


def requested(meta, groups, issue):
  out = {}
  for group, row in groups.items():
    if not row["issues"].get(issue):
      continue
    for f, (p, _) in meta["subjects"][group]["files"].items():
      if f.endswith("/spl.txt"):
        check(p.endswith("/performance/run_1/spl.txt"), "Mismatched experiment")
        for filename in logs.earlier.SUPPORT:
          out[group + "/" + f.removesuffix("spl.txt") + filename] = (
            p.removesuffix("run_1/spl.txt") + "power/" + filename
          )
  return out


def capture(home, stamp):
  verify(home, stamp)
  dest = home / "external-logs"
  dest.mkdir(exist_ok=True)
  old = read(home / "initial/study.json")
  details = {}
  times = {}
  with version(home, logs.ARCHIVE, True):
    for code, (meta, *_) in run.population(home, "second").items():
      groups = old["releases"][code]["groups"]
      t = perf_counter()
      rms = requested(meta, groups, "meter_factor_disagrees")
      volts = logs.targets(meta, groups)
      records, fetch = logs.material(home, code, rms | volts, dest / code)
      details[code] = dict(
        files=records, old=list(sorted(rms)), new=list(sorted(volts)), baseline=old["releases"][code].get("content")
      )
      times[code] = dict(seconds=perf_counter() - t, human_seconds=None, fetch=fetch)
      print(code, len(rms), len(volts), flush=True)
  token = save(
    dest / "logs.json", dict(method=seal(Path(__file__)), registration=stamp, prior=BASES["archived"], cohorts=details)
  )
  if not (dest / "cost.json").exists():
    save(dest / "cost.json", dict(receipt=token, stages=times))
  print(token, flush=True)


def helpers(home, key, stamp, extra):
  if key in ("dev", "first"):
    return None, {}, None
  if key == "second":
    path = home / "discovery"
    token = AUX
  else:
    path = home / "external-logs"
    token = extra
  data = path / "logs.json"
  check(token and seal(data) == token, "Companion seal mismatch")
  doc = read(data)
  check(doc["prior"] == BASES[key], "Companion was fetched for another pool")
  if key == "archived":
    check(doc["registration"] == stamp and doc["method"] == seal(Path(__file__)), "New attachments unbound")
  else:
    check(doc["method"] == seal(Path(logs.__file__)), "Calibration inputs changed")
  return path, doc["cohorts"], token


def prepare(source, dest, meta, aux, records, prev):
  start = perf_counter()
  table = deepcopy(meta)
  entries = dict(grouped.index(source)[0]["entries"])
  append = {}
  for k, info in records.get("files", {}).items():
    if "seal" not in info or (prev and k not in records["old"]):
      continue
    group, name = k.split("/", 1)
    check(k not in entries and name not in table["subjects"][group]["files"], "Overlapping attachment")
    entries[k] = dict(bytes=info["bytes"], seal=info["seal"])
    append[k] = aux / k
    table["subjects"][group]["files"][name] = [info["path"], info["oid"]]
  if not dest.exists():
    with TemporaryDirectory(dir=dest.parent) as tmp:
      stage = Path(tmp) / "in"
      shutil.copytree(source, stage, symlinks=True)
      for name, original in append.items():
        check(seal(original) == entries[name]["seal"], "Changed supporting file")
        shutil.copyfile(original, stage / name)
      check(grouped.index(stage)[0]["entries"] == entries, "Materialization drift")
      stage.rename(dest)
  check(grouped.index(dest)[0]["entries"] == entries, "Material mismatch")
  return table, len(append), perf_counter() - start


def compare(reference, trial, causes):
  held = []
  gained = []
  for key, r in reference.items():
    v = trial[key]
    check(all(r[a] == v[a] for a in ("identity", "subject", "runs", "prior")), "Different product or problem")
    if r["current"] == "pass":
      check(
        v["current"] == "pass"
        and all(
          r[a] == v[a] for a in ("trace_ids", "measurement", "observation", "selected", "ready", "form", "pairs")
        ),
        "Prior admission or quality changed",
      )
      held.append(key)
    elif v["current"] == "pass":
      check(any(c in r["issues"] for c in causes), "Unexplained release")
      gained.append(key)
  return dict(held=held, gained=gained)


def study(home, key, revision, stamp, token=None):
  verify(home, stamp)
  check(revision == "observed" or key == "archived", "Preexisting baseline")
  base, first, primary = roots(home, key)
  initial = read(first / "study.json")
  older = revision == "base"
  root = home / (key + "-" + revision)
  logs_dir, records, extra = helpers(home, key, stamp, token)
  folder = root / "compiled"
  folder.mkdir(exist_ok=True, parents=True)
  (root / "inputs").mkdir(exist_ok=True, parents=True)
  previous = initial
  parent = BASES[key]
  if key == "archived" and not older:
    path = home / "archived-base/compiled/study.json"
    previous = read(path)
    check(
      previous["registration"] == stamp and previous["engine"] == PREVIOUS and previous["support"] == extra,
      "Changed baseline",
    )
    parent = seal(path)
  tool, pin = REVISIONS[revision]
  with version(home, logs.ARCHIVE, True) if key == "archived" else nullcontext():
    roster = run.population(base, "second" if key == "archived" else key)
  results = {}
  for code, (meta, *_) in roster.items():
    old = initial["releases"][code]
    info = results[code] = dict(groups={}, previous=old.get("content"))
    if not meta["subjects"]:
      continue
    src = primary / code
    grouped.trusted(acquisition, src, first / code, old["content"])
    check(seal(first / code / "receipt.json") == old["seal"], "Modified previous run")
    if code in records:
      check(records[code]["baseline"] == old["content"], "Changed companion parent")
    if key == "first":
      companion = read(base / "extra-first/companions.json")["inputs"][code]
      meta = deepcopy(meta)
      for name, member in companion["files"].items():
        if "seal" in member:
          group, rel = name.split("/", 1)
          meta["subjects"][group]["files"][rel] = [member["path"], member["oid"]]
    raw = root / "inputs" / code
    extended, added, elapsed = prepare(
      src, raw, meta, logs_dir / code if logs_dir else None, records.get(code, {}), older
    )
    target = folder / code
    if not target.exists():
      grouped.build(tool, raw, target, pin)
    content = read(target / "receipt.json")["content"]
    grouped.trusted(tool, raw, target, content)
    with TemporaryDirectory(dir=folder) as tmp:
      other = grouped.build(tool, raw, Path(tmp) / "replay", pin)
      check(other["content"] == content, "Cold build changed")
    ledger, timing = run.breakdown(target, raw, extended, {k: v["prior"] for k, v in old["groups"].items()}, tool)
    prior = previous["releases"][code]["groups"]
    check(prior.keys() == ledger.keys(), "Groups lost")
    delta = compare(prior, ledger, ["meter_factor_disagrees"] if older else ["negative_Volts"])
    summary = run.counts(list(ledger.values()))
    check(summary["files"] == old["summary"]["files"] + added, "Changed file denominator")
    info.update(
      groups=ledger,
      correspondence=delta,
      summary=summary,
      cold_equal=True,
      attachments=added,
      content=content,
      seal=seal(target / "receipt.json"),
      timing=timing,
      staging_seconds=elapsed,
    )
    print(code, summary["verified"], len(delta["gained"]), summary["blockers"], flush=True)
  counts = run.counts([g for r in results.values() for g in r["groups"].values()])
  check(
    all(counts[v] == initial["summary"][v] for v in ("groups", "runs", "identities", "compositions")),
    "Changed source denominator",
  )
  doc = dict(
    format="texsys.channels.study/1",
    split=key,
    engine=pin,
    registration=stamp,
    initial=BASES[key],
    baseline=parent,
    support=extra,
    releases=results,
    summary=counts,
    raw_declarations=initial["raw_declarations"],
  )
  print(save(folder / "study.json", doc), counts, flush=True)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("op", choices=("freeze", "capture", "study", "verify"))
  p.add_argument("step", choices=BASES)
  p.add_argument("--pin")
  p.add_argument("--revision", choices=REVISIONS, default="observed")
  p.add_argument("--support")
  p.add_argument("--expected")
  args = p.parse_args()
  home = args.home.resolve()
  if args.op == "freeze":
    print(save(home / "channel-registration.json", lock(home)))
  elif args.op == "capture":
    capture(home, args.pin)
  elif args.op == "study":
    study(home, args.step, args.revision, args.pin, args.support)
  else:
    verify(home, args.pin)
    path = home / (args.step + "-" + args.revision)
    check(read(path / "compiled/study.json")["registration"] == args.pin, "Wrong registration")
    audit.main(path, path / "compiled", args.expected, path / "checked.json", *REVISIONS[args.revision])
