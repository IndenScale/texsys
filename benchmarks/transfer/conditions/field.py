"""Adjudicate one full registered partition. Historical receipts are comparison data only."""

from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from time import monotonic
import shutil
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[2] / "tools/environment_factory/capacity_facts")]
import before  # noqa:E402
import probes  # noqa:E402
import capacity as app  # noqa:E402
from capacity import dump, read, file_sha, check, link, fingerprint  # noqa:E402
from capacity_links import checked  # noqa:E402
from cabinet_study import kernel, proof  # noqa:E402

STAGES = ("dev", "first", "second", "review-a", "review-b")
POP = "sha256:a92b87c6feeedb921ac4992bd277adc3c8279f0587b46d563a915470a4a5a947"
BEFORE = "sha256:181e38b55852b7be152158bacd60b7ea2723c4fa6dd94f4774a3fab5c076c632"
ENGINE = "sha256:1aa50ffcf4edcc8fb877885305d814f071a343077193857bd17c6e4838bdc65f"
CONTROL = "sha256:786086a43b0ef885d1b8bd854bf7b19bd19c8bcc200442525683b3df561e7ace"
PROBE = "sha256:fba7a43aa6c644163e946ebabcb135e60085658aecfe4c8a012b07461c0698e1"
AFTER = "sha256:555bb1fd308fd86c0ada35cb237630a132c52c0d0947956357ba59dbf11b8278"
HISTORY = {
  "first": "sha256:9e52c9502934a6cc572de5b68d7a191bfb8d6e1e2dfddc6cd461f0d0bac2ae68",
  "second": "sha256:e9c46e27e5b386ed5e85c60423a8294cd783ab601e606133f894bfedf3879ccc",
}


def design(w):
  policy = link.freeze()
  check(fingerprint(policy) == ENGINE, "Changed solver or reading method")
  check(checked(w / "baseline.json", BEFORE)["population"] == POP, "Incorrect old population")
  earlier = checked(w / "controls.json", CONTROL)
  check(earlier["code"] == file_sha(HERE / "probes.py"), "Old controls changed")
  check(
    checked(w / "extra-after.json", AFTER)["policy"] == file_sha(link.HERE / "scope_power.py"),
    "Unregistered qualifier change",
  )
  return dict(
    format="texsys.assignment.policy/1",
    engine=ENGINE,
    policy=policy,
    stages=list(STAGES),
    population=POP,
    previous=BEFORE,
    earlier=HISTORY,
    original=CONTROL,
    control=PROBE,
    qualifiers=AFTER,
    code={
      n: file_sha(HERE / n)
      for n in ("field.py", "margins.py", "before.py", "gather.py", "use.md", "protocol.md", "qualifiers.py")
    },
  )


def worst_case(rule, entry, group, home):
  m = entry["metrics"]
  check(m["plan"] and m["unprotected"] <= m["value"] and m["value"] == proof.solve(rule)[0]["value"], "Wrong minimum")
  packet = read(home / "parts" / entry["subject"] / "packet.json")
  check(
    packet["name"] == entry["task"]
    and packet["profile"]["digest"] == entry["contract"]
    and packet["profile"]["recipe"] == rule,
    "Different design inputs",
  )
  results = {}
  for name in ("reference", "conservation", "alternative", "nominal"):
    candidate = packet["choices"][name]
    decision = link.traced.lib.qualified.judge(packet["profile"], kernel, link.traced.lib.encode(candidate))
    grade = link.traced.lib.qualified.earned(packet["profile"], decision, packet["certificate"], proof)
    counts = candidate["plan"]
    violation = [c["rule"] for c in decision["checks"] if c["status"] != "pass"]
    target = rule["study"]["after_loss"]
    normal = all(counts[i + 1] * counts[0] + counts[i + 4] * counts[3] >= v for i, v in enumerate(target)) and all(
      "after_loss_" in v for v in violation
    )
    check(
      normal
      and decision["status"] in ("pass", "fail")
      and proof.calculate(rule, candidate) == grade["value"]
      and packet["controls"][name]["digest"] == decision["digest"],
      "Ambiguous failure",
    )
    results[name] = dict(
      choice=candidate,
      normal=normal,
      status=decision["status"],
      violations=violation,
      decision=decision["digest"],
      rewards=grade["rewards"],
    )
  check(
    group.study is link.layout
    and results["alternative"]["status"] == "pass"
    and results["reference"]["rewards"]["at_bound"] == 1
    and results["conservation"]["rewards"]["at_bound"] == 1,
    "Unsupported control",
  )
  return results


def analyze(raw, out, built, stage, policy):
  root, body, index = app.trusted(out, built, policy, raw)
  obs = read(root / "observations.json")
  records = {}
  attacks = {}
  for name in app.MODELS:
    g, r, home = app.reopen(root, name, index, policy)
    records[name] = r
    if name != "cabinet":
      continue
    for k, v in r["entries"].items():
      if "task" not in v:
        continue
      rule = link.layout.recipe(link.traced.loads(g.items[k].decode())["facts"])
      attacks[k] = worst_case(rule, v, g, home)
  check(not index["summary"]["admission"].get("error"), "Unresolved runtime failure in registered scope")
  return dict(
    stage=stage,
    engine=ENGINE,
    receipt=built,
    content=body["content"],
    index=index,
    scans=obs,
    records=records,
    attacks=attacks,
    timing=read(out / "timing.json"),
  )


