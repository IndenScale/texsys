"""Reissue complete, deterministic mixed-domain samples without choosing on model or reference answers."""

from argparse import ArgumentParser
from collections import defaultdict, Counter
from dataclasses import replace
from pathlib import Path
import sys
from time import perf_counter
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import baseline  # noqa:E402
from baseline import s, file_sha, digest, check, sign, read  # noqa:E402
import membership as m  # noqa:E402
from verified_runs import pack, paired  # noqa:E402

PREVIOUS = "sha256:9f0c7363aed5ebad80da13d4ef5728a5e30d8e2a571291c97086f8fe1dbef509"
VERSION = "texsys.dispatch.coverage/1"
MODES = ("contract", "visible", "form")


def policy(w):
  baseline.checked(w, PREVIOUS)
  return dict(
    format=VERSION,
    registration=PREVIOUS,
    algorithms={
      p.name: file_sha(p)
      for p in [
        Path(__file__),
        Path(m.__file__),
        HERE / "method.md",
        Path(paired.__file__),
        s.LAB / "intake/shipment.py",
        Path(s.lib.delivery.__file__),
      ]
    },
    studies={area: file_sha(w / f"original-{area}.json") for area in s.COLLECTIONS},
  )


def load(w, ref):
  location = w / "dispatch.json"
  check(ref and file_sha(location) == ref and read(location) == policy(w), "Dispatch method changed")
  subsets = {}
  rows = {}
  for area in s.COLLECTIONS:
    doc = read(w / f"original-{area}.json")
    check(doc["area"] == area and doc["policy"] == PREVIOUS, "Study mismatch")
    group = {}
    for key, r in doc["records"].items():
      q = m.Question(key, r["contract"], r["visible"], r["rule"], r["scope"], r["form"])
      check(q.cell == r["cell"] and key not in rows, "Unknown class or key reuse")
      group[key] = q
      rows[key] = r
    subsets[area] = m.Population(group.values())
  return subsets, rows


def groups(area, population, rows):
  members = defaultdict(list)
  for key, q in population.rows.items():
    r = rows[key]
    members["batch/" + r["batch"]].append(q)
    members["stage/" + r["stage"] + "/" + r["scope"]].append(q)
    members["scope/" + r["scope"]].append(q)
  return {tag: m.Population(entries) for tag, entries in members.items()}


def replay(area, population, rows, legacy, repetitions):
  buckets = groups(area, population, rows)
  check(buckets.keys() == legacy.keys(), "Grouping differs from baseline")
  details = {}
  for tag, bag in buckets.items():
    earlier = legacy[tag]
    chosen = bag.visible_set()
    check(earlier["primary"].keys() == chosen.keys() and len(earlier["rename_counts"]) == repetitions, "Changed groups")
    reverse = m.Population(reversed(list(bag.rows.values())))
    check(reverse.visible_set() == chosen, "Reverse enumeration changed selection")
    legacy_delta = []
    for i in range(repetitions):
      labels = {k: digest(["texsys/reissue/30", i, rows[k]["origin"]]) for k in bag.rows}
      renamed = [replace(q, key=labels[k] + "/" + k, contract=digest([i, q.contract])) for k, q in bag.rows.items()]
      check(m.Population(renamed).visible_set() == chosen, "Renaming changed observation")
      order = sorted(bag.rows, key=lambda k: (labels[k], k))
      current = {}
      for k in order:
        q = bag.rows[k]
        current.setdefault(q.cell, q.visible)
      legacy_delta.append(sum(earlier["primary"][k] != v for k, v in current.items()))
    check(legacy_delta == earlier["rename_counts"], "Earlier ordering could not be reproduced")
    changed = {cell: q.key for cell, q in bag.choose().items() if q.visible != earlier["primary"][cell]}
    details[tag] = dict(
      **bag.describe(),
      changed=changed,
      renames=sum(legacy_delta),
      reverse=earlier["order_flip"],
      exposed=len(earlier["changed"]),
      new_swaps=0,
    )
  return details


