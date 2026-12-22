"""Freeze the decoupled optima and adjudicate only the added supply connection."""

from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from time import monotonic
import sys

HERE = Path(__file__).resolve().parent
APP = HERE.parents[2] / "tools/environment_factory/coupling"
sys.path[:0] = [str(HERE), str(APP)]
import operating_points as op  # noqa:E402
import transfer_flow as flow  # noqa:E402
from cluster import check, file_sha, read, seal, fingerprint, traced  # noqa:E402

PARTS = dict(
  tables=("pages34", "", ("dev", "first", "second")), clauses=("patterns34", "supplement/", ("dev", "second"))
)
EVIDENCE = HERE.parent / "evidence/transfer-34"


def files(w):
  for label, (home, prefix, parts) in PARTS.items():
    for phase in parts:
      name = label + "-" + phase
      pairs = {}
      for kind in op.BOTH:
        file = f"release/{kind}/{phase}.json"
        path = w.parent / home / file
        pin = file_sha(EVIDENCE / (prefix + file))
        check(file_sha(path) == pin, "Changed original release")
        pairs[kind] = (path, pin)
      yield name, phase, pairs


def policy(w):
  return dict(
    format="texsys.coupling.baseline/1",
    version="39.0.0",
    readers={
      name: file_sha(Path(v.__file__)) for name, v in dict(points=op, flow=flow, study=sys.modules[__name__]).items()
    },
    terms=file_sha(HERE / "protocol.md"),
    engines={k: traced.policy(traced.Driver(v, [])) for k, v in op.BOTH.items()},
    network=flow.nx.__version__,
    parents={n: {j: p for j, (_, p) in r.items()} for n, phase, r in files(w)},
  )


def original(pairs, phase):
  publications = {}
  groups = {}
  inputs = {}
  folders = {}
  for name, (f, pin) in pairs.items():
    check(file_sha(f) == pin, "Different subject")
    c = read(f)
    check(c["phase"] == phase and c["name"] == name, "Wrong batch")
    inputs[name], folders[name] = op.reopen(f.with_suffix(""), c["group"], op.BOTH[name])
    groups[name] = c["group"]["entries"]
    publications[name] = c["inputs"]
  docs = publications["central"]
  check(docs == publications["dualfeed"], "Different reading or membership")
  manifest = {}
  records = {}
  seen = {k: set() for k in op.BOTH}
  for k, source in docs.items():
    keys = []
    for claim, slot in source["claims"].items():
      for model in slot["routes"]:
        check(claim not in seen[model], "Repeated claim")
        seen[model].add(claim)
      if "central" not in slot["routes"]:
        continue
      keys.append(claim)
      left, right = [inputs[name][claim] for name in ("dualfeed", "central")]
      join = op.joined(left, right)
      check(
        source["source"] == join["source"]
        and slot["fact"] == join["load"]
        and slot["trace"] == join["locator"]
        and source["canonical"] == k,
        "Broken source trace",
      )
      witnesses = {}
      rejected = {}
      for model, study in op.BOTH.items():
        row = groups[model][claim]
        if not row.get("task"):
          rejected[model] = dict(admission=row["admission"], reason=row.get("blocker"))
        else:
          witnesses[model] = op.confirm(folders[model], inputs[model][claim], row, study)
      records[claim] = dict(
        parent=k,
        identity=source["identity"],
        group=source["group"],
        scope=slot["scope"],
        inputs=join,
        witnesses=witnesses,
        blocked=rejected,
      )
    manifest[k] = dict(source=source["source"], group=source["group"], identity=source["identity"], keys=keys)
  check(all(seen[k] == v.keys() for k, v in inputs.items()), "Incomplete attribution")
  return manifest, records


def added(r):
  if r["blocked"]:
    return dict(
      status="error" if any(b["admission"] == "error" for b in r["blocked"].values()) else "indeterminate",
      reason="incomplete_parent",
    )
  load = r["inputs"]["load"]
  p, h = op.inputs(load)
  pump = op.pump(h, r["witnesses"]["central"]["plan"])
  plan = r["witnesses"]["dualfeed"]["plan"]
  options = p["study"]["options"]
  check(flow.inspect(load["stress_w"], options, plan, 0, 0)["pass_all"], "Unpowered original IT plan")
  choices = [flow.inspect(load["stress_w"], options, plan, pump, i) for i in range(3)]
  viable = [i for i, m in enumerate(choices) if m["pass_all"]]
  normal = [i for i, m in enumerate(choices) if min(m["deficits_w30"]["normal"].values()) == 0]
  return dict(status="pass" if viable else "fail", pump_w=pump, connections=choices, viable=viable, normal=normal)


def build(w, pin):
  frozen = w / "baseline.json"
  check(file_sha(frozen) == pin and read(frozen) == policy(w), "Changed method")
  seals = {}
  t = monotonic()
  for name, phase, pairs in files(w):
    meta, rows = original(pairs, phase)
    start = monotonic()
    controls = {k: added(r) for k, r in rows.items()}
    duration = monotonic() - start
    summary = dict(Counter(r["status"] for r in controls.values()))
    obj = dict(method=pin, batch=name, phase=phase, sources=meta, records=rows, review=controls, summary=summary)
    seals[name] = seal(w / "original" / (name + ".json"), obj)
    print(name, len(meta), len(rows), summary, round(duration, 4), flush=True)
  check(policy(w) == read(frozen) and file_sha(frozen) == pin, "Study changed")
  print(
    seal(
      w / "original.json",
      dict(method=pin, sources=seals, aggregate=fingerprint(seals), elapsed=round(monotonic() - t, 5)),
    ),
    flush=True,
  )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("--policy")
  args = p.parse_args()
  w = args.home.resolve()
  if args.policy:
    build(w, args.policy)
  else:
    print(seal(w / "baseline.json", policy(w)))
