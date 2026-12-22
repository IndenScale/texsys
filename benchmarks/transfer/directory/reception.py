"""Preregistered acquisition, attribution and sealed results. The product registry never enters the compiler."""

from collections import Counter
from pathlib import Path
import sys
from time import monotonic

HERE = Path(__file__).resolve().parent
SRC = HERE.parents[2] / "tools/environment_factory"
sys.path[:0] = [str(SRC / "collection"), str(HERE), str(HERE.parent / "registration")]
import assemble as app  # noqa:E402
from assemble import bank, dump, file_sha, read, check, fingerprint, freeze  # noqa:E402
import firmware_pool as ids  # noqa:E402

POOL = "sha256:bfee7a544c6f8750c665ce4ca15bebbda3e3bc478d6f3a4d43e780dddd3f4829"
OLD = "sha256:3e2b812b371c01bd019f01f6cbc2d6b662d5a21eafcca506ecbb827c7dedc507"
READER = "sha256:80187e7ebe0d368d97bed89addfcefab6515707dde3daa3cb99f60d9560c782c"
EPOCH = "sha256:14f36fbeab12caf58a9daa95c7c789c551c19776556a56eb1f62a020d48604ad"
STAGES = dict(dev=("archives", "guides", "same"), first=("first",), second=("second",))


def pinned(path, seal):
  check(seal and not path.is_symlink() and file_sha(path) == seal, "Changed " + path.name)
  return read(path)


def method():
  policy = freeze()
  check(
    fingerprint(policy) == EPOCH and bank.method(policy) == READER and policy["portfolio"] == OLD,
    "Changed readers or deployment",
  )
  return dict(
    format="texsys.directories/1",
    compiler=policy,
    reader=READER,
    population=POOL,
    scripts={
      f.name: file_sha(f)
      for f in [
        HERE / n
        for n in (
          "protocol.md",
          "composition.md",
          "raw_sets.py",
          "before.py",
          "obtain.py",
          "addresses.tsv",
          "search.tsv",
          "reception.py",
          "scale.py",
          "sweep.py",
        )
      ]
      + [Path(ids.__file__), SRC / "collection/test_collection.py", HERE.parent / "interchange/incumbent.py"]
    },
  )


def cohort(w, phase):
  data = pinned(w / "population.json", POOL)
  raw = w / "originals"
  batches = {n: keys for n, keys in data["batches"].items() if n.split("-")[0] in STAGES[phase]}
  check(set(data["batches"]) == {p.name for p in raw.iterdir()} and batches, "Shard accounting")
  groups = {k: g for k, g in data["groups"].items() if g["stage"] in STAGES[phase]}
  check(Counter(k for keys in batches.values() for k in keys) == Counter(groups.keys()), "Lost membership")
  return groups, batches


def verify_raw(raw, groups):
  check(not raw.is_symlink() and set(groups) == {g.name for g in raw.iterdir()}, "Inconsistent shard")
  for k, row in groups.items():
    folder = raw / k
    check(
      folder.is_dir() and not folder.is_symlink() and {p.name for p in folder.iterdir()} == row["files"].keys(),
      "Group drift",
    )
    for n, v in row["files"].items():
      p = folder / n
      check(
        p.is_file() and not p.is_symlink() and file_sha(p) == v["sha"] and p.stat().st_size == v["bytes"],
        "Changed source",
      )


def professional(m):
  raw = m.get("layouts")
  sizes = []
  rotated = False
  if type(raw) is dict:
    for v in raw.values():
      if type(v) is dict and type(v.get("layout")) is list:
        sizes.append(len(v["layout"]))
        rotated |= any(type(c) is dict and bool(c.get("r")) for c in v["layout"])
  split = m.get("split")
  flag = split.get("enabled") if type(split) is dict else None
  pins = m.get("matrix_pins")
  present = [] if type(pins) is not dict else sorted(k for k in ("rows", "cols", "direct") if pins.get(k))
  return dict(
    split="yes" if flag is True else "no" if flag is False else "unknown",
    wiring="+".join(present) or "unknown",
    rotated=rotated,
    counts=sorted(set(sizes)),
    options=len(sizes),
  )