def verify_chain(population, rows, ref):
  shards = defaultdict(list)
  per_stage = defaultdict(list)
  for key, q in population.rows.items():
    r = rows[key]
    shards[r["batch"]].append(q)
    per_stage[(r["batch"].split("/")[0], r["stage"], q.scope)].append(q)
  selected = {}
  for mode in MODES:
    local = [q for shard in shards.values() for q in m.Population(shard).choose(mode).values()]
    combined = m.Population(local).choose(mode)
    check(combined == population.choose(mode), "Fragmentation affected sample")
    claim = population.allocate(mode, ref)
    check(combined == population.verify(claim, mode, ref), "Allocation mismatch")
    selected[mode] = dict(retained=len(combined), local=len(local), attestation=claim["stamp"])
  earlier = m.Population([])
  stages = {}
  chronology = ("layouts", "power", "cable", "heat", "native", "repaired")
  for area in chronology:
    for stage in ("dev", "first", "second", "archived"):
      for (a, p, scope), units in sorted(per_stage.items()):
        if (a, p) != (area, stage):
          continue
        current = m.Population(units)
        role = current.classify(earlier)
        incoming = current.unseen(earlier, "form")
        previously = current.unseen(earlier, "visible")
        stages["/".join((area, stage, scope))] = dict(
          **current.describe(),
          prior=dict(Counter(role.values())),
          new_forms=len(incoming.forms),
          new_views=len(previously.observations),
        )
        earlier = earlier.join(current)
  check(
    earlier.rows == population.rows
    and sum(x["new_forms"] for x in stages.values()) == len(earlier.forms)
    and sum(x["new_views"] for x in stages.values()) == len(earlier.observations),
    "Inconsistent novelty counts",
  )
  return dict(totals=population.describe(), modes=selected, stage=stages)


def perturb(population):
  chosen = population.choose()
  by_class = defaultdict(list)
  for q in population.rows.values():
    by_class[q.cell].append(q)
  outcomes = Counter()
  for cell, prior in chosen.items():
    only = m.Population(by_class[cell])
    changed = m.Population(q for q in only.rows.values() if q.key != prior.key)
    current = changed.choose()
    if not current:
      outcomes["withdrawn"] += 1
    elif current[cell].visible == prior.visible:
      outcomes["same_visible"] += 1
    else:
      outcomes["changed_visible"] += 1
    check(changed.join(m.Population([prior])).choose() == only.choose(), "Insertion history changed selection")
    altered = replace(
      prior, key=prior.key + "/copy", contract=digest([prior.contract, "copy"]), rule=digest([prior.rule, "drift"])
    )
    try:
      only.join(m.Population([altered]))
    except ValueError as e:
      check("different grading obligations" in str(e), "Unrelated error")
      outcomes["conflict"] += 1
    else:
      raise ValueError("Hidden criterion drift accepted")
  return dict(outcomes)


def audit(w, ref):
  cohorts, records = load(w, ref)
  churn = {}
  panels = {}
  for k, population in cohorts.items():
    d = read(w / f"original-{k}.json")
    churn[k] = replay(k, population, records, d["groups"], 32)
    panels[k] = groups(k, population, records)
  change = {}
  for label, pop in panels["native"].items():
    if not label.startswith("stage/"):
      continue
    other = panels["repaired"][label]
    old = m.Population(pop.choose().values())
    new = m.Population(other.choose().values())
    links = m.match(old, new, original=ref, current=ref)
    check(not links["withdrawn"], "Unchanged representative lost")
    change[label] = dict(shared=len(links["links"]), added=len(links["added"]), removed=len(links["withdrawn"]))
  initial = combine(cohorts, False)
  amended = combine(cohorts, True)
  return dict(
    format=VERSION,
    policy=ref,
    initial=verify_chain(initial, records, ref),
    fixed=verify_chain(amended, records, ref),
    tests=perturb(initial),
    replay=churn,
    correspondence=change,
  )


def combine(cohorts, corrected):
  omit = "native" if corrected else "repaired"
  return m.Population(q for area, c in cohorts.items() if area != omit for q in c.rows.values())


