"""Validate same-issue contracts across physical study partitions, retain historical controls and publish."""

from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
import sys
from time import monotonic

HERE = Path(__file__).resolve().parent
LAB = HERE.parent
ROOT = HERE.parents[2]
TOOLS = ROOT / "tools/environment_factory/edition"
sys.path[:0] = [str(HERE), str(TOOLS), str(LAB / "coupling"), str(LAB / "directory")]
import model_runs  # noqa:E402
import edition_core as ed  # noqa:E402
import reception  # noqa:E402
import joined_issue as connection  # noqa:E402
from edition_core import sealed, dump, check, fingerprint, file_sha, read, MODELS, traced  # noqa:E402

REGISTERED = "sha256:17a3cee13e949c3354f83cb5ed856e3df50db344c826e565fdf9ae85444971dd"
PHASES = tuple(reception.STAGES)


def register():
  method = ed.policy()
  check(method["engine"] == reception.EPOCH and MODELS.keys() == model_runs.PROTOCOL.keys(), "Missing control")
  controls = {}
  for name, file in model_runs.PROTOCOL.items():
    path = LAB / "evidence" / file
    header = read(path)
    check(all(file_sha(ROOT / k) == v for k, v in header["programs"].items()), "Changed strategy")
    ref = header["studies"][name] if "studies" in header else header
    check(ref["engine"] == method["scopes"][name], "Different parent")
    controls[name] = dict(
      file=file, stamp=file_sha(path), inference=fingerprint(ref["model"]), baseline=fingerprint(ref["baseline"])
    )
  return dict(
    format="texsys.edition.experiment/1",
    compiler=method,
    controls=controls,
    population=reception.POOL,
    input=REGISTERED,
    scripts={
      p.name: file_sha(p)
      for p in [
        Path(__file__),
        HERE / "model_runs.py",
        HERE / "protocol.md",
        TOOLS / "test_edition.py",
        Path(connection.__file__),
        Path(connection.history.__file__),
      ]
    },
  )


def evidence(root, pin, stage, partial=False):
  meta = sealed(root / "method.json", REGISTERED)
  check(reception.method() == meta, "Different survey")
  cases, batches = reception.cohort(root, stage)
  if partial:
    d = sealed(root / "partial" / (pin[7:] + ".json"), pin)
    check(stage == d["stage"] == "dev" and d["method"] == REGISTERED, "Not a pilot")
    ids = {min(n for n in d["new"] if n.startswith(tag + "-")) for tag in reception.STAGES["dev"]}
    chosen = {k: d["new"][k] for k in ids}
  else:
    d = sealed(root / "run" / (stage + ".json"), pin)
    check(
      d["phase"] == stage
      and d["complete"]
      and not d["errors"]
      and d["method"] == REGISTERED
      and d["shards"].keys() == batches.keys()
      and d["population"] == reception.POOL,
      "Unsealed source group",
    )
    chosen = d["shards"]
  paths = []
  for n, token in sorted(chosen.items()):
    path = root / "run" / "deploy" / n
    raw = root / "originals" / n
    shard = sealed(root / "run/shards" / (n + ".json"), token)
    check(
      shard["phase"] == n
      and shard["policy"] == REGISTERED
      and shard["tasks"] == read(path / "run/index.json")["tasks"]
      and set(batches[n]) == shard["rows"].keys(),
      "Lost source associations",
    )
    reception.verify_raw(raw, {g: cases[g] for g in batches[n]})
    paths.append((n, raw, path, shard["receipt"]))
  return paths


