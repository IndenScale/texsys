"""Check retained schedules under changes of work item coordinates, never carrying a verdict across."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter, defaultdict
from dataclasses import replace
from pathlib import Path
from random import Random
import sys
from time import perf_counter

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import baseline  # noqa:E402
from baseline import s, check, sign, read, digest, file_sha  # noqa:E402
import transport  # noqa:E402
from transport import Schedule, identify, Alignment  # noqa:E402

sys.path.insert(0, str(s.LAB / "grid"))
import reduction as grid  # noqa:E402

REGISTER = "sha256:9f0c7363aed5ebad80da13d4ef5728a5e30d8e2a571291c97086f8fe1dbef509"
HISTORIC = "sha256:cc0583cfa048af1bced858f420c04c745c568264764deba202dab66d577e33b2"
SITES = "sha256:5b146e4927351c7e54a5259f4afd47623fa43a4d428e04d899ff491c8746f162"


def assurance(w):
  baseline.checked(w, REGISTER)
  previous = s.LAB / "evidence/transfer-8"
  check(
    file_sha(previous / "reduction-01.json") == HISTORIC
    and file_sha(previous / "measure.json") == SITES
    and file_sha(Path(grid.__file__)) == read(previous / "reduction-01.json")["method"],
    "Wrong historical controls",
  )
  return dict(
    format="texsys.index-replay/1",
    cohort=REGISTER,
    duties=HISTORIC,
    physical=SITES,
    modules={
      x.name: file_sha(x)
      for x in (
        Path(transport.__file__),
        Path(__file__),
        HERE / "method.md",
        Path(grid.__file__),
        Path(grid.window.__file__),
      )
    },
    base={k: file_sha(w / f"original-{k}.json") for k in ("native", "repaired")},
  )


def mark(v):
  return (v["status"], v["reward"], v["quality"]["value"] if v["quality"] else None)


def judge(job, candidate):
  data = None if candidate is None else grid.encode(candidate)
  if job["family"] == "legacy":
    value = grid.evaluate(job["profile"], data)
    check(mark(value) == mark(grid.window.evaluate(job["second"], data)), "Legacy and window contract differ")
  elif job["family"] == "meter":
    value = grid.window.evaluate(job["profile"], data)
    rec = job["profile"]["recipe"]
    truth, metrics = grid.oracle(rec["observed"], rec["study"], candidate)
    check(
      truth == value["status"] and (metrics[0] if metrics else None) == mark(value)[2],
      "Disagreement with independent load calculation",
    )
  else:
    value, graded = job["driver"].judge(job["profile"], job["cert"], candidate)
    check(mark(value)[2] == graded["value"], "Unsigned objective")
  return mark(value)


def wrap(profile, design, family, **options):
  schedule = Schedule.from_rule(profile["recipe"])
  return dict(profile=profile, reference=design, family=family, work=schedule, order=identify(schedule), **options)


def boards(w, area):
  check(area in ("native", "repaired"), "Unknown native selection")
  prior = read(w / f"original-{area}.json")
  rows = {}
  for item in read(w / "register.json")["batches"].values():
    b = s.Batch(**item)
    if b.area != area or b.slice != "wiring":
      continue
    driver, folder, packets = s.read_packets(w.parent, b)
    for n, (m, p, v) in packets.items():
      key = b.key + "/" + n
      check(digest(p) == prior["records"][key]["packet"], "Task reissued")
      job = wrap(
        p["profile"], p["choices"]["reference"], "wiring", driver=driver, cert=p["certificate"], choices=p["choices"]
      )
      check(job["order"].problem == m["form"], "Independent canonical labelling differs")
      rows[key] = job
  return rows


def previous(w):
  indexed = read(s.LAB / "evidence/transfer-8/reduction-01.json")["receipts"]
  known = {}
  duplicates = {}
  records = set()
  rows = {}
  for part, k, profile, ref, _ in grid.stream(w.parent / "packets2", w.parent / "intake7"):
    name = part + "/" + k
    other = grid.projected(profile)
    check(
      indexed[name]["reference"] == profile["digest"] and indexed[name]["projected"] == other["digest"],
      "Altered historical question",
    )
    records.add(name)
    master = known.setdefault(profile["digest"], name)
    if master != name:
      duplicates[name] = master
      continue
    job = wrap(profile, ref, "legacy", second=other)
    check(judge(job, ref)[1] == 1, "Unexpected control failure")
    rows[name] = job
  check(records == indexed.keys(), "Missing source")
  return rows, duplicates


def grouped(rows, mode):
  cells = defaultdict(list)
  for k, t in rows.items():
    cells[t["order"].problem].append(k)
  results = {}
  totals = Counter(inputs=len(rows), forms=len(cells))
  for tag, names in sorted(cells.items()):
    if len(names) < 2:
      continue
    totals["shared"] += 1
    receipts = []
    local = Counter()
    for key in sorted(names):
      src = rows[key]
      controls = src.get("choices", {"reference": src["reference"]})
      before = src["work"]
      expected = {k: judge(src, v) for k, v in controls.items()}
      for name in sorted(names):
        obj = rows[name]
        if key == name or (mode == "crossover" and src["family"] == obj["family"]):
          continue
        after = obj["work"]
        changes = Alignment.between(before, after, labels=(src["order"], obj["order"]))
        reverse = changes.reverse(before, after)
        stats = Counter()
        audit = []
        for k, candidate in controls.items():
          verdict = judge(obj, candidate)
          try:
            moved = changes.apply(before, after, candidate)
          except ValueError:
            check(not expected[k][1] and not verdict[1], "Malformed source or raw copy became qualified")
            stats["malformed"] += 1
            moved = candidate
          else:
            check(reverse.apply(after, before, moved) == candidate, "Noninvertible relocation")
            stats["valid_input"] += 1
          result = judge(obj, moved)
          stats["cases"] += 1
          stats["direct_difference"] += int(expected[k] != verdict)
          stats["qualified"] += int(result[1])
          stats["aligned_difference"] += int(result != expected[k])
          audit.append((k, expected[k], verdict, result, digest(moved)))
        stats["pairs"] = 1
        stats["old_pairs"] = int(bool(stats["direct_difference"]))
        stats["broken"] = int(bool(stats["aligned_difference"]))
        local.update(stats)
        receipts.append(
          dict(
            source=key,
            target=name,
            bijection=changes.indexes,
            proof=changes.proof,
            marks=digest(audit),
            totals=dict(stats),
          )
        )
    totals.update(local)
    if receipts:
      results[tag] = dict(stats=dict(local), receipts=receipts)
  return dict(summary=dict(totals), cohorts=results)


def negative_tests(work, after, alignment, initial):
  bad = list(after.loads)
  bad[0] += 1
  used = list(after.occupied)
  used[0] = (next(x for x in range(4096) if all(x not in row for row in used)),)
  for k, v in dict(
    loads=tuple(bad), occupied=tuple(used), capacity=after.capacity + 1, horizon=after.horizon + 1
  ).items():
    try:
      alignment.apply(work, replace(after, **{k: v}), initial)
    except ValueError:
      continue
    raise ValueError("Accepted stale binding: " + k)


def power(w):
  record = read(s.LAB / "evidence/transfer-8/measure.json")
  rng = Random(290083)
  cases = {}
  sizes = {}
  for stage, directory in [("dev", "dev-01"), ("reserve", "first")]:
    loc = w.parent / "physical8"
    stamp = record["stages"][stage]["content"]
    root, _ = grid.dossier.check(loc / stage, loc / directory, stamp)
    cat = read(root / "catalog.json")
    sizes[stage] = len(cat["groups"])
    for name, row in cat["tasks"].items():
      if row["family"] != "batch":
        continue
      title, profile, metadata, ref, controls = read(root / "parts" / row["scope"] / "jobs" / (name + ".json"))
      check(title == name and profile["digest"] == row["contract"] == metadata["contract"], "Power contract changed")
      job = wrap(profile, ref, "meter")
      initial = judge(job, ref)
      check(initial[1], "No valid original")
      variants = []
      z = job["work"]
      for scale in (1, 2, 3):
        order = rng.sample(range(z.size), z.size)
        perm = {source: i for i, source in enumerate(order)}
        f = dict(
          weights=[scale * z.loads[i] for i in order],
          exclusive=[sorted(4095 - a for a in z.occupied[i]) for i in order],
        )
        policy = dict(profile["recipe"]["study"], capacity=scale * z.capacity)
        lineage = dict(
          origin="urn:" + profile["digest"],
          seal=profile["digest"],
          facts=digest(f),
          extractor=file_sha(Path(__file__)),
          evidence=digest([order, scale]),
        )
        new = grid.window.bind(f, policy, lineage, sorted(perm[i] for i in profile["witness"]))
        target = wrap(new, None, "meter")
        after = target["work"]
        alignment = Alignment.between(z, after)
        negative_tests(z, after, alignment, ref)
        samples = [ref, {"plan": [0] * z.size}]
        for _ in range(128):
          values = ref["plan"].copy()
          index = rng.randrange(z.size)
          values[index] = (values[index] + rng.randrange(1, z.horizon)) % z.horizon
          samples.append({"plan": values})
        counts = Counter()
        traces = []
        for candidate in samples:
          aligned = alignment.apply(z, after, candidate)
          expected = judge(job, candidate)
          unadapted = judge(target, candidate)
          found = judge(target, aligned)
          counts[expected[0]] += 1
          counts["unadapted"] += int(unadapted != expected)
          counts["changed"] += int(found != expected)
          traces.append([candidate, aligned, expected, unadapted, found])
        variants.append(
          dict(
            contract=new["digest"],
            scale=scale,
            indexes=alignment.indexes,
            certificate=alignment.proof,
            stats=dict(counts),
            cases=digest(traces),
            negative=4,
          )
        )
      cases[profile["digest"]] = dict(items=z.size, variants=variants)
  return dict(sites=sizes, contracts=cases)


def main():
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("op", choices=["freeze", "native", "repaired", "legacy", "crossover", "meter"])
  p.add_argument("--pin")
  p.add_argument("--rerun", action="store_true")
  a = p.parse_args()
  home = a.home.resolve()
  policy = assurance(home)
  place = home / "relocation.json"
  if a.op == "freeze":
    print(sign(place, policy))
    return
  check(file_sha(place) == a.pin and read(place) == policy, "Changed alignment policy")
  begin = perf_counter()
  if a.op == "meter":
    data = power(home)
    print(data["sites"], len(data["contracts"]), flush=True)
  else:
    if a.op in ("legacy", "crossover"):
      members, duplicates = previous(home)
    else:
      members, duplicates = boards(home, a.op), {}
    if a.op == "crossover":
      members.update(boards(home, "native"))
    print(a.op, len(members), "contracts", len(duplicates), "aliases", flush=True)
    data = grouped(members, a.op)
    data["aliases"] = duplicates
    print(data["summary"], flush=True)
  receipt = sign(
    home / (a.op + "-relocated.json"), dict(format="texsys.relocation/1", policy=a.pin, mode=a.op, details=data)
  )
  print(receipt, round(perf_counter() - begin, 3), flush=True)
  if not a.rerun:
    sign(home / (a.op + "-relocated-time.json"), dict(report=receipt, elapsed_ms=(perf_counter() - begin) * 1000))


if __name__ == "__main__":
  main()