def publish(w, ref, out, selected_axis):
  cohorts, records = load(w, ref)
  group = combine(cohorts, False)
  plan = group.allocate(selected_axis, ref)
  reps = group.verify(plan, selected_axis, ref)
  included = {v.key: v for v in reps.values()}
  by_scope = defaultdict(list)
  drivers = {}
  registry = baseline.checked(w, PREVIOUS)
  output = {}
  for name, item in registry["batches"].items():
    if item["area"] == "repaired":
      continue
    batch = s.Batch(**item)
    if not any(records[k]["batch"] == name for k in included):
      continue
    driver, root, packets = s.read_packets(w.parent, batch)
    descriptor = dict(scope=driver.SCOPE, proof=file_sha(Path(driver.proof.__file__)))
    for task, (entry, packet, visible) in packets.items():
      key = name + "/" + task
      if key not in included:
        continue
      question = m.Question.from_packet(key, descriptor, packet, entry["form"], visible)
      check(included[key] == question and digest(packet) == records[key]["packet"], "Source changed on publication")
      scope = question.scope
      drivers[scope] = driver
      by_scope[scope].append((packet, question))
  check(sum(map(len, by_scope.values())) == len(included), "Unpublished tasks")
  for scope, records_for_scope in sorted(by_scope.items()):
    driver = drivers[scope]
    ctx = driver.SCOPE
    name = ctx["project"]
    check(name not in output, "Conflicting dataset roots")
    home = out / name
    units = {p["name"]: q for p, q in records_for_scope}
    check(len(units) == len(records_for_scope), "Task alias")
    packets = [p for p, q in records_for_scope]
    stats = s.lib.delivery.bundle(
      home,
      packets,
      plan["stamp"],
      project=name,
      version=ctx["version"],
      title=ctx["title"],
      kernel=driver.kernel,
      checker=driver.proof,
      instruction=driver.prompt,
    )
    delivery = paired.register(home)
    check(
      delivery["bindings"].keys() == units.keys()
      and all(
        v["observation"] == units[k].visible and v["contract"] == units[k].contract
        for k, v in delivery["bindings"].items()
      ),
      "Visible input changed",
    )
    output[name] = dict(scope=scope, manifest=delivery["manifest"], cases={k: v.key for k, v in units.items()}, **stats)
    print(name, len(units), flush=True)
  sign(out / "allocation.json", plan)
  sign(out / "cohorts.json", output)
  return dict(selection=plan["stamp"], releases=output)


def main():
  ap = ArgumentParser(description=__doc__)
  ap.add_argument("home", type=Path)
  ap.add_argument("action", choices=["freeze", "measure", "publish"])
  ap.add_argument("--pin")
  ap.add_argument("--sample", choices=["form", "visible"], default="form")
  ap.add_argument("--repeat", action="store_true")
  args = ap.parse_args()
  w = args.home.resolve()
  start = perf_counter()
  if args.action == "freeze":
    print(sign(w / "dispatch.json", policy(w)))
    return
  if args.action == "measure":
    info = audit(w, args.pin)
    print(info["initial"]["totals"], info["fixed"]["totals"], info["tests"])
    print(sign(w / "stability.json", info), perf_counter() - start)
    return
  out = w / ("publication-" + args.sample + ("-repeat" if args.repeat else ""))
  out.mkdir()
  issued = publish(w, args.pin, out, args.sample)
  name = "texsys-harbor-v30-" + args.sample + ".tar.gz"
  with TemporaryDirectory(dir=w) as tmp:
    path = Path(tmp) / name
    archived = pack(out, path)
    if args.repeat:
      check(file_sha(w / name) == archived["archive"], "Reissued archive differs")
    else:
      check(not (w / name).exists(), "Archive exists")
      path.rename(w / name)
  record = dict(format=VERSION, selection=args.pin, output=issued, name=name, archive=archived)
  print(sign(w / ("packed-" + args.sample + ".json"), record), archived, round(perf_counter() - start, 2))


if __name__ == "__main__":
  main()
