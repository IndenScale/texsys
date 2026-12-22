"""Precommitted experiment. No group labels are passed to the factory."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter, defaultdict
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from before import PANEL, ENGINE, ROOT, lib  # noqa:E402

sys.path.insert(0, str(ROOT / "tools/environment_factory/portfolio"))
import aggregate  # noqa:E402
import derive  # noqa:E402
import factory  # noqa:E402
from runtime import freeze, file_sha, check, fingerprint, write, load  # noqa:E402
from route_controls import chosen  # noqa:E402

STUDY = "texsys.portfolio.frozen/1"
OLD = {
  "dev": "sha256:f377cc63d58d5a354790d17866ed72e506b269e417a5d9b2d85252bd4dad89c3",
  "reserve": "sha256:e6a1236b7a02f6f7f6a8d4ae8532b625c2e691da6d4f4ef431458c09942408b8",
  "shadow": "sha256:55134c7c0b82b9837044fa456a29e655fbe96393e5a333829f29c7447bd7879e",
}
REVISION = "sha256:3e2b812b371c01bd019f01f6cbc2d6b662d5a21eafcca506ecbb827c7dedc507"
PILOT = "sha256:9df466eae6f85ef49dbf4b6552f9673660a0614d777cd101cc72374e3e334d73"
SAMPLE = HERE.parent / "intake/panel.json"
PROGRAMS = "protocol.md supplement.md method.md additional.tsv roster.py acquire.py before.py legacy_measure.py growth.py route_controls.py mutate_html.py media.py markup.py study.py".split()
BASE = {
  "dev-03": "sha256:fe3525039080b7fa0e83ba291ba2bebd730b9ff9280c23a8cc451ebb11d50cc7",
  "trial-1": "sha256:d3682a173205e346be95adeac62e5ba9627c773385f8cdf582dda0231662c3b4",
}
FIRMWARE = {"qmk", "via", "zmk"}
KEYS = ("received", "dispatched", "observed", "solved", "verified", "released", "published_here", "has_new_form")
read = aggregate.read


def save(p, data):
  if p.exists():
    check(read(p) == data, "Attempted outcome replacement")
  else:
    write(p, data)
  return file_sha(p)


def register(home):
  pilot = home / "r1"
  policy = freeze()
  check(fingerprint(policy) == REVISION and file_sha(home / "panel/pool.json") == PANEL, "Panel or factory changed")
  for split, pin in OLD.items():
    check(file_sha(home / ("legacy-" + split + "/receipt.json")) == pin, "Old run changed")
    check(load(home / ("legacy-" + split + "/receipt.json"))["summary"]["engine"] == ENGINE, "Wrong old engine")
  check(file_sha(pilot / "receipt.json") == PILOT, "Changed development run")
  trial = load(home / "r1-verify.log")
  check(
    trial["receipt"] == PILOT
    and trial["replay"] == "identical"
    and trial["content"] == load(pilot / "receipt.json")["tree"]["semantic"],
    "Unrepeated trial",
  )
  scripts = [HERE / s for s in PROGRAMS] + [SAMPLE, ROOT / "tools/environment_factory/portfolio/test_portfolio.py"]
  scripts += [
    HERE.parent / s
    for s in (
      "observation.py",
      "visible_model.py",
      "program.py",
      "compare_interfaces.py",
      "enriched.py",
      "paired_harbor.py",
    )
  ]
  return dict(
    format=STUDY,
    raw=PANEL,
    engine=REVISION,
    engines=policy["engines"],
    prior=OLD,
    earlier=BASE,
    development=PILOT,
    programs={p.relative_to(ROOT).as_posix(): file_sha(p) for p in scripts},
    inputs={
      s: file_sha(home / s)
      for s in (
        "panel/selection.json",
        "panel/roster.json",
        "initial-html.json",
        "updated-html.json",
        "r1-verify.log",
        "r1-controls.json",
        "r1-reuse.log",
        "legacy-dev.json",
      )
    },
  )


def require(home, pin):
  path = home / "blinded.json"
  check(pin and file_sha(path) == pin and read(path) == register(home), "Study changed after registration")


def earlier(home):
  # Declared datasets predating the portfolio study. Read only released public task boundaries.
  origin = home.parent / "intake7"
  materials = {d["seal"] for d in read(SAMPLE)["entries"].values()}
  forms = set()
  for name, content in BASE.items():
    run = lib.dossier.pipeline.read_receipt(origin / name, content)
    for d in read(run / "tasks.json")["items"].values():
      p = run / "harbor" / d["track"] / "tasks" / d["task"] / "tests/contract.json"
      recipe = read(p)["recipe"]
      forms.add(aggregate.signature(recipe))
  return materials, forms


def tabulate(values, tasks, known):
  entries = list(values)
  contracts = {key for v in entries for key in v["tasks"]}
  forms = {tasks[k]["form"] for k in contracts}
  identities = defaultdict(list)
  for r in entries:
    identities[r["identity"]].append(r["released"])
  stages = {k: sum(v[k] for v in entries) for k in KEYS}
  return dict(
    groups=len(entries),
    identities=len(identities),
    released_identities=sum(map(any, identities.values())),
    all_editions=sum(map(all, identities.values())),
    files=sum(v["files"] for v in entries),
    **stages,
    earlier_released=sum(v["previous"] for v in entries),
    transitions=dict(Counter(v["transition"] for v in entries)),
    statuses=dict(Counter(v["state"] for v in entries)),
    repeated_material=sum(v["overlap"] > 0 for v in entries),
    full_material_overlap=sum(v["overlap"] == v["files"] > 0 for v in entries),
    cohort_repeated=sum(v["other_matches"] > 0 for v in entries),
    native=dict(Counter(m for v in entries for m in v["native"])),
    blockers=dict(Counter(issue for v in entries if not v["released"] for issue in v["issues"])),
    first_stop=dict(Counter(v["stop"] for v in entries)),
    contracts=len(contracts),
    classes=len(forms),
    new_forms=len(forms - known),
    historical_forms=len(forms & known),
    packages=len({tasks[k]["package"] for k in contracts}),
    certified_packages=len({tasks[k]["package"] for k in contracts if tasks[k]["quality_certificate"]}),
    families=dict(Counter(tasks[k]["family"] for k in contracts)),
    reused_contracts=len(contracts),
    product_specific_code=0,
    product_releases=0,
    manual_measurement=None,
  )


def one(k, d, group, obs, old, tasks, materials, known, member_counts):
  keys = group.get("tasks", [])
  items = d["members"]
  before = bool(old["tasks"])
  after = bool(keys)
  aliases = {job["form"] for tag in keys if (job := tasks[tag])["task"] == job["representative"]}
  routes = group.get("records", {})
  issues = group.get("issues", ["no_scoped_input"])
  support = [v["support"] for jobs in routes.values() for v in jobs.values()]
  chosen = {tasks[tag]["form"] for tag in keys}
  stages = dict(
    received=bool(items),
    dispatched=bool(routes),
    observed=bool(group.get("observed")),
    solved=bool(group.get("solved")),
    verified=bool(group.get("verified")),
    released=after,
  )
  check(stages["verified"] == after and not group.get("product_release"), "Inconsistent task admission")
  check(all(group["alias"] in tasks[t]["group_ids"] for t in keys), "Unassigned source")
  check(len(items) == old["files"] == group.get("files", 0), "Corpus shifted")
  transitions = {(True, True): "retained", (False, True): "gained", (True, False): "lost", (False, False): "neither"}
  return dict(
    group=k,
    kind=d["kind"],
    key=d["key"],
    identity=d["identity"],
    files=len(items),
    **stages,
    previous=before,
    transition=transitions[before, after],
    published_here=bool(aliases),
    has_new_form=bool(chosen - known),
    overlap=sum(x in materials for x in items),
    other_matches=sum(member_counts[x] > 1 for x in set(items)),
    state=group.get("admission", "indeterminate"),
    source_alias=group.get("alias"),
    native=sorted(v["native"] for v in support if "native" in v),
    tasks=keys,
    issues=issues,
    stop=next((stage for stage, ok in stages.items() if not ok), "released"),
    routes=sorted(routes),
    medium=dict(Counter(obs.get("roles", {}).values())),
    unused=obs.get("unused", []),
    projection=obs.get("projection", {}).get("notice"),
    homologous=d["info"].get("prior_family"),
    catalogued=d["info"].get("seen"),
  )


def bound(home, split, name, receipt):
  p = home / name
  run = factory.trusted(p, receipt)
  raw = home / "panel/raw" / split
  plan = read(run / "plan.json")
  derive.validate_source(raw, plan)
  index = home / "panel" / (split + "-inventory.json")
  n = read(home / "panel/pool.json")["numbers"][split]
  check(read(index) == plan["manifest"] and file_sha(index) == n["inventory"], "Original material changed")
  info = read(run / "report.json")
  check(
    not info["product_release"] and info["summary"] == aggregate.counts(info["groups"].values(), info["tasks"]),
    "Count drift",
  )
  return run, plan, info


def analyze(home, split, name, receipt, protocol):
  require(home, protocol)
  run, plan, result = bound(home, split, name, receipt)
  everything = read(home / "panel/pool.json")["records"]
  members = {k: v for k, v in everything.items() if v["split"] == split}
  old = read(home / ("legacy-" + split + ".json"))
  check(
    old["raw"] == OLD[split]
    and old["panel"] == PANEL
    and old["measure"] == file_sha(HERE / "legacy_measure.py")
    and old["records"].keys() == members.keys(),
    "Incompatible comparison",
  )
  tasks = result["tasks"]
  hist, known = earlier(home)
  if split != "dev":
    dev = read(factory.trusted(home / "r1", PILOT) / "report.json")
    known.update(j["form"] for j in dev["tasks"].values())
    hist.update(t for d in everything.values() if d["split"] == "dev" for t in d["members"])
  counts = Counter(m for d in members.values() for m in set(d["members"]))
  current = {g["source"]: g for g in result["groups"].values()}
  check(
    len(current) == len(result["groups"]) and current.keys() == {k for k, v in members.items() if v["members"]},
    "Changed material batch",
  )
  records = {}
  for key, d in members.items():
    g = current.get(key, {})
    obs = plan["groups"].get(g.get("alias"), {})
    records[key] = one(key, d, g, obs, old["records"][key], tasks, hist, known, counts)
  roles = {key: dict(v, seen_form=v["form"] in known) for key, v in tasks.items()}
  summary = tabulate(records.values(), tasks, known)
  check(set().union(*(set(r["tasks"]) for r in records.values())) == tasks.keys(), "Uncounted contract")
  check(
    summary["contracts"] == result["summary"]["contracts"]
    and summary["packages"] == result["summary"]["representatives"],
    "Uncounted package",
  )
  breakdown = {
    kind: tabulate((v for v in records.values() if v["kind"] == kind), tasks, known)
    for kind in sorted({v["kind"] for v in records.values()})
  }
  strata = {
    "firmware": lambda r: r["kind"] in FIRMWARE,
    "unseen_parent": lambda r: r["kind"] in FIRMWARE and r["homologous"] is False,
    "seen_parent": lambda r: r["kind"] in FIRMWARE and r["homologous"] is True,
    "new_reference": lambda r: r["kind"] == "reference" and r["catalogued"] is False,
    "prior_reference": lambda r: r["kind"] == "reference" and r["catalogued"] is True,
    "no_previous_bytes": lambda r: not r["overlap"] and r["received"],
  }
  slices = {k: tabulate((r for r in records.values() if fn(r)), tasks, known) for k, fn in strata.items()}
  data = dict(
    format="texsys.portfolio.transfer/1",
    split=split,
    protocol=protocol,
    pilot=PILOT,
    receipt=receipt,
    legacy=file_sha(home / ("legacy-" + split + ".json")),
    name=name,
    seal=read(home / name / "receipt.json"),
    metrics=read(home / name / "metrics.json"),
    proofs=read(run / "proofs.json"),
    routes=result["routes"],
    summary=summary,
    breakdown=breakdown,
    slices=slices,
    records=records,
    tasks=roles,
  )
  return data


def validate(home, split, name, receipt, protocol):
  data = analyze(home, split, name, receipt, protocol)
  check(data == read(home / (name + "-report.json")), "Published metrics changed")
  controls = read(home / (name + "-controls.json")) if data["tasks"] else None
  targets = chosen(data["tasks"])
  if controls:
    check(
      controls["source"] == receipt
      and controls["engine"] == file_sha(HERE / "route_controls.py")
      and controls["scope"] is None
      and controls["trials"].keys() == set(targets.values()),
      "Partial audit",
    )
    for tests in controls["trials"].values():
      check(set(tests) == {"witness", "self_report", "invalid", "missing"}, "Missing control")
  repeat = read(home / (name + "-verify.log"))
  reuse = read(home / (name + "-reuse.log"))
  cold = read(home / (name + ".log"))
  check(repeat["replay"] == "identical" and repeat["receipt"] == receipt == cold["receipt"], "Unrepeated")
  check(
    all(
      run["content"] == data["seal"]["tree"]["semantic"]
      and run["summary"] == cold["summary"]
      and run["engine"] == REVISION
      for run in (repeat, reuse, cold)
    ),
    "Inconsistent runs",
  )
  out = home / (name + "-copy")
  factory.trusted(out, reuse["receipt"])
  check(load(out / "metrics.json")["parent"] == receipt, "Unlinked cache")
  return dict(
    format="texsys.portfolio.repeat/1",
    protocol=protocol,
    report=file_sha(home / (name + "-report.json")),
    original=cold,
    repeat=repeat,
    cached=reuse,
    controls=controls["counts"] if controls else None,
    control_sha=file_sha(home / (name + "-controls.json")) if controls else None,
    expected_controls=len(targets) * 4,
    product_release=False,
  )


def show(d):
  print(
    {
      k: d["summary"][k]
      for k in (
        "groups",
        "files",
        "dispatched",
        "observed",
        "solved",
        "verified",
        "released",
        "transitions",
        "classes",
        "packages",
        "contracts",
        "new_forms",
      )
    }
  )
  for name, r in (d["breakdown"] | d["slices"]).items():
    if r["groups"]:
      print(
        name,
        r["earlier_released"],
        r["observed"],
        r["released"],
        r["groups"],
        r["packages"],
        r["new_forms"],
        dict(Counter(r["blockers"]).most_common(3)),
      )


if __name__ == "__main__":
  parser = ArgumentParser(description=__doc__)
  parser.add_argument("home", type=Path)
  parser.add_argument("mode", choices=("freeze", "analyze", "audit"))
  parser.add_argument("split", nargs="?", choices=("dev", "reserve", "shadow"))
  parser.add_argument("name", nargs="?")
  parser.add_argument("--receipt")
  parser.add_argument("--protocol")
  a = parser.parse_args()
  home = a.home.resolve()
  if a.mode == "freeze":
    result = register(home)
    print(save(home / "blinded.json", result))
  else:
    if a.mode == "analyze":
      result = analyze(home, a.split, a.name, a.receipt, a.protocol)
      print(save(home / (a.name + "-report.json"), result))
      show(result)
    else:
      obj = validate(home, a.split, a.name, a.receipt, a.protocol)
      print(save(home / (a.name + "-audit.json"), obj), obj["controls"])
