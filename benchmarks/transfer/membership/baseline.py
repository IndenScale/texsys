"""Frozen selection audit. Reapply each old evaluator to its own and homologous decisions."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter, defaultdict
from pathlib import Path
import sys
from time import perf_counter

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import sources as s  # noqa:E402
from sources import check, file_sha, read, sign  # noqa:E402


def digest(x):
  return s.observation.fingerprint(x)


def register(w):
  summary = read(s.LAB / "evidence/reporting/summary.json")
  roster = list(s.roster(summary["inputs"]))
  pins = {b.key: vars(b) for b in roster}
  check(len(pins) == len(roster), "Duplicate signed input")
  program = {
    p.name: file_sha(p)
    for p in [
      Path(__file__),
      Path(s.__file__),
      HERE / "protocol.md",
      Path(s.visible_model.__file__),
      Path(s.observation.__file__),
      s.lib.HOME / "uv.lock",
    ]
  }
  return dict(format="texsys.membership/1", batches=pins, program=program, renames=32)


def checked(w, version):
  p = w / "register.json"
  check(file_sha(p) == version and read(p) == register(w), "Wrong baseline inputs or implementation")
  return read(p)


def identity(packet):
  return digest(dict(recipe=packet["profile"]["recipe"], runtime=packet["profile"]["runtime"]))


def audit_packet(driver, packet, source):
  result = {}
  for role, claim in source["choices"].items():
    hard, score = driver.judge(packet["profile"], packet["certificate"], claim)
    if packet is source:
      check(
        hard["digest"] == source["controls"][role]["digest"] and score == source["grades"][role],
        "Could not replicate signed controls",
      )
    check(
      not hard["product_release"] and (hard["status"] == "pass") == bool(hard["reward"]) == score["quality_available"],
      "Unqualified objective",
    )
    result[role] = dict(
      status=hard["status"],
      reward=hard["reward"],
      value=score["value"],
      rewards=score["rewards"],
      verdict=hard["digest"],
      merit=score["digest"],
    )
  return result


def series(w, policy, version, area):
  t0 = perf_counter()
  allrows = {}
  pool = defaultdict(list)
  shards = {}
  saved = {}
  for name, r in policy["batches"].items():
    b = s.Batch(**r)
    if b.area != area:
      continue
    start = perf_counter()
    driver, folder, packets = s.read_packets(w.parent, b)
    groups = defaultdict(list)
    for task, (m, p, v) in packets.items():
      profile = p["profile"]
      evaluator = digest([profile["runtime"], file_sha(Path(driver.proof.__file__)), driver.SCOPE])
      cell = digest([evaluator, m["form"]])
      identifier = name + "/" + task
      row = dict(
        batch=name,
        stage=b.stage,
        origin=m["source"],
        name=task,
        contract=m["contract"],
        visible=v,
        form=m["form"],
        scope=evaluator,
        cell=cell,
        rule=identity(p),
        packet=digest(p),
        primary=m["representative"] == task,
      )
      check(identifier not in allrows, "Repeated task")
      allrows[identifier] = row
      pool[cell].append(identifier)
      groups[cell].append(identifier)
      saved[identifier] = (driver, p)
    for keys in groups.values():
      actual = min(keys, key=lambda k: allrows[k]["origin"])
      check(
        [k for k in keys if allrows[k]["primary"]] == [actual]
        and all(packets[allrows[t]["name"]][0]["representative"] == allrows[actual]["name"] for t in keys),
        "Unexpected prior choice",
      )
    shards[name] = dict(
      input=b.pin,
      tasks=len(packets),
      classes=len(groups),
      released=folder is not None,
      ms=(perf_counter() - start) * 1000,
    )
    print(name, len(packets), len(groups), round(shards[name]["ms"]), flush=True)
  load_ms = (perf_counter() - t0) * 1000
  check(shards, "Missing area")
  cohorts = defaultdict(dict)
  for key, item in allrows.items():
    for tag in ("batch/" + item["batch"], "stage/" + item["stage"] + "/" + item["scope"], "scope/" + item["scope"]):
      cohorts[tag][key] = item
  test_start = perf_counter()
  test = {key: selection(entries, policy["renames"]) for key, entries in cohorts.items()}
  pick_ms = (perf_counter() - test_start) * 1000
  start = perf_counter()
  own = Counter()
  for k, (driver, p) in saved.items():
    own.update(v["status"] for v in audit_packet(driver, p, p).values())
  control_ms = (perf_counter() - start) * 1000
  print("checked", len(allrows), len(pool), dict(own), flush=True)
  shifts = Counter()
  moves = {}
  witnesses = {}
  start = perf_counter()
  for cell, identifiers in pool.items():
    if len(identifiers) < 2:
      continue
    pairs = {}
    for origin in identifiers:
      for dest in identifiers:
        if origin == dest:
          continue
        driver, packet = saved[dest]
        other = saved[origin][1]
        results = audit_packet(driver, packet, other)
        drift = {}
        for task, state in results.items():
          old = other["grades"][task]
          for dimension in ("status", "value", "rewards"):
            if state[dimension] != old[dimension]:
              drift.setdefault(task, []).append(dimension)
              shifts[dimension] += 1
          if state["reward"] != old["rewards"]["reward"]:
            shifts["hard"] += 1
        if drift:
          witnesses.setdefault(cell, dict(source=origin, target=dest, changes=drift, judgments=results))
        shifts["cases"] += len(results)
        shifts["pairs"] += 1
        shifts["disagreeing_pairs"] += bool(drift)
        shifts["same_data"] += int(allrows[origin]["visible"] == allrows[dest]["visible"])
        pairs.setdefault(origin, {})[dest] = dict(changed=drift, receipt=digest(results))
    moves[cell] = dict(
      members=len(identifiers),
      stamp=digest(pairs),
      disagreements=sum(bool(e["changed"]) for values in pairs.values() for e in values.values()),
    )
  cross_ms = (perf_counter() - start) * 1000
  summary = dict(
    contracts=len(saved),
    visible=len({v["visible"] for v in allrows.values()}),
    classes=len(pool),
    multi=len(moves),
    ambiguous=sum(len({allrows[k]["visible"] for k in ids}) > 1 for ids in pool.values()),
    controls=dict(own),
    cross=dict(shifts),
  )
  output = dict(
    format="texsys.membership.audit/1",
    policy=version,
    area=area,
    records=allrows,
    groups=test,
    comparisons=moves,
    first_differences=witnesses,
    summary=summary,
  )
  stamp = sign(w / ("original-" + area + ".json"), output)
  timings = dict(
    receipt=stamp, load_ms=load_ms, pick_ms=pick_ms, verify_ms=control_ms, transfer_ms=cross_ms, shards=shards
  )
  print(area, stamp, summary, sign(w / ("time-" + area + ".json"), timings), flush=True)


def selection(items, n):
  by_cell = defaultdict(list)
  for k, r in items.items():
    by_cell[r["cell"]].append(k)
  ranked = {k: sorted(ids, key=lambda ident: (items[ident]["origin"], ident)) for k, ids in by_cell.items()}

  def view(ident):
    return items[ident]["visible"]

  primary = {k: view(ids[0]) for k, ids in ranked.items()}
  reverse = sum(view(ids[-1]) != primary[k] for k, ids in ranked.items())
  reorder = []
  changed = Counter()
  for i in range(n):
    count = 0
    for cell, ids in ranked.items():
      if len(ids) < 2:
        continue
      first = min(ids, key=lambda name: (digest(["texsys/reissue/30", i, items[name]["origin"]]), name))
      if view(first) != primary[cell]:
        count += 1
        changed[cell] += 1
    reorder.append(count)
  return dict(
    classes=len(primary), tasks=len(items), primary=primary, order_flip=reverse, rename_counts=reorder, changed=changed
  )


def main():
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("action", choices=["register", "sample"])
  p.add_argument("--pin")
  p.add_argument("--area", choices=s.COLLECTIONS)
  a = p.parse_args()
  w = a.home.resolve()
  if a.action == "register":
    print(sign(w / "register.json", register(w)))
  else:
    series(w, checked(w, a.pin), a.pin, a.area)


if __name__ == "__main__":
  main()