def attribute(raw, g, labels, details, base, groups, extra, stamps):
  configs = {}
  for n, f in g["files"].items():
    if not f["name"].endswith("/keyboard.json"):
      continue
    try:
      source = app.bank.classify.sensing.decode((raw / n).read_bytes())
    except (ValueError, app.bank.classify.sensing.Outside):
      source = {}
    m = source if type(source) is dict else {}
    name = ids.identity(m)
    if "product" in g["notes"]:
      check(name == g["notes"]["product"], "Product key changed")
    h = f["sha"]
    paired = details.get(h, {})
    roles = {}
    for role, index in paired.get("judgments", {}).items():
      scope = index["scope"]
      task = stamps[scope]["entries"][index["key"]].get("task")
      if task:
        handle = scope + "/" + task
        check(handle in groups["tasks"], "Unattributed matched declaration")
        roles[role] = handle
    prior = ["base/declaration/" + task for task in base["records"].get("declaration", {}).get(n, {}).get("tasks", [])]
    check(set(prior) <= set(groups["tasks"]), "Unattributed prior declaration")
    configs[n] = dict(
      source=h,
      product=name,
      architecture=professional(m),
      prior=prior,
      roles=roles,
      complete="full" in roles or {"left", "right"} <= roles.keys(),
      bindings=paired.get("status", {}),
      extent=paired.get("extent"),
    )
  claims = {}
  for key, docs in details.items():
    for label, r in docs.get("claims", {}).items():
      trials = {}
      for scope in [*r["routes"], "joint"]:
        entry = stamps[scope]["entries"].get(label)
        if entry and "task" in entry:
          task = scope + "/" + entry["task"]
          check(task in groups["tasks"], "Unattributed published duty")
          trials[scope] = task
      claims[label] = dict(source=key, fact=r["fact"], duty=r["scope"], trace=r["trace"], tasks=trials)
  return dict(
    **groups,
    origin=g["key"],
    kind=g["kind"],
    stage=g["stage"],
    notes=g["notes"],
    labels=labels,
    media=extra,
    configurations=configs,
    claims=claims,
  )


def analyze(raw, folder, token, cases, prior, policy):
  root, record, results = app.trusted(folder, token, policy, raw)
  plan = read(root / "plan.json")
  old = read(root / "portfolio/run/report.json")
  trace = read(root / "evidence.json")
  stamps = {n: read(root / "scoped" / n / "record.json") for n in app.MODELS}
  manifest = read(root / "bank/index.json")
  check(
    cases.keys() == trace.keys() == results["groups"].keys() == plan["groups"].keys() == prior["results"].keys(),
    "Unaccounted groups",
  )
  rows = {}
  for k, g in cases.items():
    labels = plan["groups"][k]
    b = prior["results"][k]
    incumbent = old["groups"][bank.classify.alias(k)]
    full = results["groups"][k]
    check(
      b["roles"] == labels["roles"]
      and set(b["tasks"]) == set(incumbent["tasks"])
      and b["admission"] == full["old"]
      and {"base/" + t for t in b["tasks"]} == {t for t in full["tasks"] if t.startswith("base/")},
      "Prior outcome changed",
    )
    extra = {
      role: {
        key: {k: v[k] for k in ("status", "reason", "file")}
        for key in members
        for v in [manifest["entries"][role][key]]
      }
      for role, members in labels["read"].items()
    }
    rows[k] = attribute(raw / k, g, labels["roles"], trace[k]["details"], incumbent, full, extra, stamps)
  return dict(
    rows=rows,
    tasks=results["tasks"],
    summary=results["summary"],
    components=results["components"],
    receipt=token,
    content=record["content"],
    timing=read(folder / "timing.json"),
    read_seconds=manifest["elapsed"],
  )


def execute(w, folder, name, cases, prior_pin, cache, seal, policy):
  t = monotonic()
  raw = w / "originals" / name
  verify_raw(raw, cases)
  prior = pinned(w / "prior" / (name + ".json"), prior_pin)
  check(prior["method"] == OLD and prior["inputs"] == POOL, "Unregistered prior compiler")
  run = prior["run"]
  check(run["status"] == "complete", "Old compiler failed, retain study without ranking")
  base = w / "legacy" / name, run["receipt"]
  out = folder / "deploy" / name
  built = app.build(raw, out, engine=EPOCH, baseline=base, cache=cache, workers=2)
  record = analyze(raw, out, built["receipt"], cases, prior, policy)
  verify_raw(raw, cases)
  check(record["content"] == built["content"] and record["summary"] == built["summary"], "Changed compilation")
  record.update(
    phase=name,
    prior=prior_pin,
    old_wall_ms=run["ms"],
    policy=seal,
    cache=cache[1] if cache else None,
    elapsed=round(monotonic() - t, 6),
  )
  return dump(folder / "shards" / (name + ".json"), record), record["summary"]
