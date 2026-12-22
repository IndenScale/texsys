"""Blind linkage of whole-collection intake attempts, bounded staging, decision baselines and prior identities."""

from argparse import ArgumentParser
from pathlib import Path
from time import perf_counter
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[2] / "tools/environment_factory/time_series")]
import periodic as current  # noqa: E402
from periodic import local  # noqa: E402
import all_windows as middle  # noqa: E402
import single  # noqa: E402
import partition  # noqa: E402
from separation import plans  # noqa: E402
import before  # noqa: E402

check = local.check
load = local.load
seal = local.file_sha
version = local.fingerprint
PARTS = {
  "dev": "sha256:f2bc396933fdcfa8b57dd94c255abd59ddd8624381c5ce0575c9da740f724d25",
  "reserve": "sha256:9f9e86fd643de91305f9fce944602c220b39643d481716a967ab4c1250c147ea",
  "superseded": "sha256:4a7fc186cdc19e1892e33b8199633d481bfec1bfdb0e0bf74f7a65c353b636dc",
}
RUNS = {
  "single": (
    single,
    "dev-a",
    "sha256:33df9568aac8f5e5af7abc91aa375e250fcfdbb24b64ddecd50757c7e8945adc",
    "sha256:f1bae63a8617162c11c5a42095f26f917730bd32dfe256662e06e5c5118db760",
  ),
  "dev": (
    middle,
    "dev-b",
    "sha256:a15696c54c343cc0a54bc0e0d5dab882d0c92e3242c4abada2a6061b422a6cfa",
    "sha256:d2c6a573267c336949baeb1e167b4f83d825fe9636780aa8bf926e99624883fd",
  ),
  "exact": (
    current,
    "dev-c",
    "sha256:fb5becf705dacd3f7f5d421ce6fd713bee7d3019db0ac6c3eb481b785a965a68",
    "sha256:58703d5ba6bc5975b0817418fc05d51834bedbb40430159a4808757a7fa088fe",
  ),
}
MODEL = dict(id="Qwen4-35B-A3B-oQ8e", max_tokens=3072, max_turns=3, temperature=0)
BANDS = (0, 90, 95, 98, 100)


def baseline(work, split):
  path = work / ("prior-" + split + ".json")
  check(
    seal(path) == PARTS[split]
    and seal(work / "downloads.json") == "sha256:68695319b990fe48cb31605f0a477c1c6352e567287c04ea1658d92448635277",
    "Unsealed inputs",
  )
  report = load(path)
  check(
    report["program"] == seal(HERE / "before.py") and report["split"] == split and report["pool"] == before.POOL,
    "Changed policy",
  )
  files = before.scope(work, split)
  check(
    files == {k: row["source"] for k, row in report["records"].items()} and all(row["seal"] for row in files.values()),
    "Incomplete baseline",
  )
  return files


def snapshot(work, split, create=False):
  source = work / "originals" / split
  target = work / ("input-" + split)
  index = baseline(work, split)
  if create:
    start = perf_counter()
    snap = partition.stage(source, target)
    elapsed = round(1000 * (perf_counter() - start), 4)
    local.write(work / ("elapsed-" + split + ".json"), dict(ms=elapsed, index=seal(target / "index.json")))
  else:
    snap = load(target / "index.json")
    partition.verify(source, target, snap)
  check(
    snap["entries"] == {v["path"]: dict(bytes=v["size"], seal=v["seal"]) for v in index.values()}, "Partition mismatch"
  )
  return target / "data", snap


def release(work, name, split="dev", pin=None):
  if split == "dev":
    driver, folder, expected, engine = RUNS[name]
  else:
    driver = current
    folder = name
    expected = pin
    engine = RUNS["exact"][3]
  check(version(local.batches.freeze(driver)) == engine, "Modified engine")
  root = local.batches.trusted(driver, work / folder, expected)
  path = work / ("input-" + split) / "data"
  check(load(root / "inputs.json") == local.batches.discover(path)[1], "Changed staged source")
  return root


def packets(root):
  items = load(root / "report.json")["tasks"]
  return {
    k: load(root / "parts" / row["source"] / "packet.json") for k, row in items.items() if row["representative"] == k
  }


def fit(root):
  records = packets(root)
  if not records:
    return {}
  candidates = plans().points
  fees = list(next(iter(records.values()))["profile"]["recipe"]["study"]["hourly_cost"])
  cost = [110 * n + 18 * b + sum(v * w for v, w in zip(flags, fees, strict=True)) for n, b, *flags in candidates]
  table = []
  for record in records.values():
    cert = record["certificate"]["proof"]
    masks = list(map(lambda m: int(m, 16), cert["masks"]))
    table.append([cert["value"] if masks[i // 64] & (1 << (i % 64)) else 0 for i in range(len(candidates))])
  probes = {}
  for threshold in BANDS:
    ranks = []
    for j, p in enumerate(cost):
      items = [row[j] for row in table]
      hits = sum(v > 0 and 100 * v >= threshold * p for v in items)
      ranks.append((-hits, -sum(items) / p, p, j))
    neg, _, price, winner = min(ranks)
    probes["constant" if not threshold else "fixed" + str(threshold)] = dict(
      plan=list(candidates[winner]), count=-neg, threshold=threshold, cost=price
    )
  return dict(tasks=len(table), tested=len(candidates), policies=probes)


def alternatives(r, policies):
  f = r["observed"]
  duty = f["scenarios"][0] if "scenarios" in f else f["duty_w"]
  one = dict(r, family="cyclic", observed=dict(step_s=f["step_s"], kind=f["kind"], duty_w=duty))
  p = r["study"]["rating_w"]
  highest = min(9, 1 + (max(duty) + p - 1) // p)
  summed = 1 + (sum(duty) + p * len(duty) - 1) // (p * len(duty))
  answer = single.proof.solve(one)[1]
  return dict(
    **{k: dict(plan=v["plan"]) for k, v in policies["policies"].items()},
    nameplate=dict(plan=[highest, 0] + [1] * 6),
    mean=dict(plan=[max(3, summed), 0] + [1] * 6),
    peak_optimum=answer,
    largest=dict(plan=[9, 8] + [1] * 6),
  )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("work", type=Path)
  p.add_argument("split", choices=PARTS)
  p.add_argument("--create", action="store_true")
  a = p.parse_args()
  folder, snap = snapshot(a.work.resolve(), a.split, a.create)
  print(seal(folder.parent / "index.json"))
  if a.split == "dev":
    for label in RUNS:
      print(label, fit(release(a.work.resolve(), label)))