def register(w):
  raw = w / "probes/raw"
  check(not (w / "method.json").exists(), "Protocol exists")
  probes.create(raw)
  p = design(w)
  report = analyze(raw, w / "probe-final", PROBE, "probes", p["policy"])
  previous = checked(w / "controls.json", CONTROL)
  index = report["index"]
  check(index["groups"].keys() == previous["rows"].keys() == probes.CASES.keys(), "Inconsistent controls")
  for k, r in index["groups"].items():
    v = previous["rows"][k]
    actual = [[index["claims"][h]["values"][a] for a in ("role", "subject", "phase", "watts")] for h in r["claims"]]
    check(
      r["pdf"] == [v["source"]] and sorted(actual) == sorted(v["expected"]) and bool(actual) == bool(r["tasks"]),
      "Wrong local meaning " + k,
    )
  test = dump(w / "after.json", report)
  print(dump(w / "method.json", dict(**p, assessment=test)), flush=True)


def supplied(w, stage, past):
  if stage in HISTORY or stage == "dev":
    book = before.check_study(w, POP)
    table = book["records"]
    registry = checked(w / "baseline.json", BEFORE)
    for batch, names in book["batches"].items():
      if batch.split("-")[0] != stage:
        continue
      old = checked(w / ("prior/" + batch + ".json"), registry["shards"][batch])
      check(set(names) == old["rows"].keys(), "Missing baseline outcomes")
      for k in names:
        yield k, table[k]["sha"], w / "raw" / batch / k / "source", old["rows"][k]
  else:
    phase = {"review-a": "first", "review-b": "second"}[stage]
    book = checked(past / "population.json", before.lab.POOL)
    run = checked(past / ("run/" + phase + ".json"), HISTORY[phase])
    for batch, seal in run["shards"].items():
      prior = checked(past / ("run/shards/" + batch + ".json"), seal)
      for k in book["batches"][batch]:
        r = book["groups"][k]
        if r["kind"] != "publication":
          continue
        check(r["stage"] == phase and len(r["files"]) <= 1, "Changed earlier denominator")
        key = next(iter(r["files"]), None)
        yield (
          k,
          r["files"][key]["sha"] if key else None,
          past / "originals" / batch / k / (key or "source"),
          prior["rows"][k],
        )


def populate(w, stage, past):
  dest = w / "sets" / stage
  outcomes = {}
  for k, h, f, old in supplied(w, stage, past):
    check(k not in outcomes and (not h or h == file_sha(f)), "Changed address")
    folder = dest / k
    folder.mkdir(parents=True, exist_ok=True)
    if h and not (folder / "raw").exists():
      shutil.copyfile(f, folder / "raw")
    check({v.name: file_sha(v) for v in folder.iterdir()} == ({"raw": h} if h else {}), "Changed document")
    outcomes[k] = dict(
      source=h, observed=old["observed"], issued=bool(old["tasks"]), admission=old["admission"], tasks=old["tasks"]
    )
  check(outcomes.keys() == {k.name for k in dest.iterdir()}, "Incomplete raw stage")
  return dest, outcomes


def publish(w, stage, reg, previous, past):
  t = monotonic()
  meta = checked(w / "method.json", reg)
  check(
    design(w) == {k: v for k, v in meta.items() if k != "assessment"}
    and file_sha(w / "after.json") == meta["assessment"],
    "Study drift",
  )
  if stage != "dev":
    prior = STAGES[STAGES.index(stage) - 1]
    p = checked(w / (prior + ".json"), previous)
    check(p["stage"] == prior and p["method"] == reg, "Skipped an earlier group")
  else:
    check(not previous, "Unexpected previous cohort")
  raw, original = populate(w, stage, past)
  out = w / "new" / stage
  sealed = w / "issued" / (stage + ".json")
  if not sealed.exists():
    result = app.build(raw, out, engine=ENGINE, workers=5)
    dump(sealed, result)
  built = read(sealed)
  report = analyze(raw, out, built["receipt"], stage, meta["policy"])
  dest = w / "bundles" / stage
  release = w / "verified" / (stage + ".json")
  if not release.exists():
    # Task collection, historical files and compiler are both checked before exposing the comparison.
    data = app.verify(raw, out, built["receipt"], destination=dest, tag="v45-" + stage)
    dump(release, data)
  data = read(release)
  index = report["index"]
  check(
    data["summary"] == built["summary"] == index["summary"]
    and data["content"] == report["content"]
    and original.keys() == index["groups"].keys()
    and design(w) == {k: v for k, v in meta.items() if k != "assessment"},
    "Evidence changed during release",
  )
  seals = {}
  for name, r in data["archives"].items():
    tag = "v45-" + stage + "-" + name
    proof = dest / ("bundle-" + tag + ".json")
    check(
      r == read(proof)
      and file_sha(dest / ("texsys-harbor-" + tag + ".tar.gz")) == r["data"]["archive"]
      and r["summary"] == report["records"][name]["summary"],
      "Unverified delivery",
    )
    seals[name] = file_sha(proof)
  old = {k for k, v in original.items() if v["issued"]}
  live = {k for k, v in index["groups"].items() if v["tasks"]}
  n = Counter(scope["values"]["role"] for scope in index["claims"].values())
  delta = dict(
    earlier=len(old),
    current=len(live),
    added=sorted(live - old),
    missed=sorted(old - live),
    union=len(live | old),
    types=dict(n),
  )
  record = dict(
    **report,
    previous=previous,
    method=reg,
    original=original,
    delta=delta,
    bundles=seals,
    seconds=round(monotonic() - t, 5),
  )
  print(
    dump(w / (stage + ".json"), record),
    index["summary"],
    [len(x) if isinstance(x, list) else x for x in delta.values()],
    flush=True,
  )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("work", type=Path)
  p.add_argument("phase", choices=["register", *STAGES])
  p.add_argument("--method")
  p.add_argument("--previous")
  p.add_argument("--earlier", type=Path)
  args = p.parse_args()
  if args.phase == "register":
    register(args.work.resolve())
  else:
    publish(args.work.resolve(), args.phase, args.method, args.previous, args.earlier)