def duty(root, pin):
  op = connection.history.op
  parts = {}
  for name in (*op.BOTH, "joint"):
    g, t = ed.reopen(root, pin, name)
    parts[name] = g, t

  def rows(name):
    return parts[name][1]["stamp"]["entries"]

  report = {}
  required = set()
  check(rows("central").keys() <= rows("dualfeed").keys(), "Missing electrical antecedent")
  for key in rows("central"):
    p = {n: traced.loads(parts[n][0].items[key].decode()) for n in op.BOTH}
    point = op.joined(p["dualfeed"], p["central"])
    earlier = dict(inputs=point, witnesses={}, blocked={})
    for scope, model in op.BOTH.items():
      entry = rows(scope)[key]
      check(parts[scope][1]["sources"][key] == parts["central"][1]["sources"][key], "Wrong application")
      if "task" in entry:
        earlier["witnesses"][scope] = op.confirm(parts[scope][0].result / "release", p[scope], entry, model)
      else:
        earlier["blocked"][scope] = dict(admission=entry["admission"], reason=entry.get("blocker"))
    previous = connection.history.added(earlier)
    earlier["before"] = previous
    if earlier["blocked"]:
      review = dict(status=previous["status"], reason="incomplete_parent")
    else:
      required.add(key)
      g, t = parts["joint"]
      check(
        g.items[key] == connection.connected.create(point, earlier["witnesses"], connection.connected.engine())
        and t["sources"][key] == parts["central"][1]["sources"][key],
        "Changed joint material",
      )
      entry = rows("joint")[key]
      if "task" in entry:
        facts = traced.loads(g.items[key].decode())["facts"]
        review = connection.review(earlier, entry, facts, entry["metrics"]["plan"])
      else:
        review = dict(status=entry["admission"], reason=entry.get("blocker"))
    report[key] = dict(source=point["source"], evidence=point["locator"], original=previous, combined=review)
  check(required == rows("joint").keys(), "Unexpected joint solution")
  return dict(
    claims=report,
    original=dict(Counter(r["original"]["status"] for r in report.values())),
    coupling=dict(Counter(r["combined"].get("classification", r["combined"]["status"]) for r in report.values())),
  )


def issue(w, src, phase, pin, method, previous, partial):
  t = monotonic()
  policy = sealed(w / "method.json", method)
  check(policy == register(), "Trial changed")
  folder = w / "collection" / phase
  known = {s: set() for s in MODELS}
  prev = previous
  for step in reversed(PHASES[: PHASES.index(phase)]):
    q = sealed(w / (step + ".json"), prev)
    check(q["phase"] == step and q["method"] == method and not q["partial"], "Excluded or unordered trial")
    for s, r in q["scopes"].items():
      known[s].update(r["forms"])
    prev = q["previous"]
  check(prev is None, "Unexpected cohort")
  paths = evidence(src, pin, phase, partial)
  token = ed.compose(paths, folder, fingerprint(policy["compiler"]))
  built = monotonic()
  summary = ed.verify(paths[::-1], folder, token)
  checked = monotonic()
  joint = dump(w / (phase + "-duties.json"), duty(folder, token))
  scope = {}
  dest = w / "bundles" / phase
  dest.mkdir(parents=True)
  for name in MODELS:
    group, r = ed.reopen(folder, token, name)
    stamp = r["stamp"]
    entries = stamp["entries"]
    forms = sorted({v["form"] for v in entries.values() if "task" in v})
    record = stamp["summary"]
    archive = None
    if forms:
      tag = "v42-" + name + "-library-" + phase
      ed.trial_set.archive(group.restored(stamp), group, stamp, tag, dest)
      archive = file_sha(dest / ("bundle-" + tag + ".json"))
    scope[name] = dict(
      release=stamp["release"],
      engine=stamp["engine"],
      archive=archive,
      materials=record["materials"],
      tasks=record["records"],
      classes=len(forms),
      earlier=len(known[name].intersection(forms)),
      forms=forms,
    )
  timing = dict(
    build=round(built - t, 6),
    verify=round(checked - built, 6),
    audit_and_pack=round(monotonic() - checked, 6),
    machine_seconds=round(monotonic() - t, 6),
    manual_seconds=None,
  )
  check(policy == register() and evidence(src, pin, phase, partial) == paths, "Input or tools changed")
  header = dict(
    format="texsys.edition.release/1",
    method=method,
    phase=phase,
    previous=previous,
    partial=partial,
    source=pin,
    edition=token,
    summary=summary,
    duties=joint,
    scopes=scope,
    timing=timing,
  )
  print(dump(w / (phase + ".json"), header), summary, flush=True)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("action", choices=("freeze", *PHASES))
  p.add_argument("--source", type=Path)
  p.add_argument("--input")
  p.add_argument("--method")
  p.add_argument("--previous")
  p.add_argument("--partial", action="store_true")
  opt = p.parse_args()
  home = opt.home.resolve()
  if opt.action == "freeze":
    print(dump(home / "method.json", register()), flush=True)
  else:
    issue(home, opt.source.resolve(), opt.action, opt.input, opt.method, opt.previous, opt.partial)
