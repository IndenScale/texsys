"""Run the original paired interface three times on a fixed mixed sample."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter, defaultdict
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from transfer.membership import dispatch as release  # noqa:E402
from transfer.membership.dispatch import paired, s, file_sha, digest, read, check, sign, pack  # noqa:E402
from harbor_pack import inventory  # noqa:E402

PUBLISHED = "sha256:b37b44c9b592844df83ba70dee22b13c1bf090457ff85f4a6ef890f81e432427"
SAMPLING = "sha256:60b48b4cff1571e0b736b4355a5c182a84b49d9c3259d6357427a62847741085"
NAMES = ("a", "b", "c")
MODE = "texsys.reliability/1"


def setup(w):
  path = w / "packed-form.json"
  check(file_sha(path) == PUBLISHED, "Unsigned delivery")
  data = read(path)
  check(
    data["selection"] == SAMPLING and file_sha(w / data["name"]) == data["archive"]["archive"], "Changed form release"
  )
  cohorts, index = release.load(w, SAMPLING)
  population = release.combine(cohorts, False)
  plan = population.allocate("form", SAMPLING)
  check(plan["stamp"] == data["output"]["selection"], "Changed sampling plan")
  selected = {}
  for name, scope in data["output"]["releases"].items():
    keys = scope["cases"].values()
    check(
      len(set(keys)) == scope["classes"]
      and all(index[k]["scope"] == scope["scope"] and plan["chosen"][k] == k for k in keys),
      "Changed representative set",
    )
    selected[name] = sorted(keys, key=lambda k: digest(["texsys/repetition/30", scope["scope"], index[k]["cell"]]))[:10]
  chosen = {k for items in selected.values() for k in items}
  check(len(chosen) == sum(map(len, selected.values())), "Repeated identity")
  return (
    dict(
      format=MODE,
      source=PUBLISHED,
      methods={p.name: file_sha(p) for p in (HERE / "repeat.md", Path(__file__))},
      selected=selected,
      passes=NAMES,
    ),
    index,
    plan,
    data,
  )


def initialize(w):
  policy, index, plan, publication = setup(w)
  target = w / "sample"
  check(not target.exists(), "Frozen sample already exists")
  target.mkdir()
  frozen = {}
  basin = read(w / "register.json")["batches"]
  choices = {key: group for group, keys in policy["selected"].items() for key in keys}
  stored = {}
  counts = defaultdict(Counter)
  by_kind = defaultdict(dict)
  for tag, params in basin.items():
    b = s.Batch(**params)
    if b.area == "repaired" or (b.stage != "dev" and not any(index[key]["batch"] == tag for key in choices)):
      continue
    driver, _, packets = s.read_packets(w.parent, b)
    for name, (_, packet, _) in packets.items():
      key = tag + "/" + name
      r = index[key]
      check(digest(packet) == r["packet"], "Unbound packet")
      if b.stage == "dev":
        ref = packet["choices"]["reference"]
        counts[r["scope"]][digest(ref)] += 1
        stored[digest(ref)] = ref
      if key in choices:
        by_kind[choices[key]][name] = (key, packet, driver)
  for group, chosen in sorted(by_kind.items()):
    pairs = {}
    for name, (key, packet, driver) in chosen.items():
      sign(target / "packets" / group / (name + ".json"), packet)
      pairs[name] = key
    check(set(pairs.values()) == set(policy["selected"][group]), "Incomplete sample")
    scope = publication["output"]["releases"][group]["scope"]
    frequency = counts[scope]
    mode = min(frequency, key=lambda k: (-frequency[k], k))
    home = target / "tasks" / group
    driver = next(iter(chosen.values()))[2]
    abi = driver.SCOPE
    s.lib.delivery.bundle(
      home,
      [x[1] for x in chosen.values()],
      plan["stamp"],
      project=abi["project"],
      version=abi["version"],
      title=abi["title"],
      kernel=driver.kernel,
      checker=driver.proof,
      instruction=driver.prompt,
    )
    binding = paired.register(home)
    for task, key in pairs.items():
      prior = w / "publication-form" / group / "tasks" / task
      check(
        inventory(home / "tasks" / task) == inventory(prior)
        and binding["bindings"][task]["observation"] == index[key]["visible"]
        and binding["bindings"][task]["contract"] == index[key]["contract"],
        "Rebuild changed contract or presentation",
      )
    frozen[group] = dict(
      subjects=pairs,
      source=index[min(pairs.values())]["batch"],
      registration=binding,
      settings=paired.settings(driver.proof),
      constant=dict(choice=stored[mode], support=frequency[mode], n=sum(frequency.values()), distinct=len(frequency)),
    )
    print(group, len(pairs), sum(frequency.values()), flush=True)
  check(frozen.keys() == policy["selected"].keys(), "Partial sample")
  result = dict(policy=policy, groups=frozen, tree=digest(inventory(target)))
  print(sign(w / "repetition.json", result), flush=True)


def checked(w, expected):
  root = w / "sample"
  file = w / "repetition.json"
  check(file_sha(file) == expected, "Missing study pin")
  record = read(file)
  policy, index, _, _ = setup(w)
  check(digest(record["policy"]) == digest(policy) and digest(inventory(root)) == record["tree"], "Changed policy")
  batches = read(w / "register.json")["batches"]
  for name, group in sorted(record["groups"].items()):
    driver, _ = s.Batch(**batches[group["source"]]).bind(w.parent)
    check(
      paired.settings(driver.proof) == group["settings"]
      and paired.register(root / "tasks" / name) == group["registration"],
      "Runtime or prompt drift",
    )
    packets = {}
    for task, key in group["subjects"].items():
      p = read(root / "packets" / name / (task + ".json"))
      check(digest(p) == index[key]["packet"], "Different controller")
      packets[task] = p
    yield name, group, driver, packets


def execute(w, pin, iteration):
  target = w / ("round-" + iteration)
  for name, g, driver, packets in checked(w, pin):
    paired.execute(w / "sample/tasks" / name, target / "model" / name, g["settings"], g["registration"], driver.proof)


def audit(w, pin, iteration):
  test = w / ("round-" + iteration)
  target = test / "audit"
  check(not target.exists(), "An audit is already present")
  probes = []
  groups = {}
  summaries = {}
  for name, g, driver, packets in checked(w, pin):
    side, items = paired.analyze(
      w / "sample/tasks" / name,
      target,
      test / "model" / name,
      g["settings"],
      g["registration"],
      name,
      packets,
      driver.judge,
      lambda recipe: dict(constant=g["constant"]["choice"]),
      dict(method=pin, constant=g["constant"]),
    )
    groups[name] = side
    probes.extend(items)
    summaries[name] = paired.results(side["actions"])
    print(name, {k: (v["passed"], v["optimal"]) for k, v in summaries[name]["summary"].items()}, flush=True)
  stats = paired.enriched.verify_controls(probes)
  archives = {}
  for role, path in (("model", test / "model"), ("harbor", target / "harbor")):
    file = "transfer-30-repeat-" + role + "-" + iteration + ".tar.gz"
    archives[file] = pack(path, target / file)
    with TemporaryDirectory(dir=test) as tmp:
      check(pack(path, Path(tmp) / file) == archives[file], "Archive not reproducible")
  document = dict(
    format=MODE,
    iteration=iteration,
    experiment=pin,
    engine=paired.enriched.engine(),
    groups=groups,
    standalone=stats,
    results=summaries,
    archives=archives,
  )
  location = target / "review.json"
  ref = sign(location, document)
  paired.enriched.verified(location, ref)
  print(ref, stats, flush=True)


def main():
  p = ArgumentParser(description=__doc__)
  p.add_argument("work", type=Path)
  p.add_argument("action", choices=["initialize", "execute", "audit"])
  p.add_argument("--iteration", choices=NAMES)
  p.add_argument("--pin")
  a = p.parse_args()
  w = a.work.resolve()
  if a.action == "initialize":
    initialize(w)
  else:
    check(a.pin and a.iteration, "Missing trial")
    (execute if a.action == "execute" else audit)(w, a.pin, a.iteration)


if __name__ == "__main__":
  main()
