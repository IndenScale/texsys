"""Exact common-answer ceilings and development-only policy transfer, without changing any model input."""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
import sys
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import run_study as batch  # noqa:E402
from run_study import check, file_sha, read, sign, fingerprint, heat  # noqa:E402
import blind_design as attack  # noqa:E402

POLICY = "sha256:716571352742a96776bd0c24578190f4e029808cfd89b257dc0b06bed80746c8"
PIN = {
  "dev": dict(
    controls="sha256:94b07bb5dc898cf0ce4ef430342a16a936789b9c67ae655f3d4a75984562b3ae",
    run="sha256:56ca69ae1b86e5060a5ae9107980ad9f9dda4a6a1f14c71f852c0038b9a42bfc",
    trial="sha256:f9e5b06183ca397da542e978f1e121515c0672340ecc1d6d235f379a190cab4d",
  ),
  "first": dict(
    controls="sha256:a22585b0897005251770564a86d7392131a566663ab0f29fbc84c8f83ed8ce6b",
    run="sha256:9f2e8f1c2fe9ba205e6989d122abe41b5a84495be115ef58ccb8eedbf22c434c",
    trial="sha256:1baa731a0fddf974fdd7a589943eb2d7917d7f78e9e676e66226228629a9acc9",
  ),
  "second": dict(
    controls="sha256:2cb2c0c4782c7b6b39db76c577c9b9d7e80133db9a8278162737d867e2ecb5ce",
    run="sha256:a942034b24f0af3ba8a1c6130e44459ebbc7969edcf44504a6d8a4c23e21a847",
    trial="sha256:c2a68432013a3cc9f8a8f72f13818a3d6a779f925971e34d249c1a3bc55f3f3f",
  ),
}
TIERS = dict(hard=None, five=5, optimal=0)


def records(home, phase):
  pins = PIN[phase]
  driver, release = batch.reopen(home, phase, pins["run"])
  control = home / ("controls-" + phase + ".json")
  filename = home / ("trial-" + phase) / "input.json"
  check(file_sha(control) == pins["controls"] and file_sha(filename) == pins["trial"], "Different calibration")
  reports = {r["task"]: r for r in read(control)["records"].values() if r.get("task")}
  units, packets = batch.paired.packets(release)
  check(units == read(filename)["units"] and units.keys() == reports.keys(), "Wrong exercise set")
  inputs = {}
  for name, p in sorted(packets.items()):
    rule = p["profile"]["recipe"]
    theory = heat.service.formulation(rule)
    upper = p["certificate"]["proof"]["value"]
    info = reports[name]["census"]
    check(info["value"] == upper and units[name]["form"] == reports[name]["signature"], "Mislinked solution")
    inputs[name] = dict(study=theory, value=upper, rule=rule, packet=p, census=info, form=units[name]["form"])
  return driver, inputs


def count_policies(pool):
  names = list(pool)
  result = {}
  for tier, v in TIERS.items():
    domain = [attack.band(row["study"], row["value"], v) for row in pool.values()]
    witness = attack.solve(domain)
    witness["covered"] = [names[i] for i in witness["covered"]]
    result[tier] = witness
  return result


def grid(record):
  """Re-read dispatch intervals and check against the raw NumPy enumeration receipt."""
  model = record["study"]
  tensor = bytearray()
  for prefix, lo, hi in model.runs(3):
    base = bytes(prefix)
    for last in range(lo, hi + 1):
      tensor.extend(base)
      tensor.append(last)
  trace = record["census"]
  check(
    "sha256:" + sha256(tensor).hexdigest() == trace["full_grid"] and len(tensor) == trace["dispatches"] * 4,
    "Changed interval image",
  )
  return np.frombuffer(tensor, dtype=np.uint8).reshape(-1, 4).astype(np.int64)


def enumerate_attack(pool, maxima):
  # Every input must use the same monotone installation rows. Replacing any
  # feasible plant with its canonical minimum then preserves every existing hit.
  sample = next(iter(pool.values()))
  o = sample["rule"]["observed"]
  study = sample["rule"]["study"]
  flows = o["rate_lh"]
  size = study["max_active"] + 1
  s = study["spare"]
  cap = study["skid_lh"]
  check(size <= 256 and len(pool) < 65535, "Outside exact counting domain")
  totals = {key: np.zeros(size**4, dtype=np.uint16) for key in TIERS}
  for record in pool.values():
    k = record["rule"]
    check(
      fingerprint(study) == fingerprint(k["study"]) and k["observed"]["rate_lh"] == flows and min(study["charges"]) > 0,
      "Mixed installation assumptions",
    )
    points = grid(record)
    peak = np.maximum(points[:, 0] + points[:, 1], points[:, 2] + points[:, 3])
    needed = np.column_stack([peak + s, *((peak * f + n - 1) // n + s for f, n in zip(flows, cap, strict=True))])
    installed = np.column_stack([needed, points])
    check(np.all(installed <= np.array(record["study"].upper)), "Infeasible minimum")
    price = installed @ np.array(record["study"].tariff, dtype=np.int64)
    check(
      int(price.min()) == record["value"]
      and int(np.count_nonzero(price == record["value"])) == record["census"]["optimal"],
      "Mismatched minimizers",
    )
    ids = points @ np.array([size**3, size**2, size, 1], dtype=np.int64)
    check(np.all(np.diff(ids) > 0), "Duplicated dispatch vector")
    for t, fee in TIERS.items():
      accept = ids if fee is None else ids[100 * price <= (100 + fee) * record["value"]]
      totals[t][accept] += 1
  results = {}
  for t, counts in totals.items():
    high = int(counts.max())
    check(high == maxima[t]["value"], "Maximal coverage mismatch")
    i = int(counts.argmax())
    dispatch = [i // size**j % size for j in (3, 2, 1, 0)]
    peak = max(sum(dispatch[:2]), sum(dispatch[2:]))
    plant = [peak + s, *((peak * f + n - 1) // n + s for f, n in zip(flows, cap, strict=True))]
    results[t] = dict(
      count=high,
      witness=plant + dispatch,
      histogram=np.bincount(counts).tolist(),
      assignments=size**4,
      digest="sha256:" + sha256(counts.astype("<u2").tobytes()).hexdigest(),
    )
  return results


def assess(driver, records, decision):
  output = {}
  for name, record in records.items():
    p = record["packet"]
    verdict, rating = driver.judge(p["profile"], p["certificate"], dict(plan=decision))
    ok = bool(verdict["reward"])
    check(record["study"].admits(decision) == ok, "Hard decision disagreement")
    fee = attack.dot(record["study"].tariff, decision)
    check(rating["value"] == (fee if ok else None), "Score drift")
    output[name] = dict(
      status=verdict["status"],
      five=ok and 100 * fee <= 105 * record["value"],
      hard=ok,
      optimal=ok and fee == record["value"],
      value=rating["value"],
      decision=verdict["digest"],
    )
  return output


def policies(home):
  batch.method(home, POLICY)
  driver, training = records(home, "dev")
  anchors = count_policies(training)
  for level, trial in anchors.items():
    outputs = assess(driver, training, trial["choice"])
    check(trial["covered"] == [k for k, v in outputs.items() if v[level]], "Training coverage mismatch")
  paths = [
    Path(__file__),
    Path(attack.__file__),
    Path(attack.__file__).with_name("test_blind_design.py"),
    HERE / "blind.md",
  ]
  return dict(
    format="texsys.constant.review/1",
    method=POLICY,
    cohort=PIN,
    thresholds=TIERS,
    modules={v.name: file_sha(v) for v in paths},
    strategies=anchors,
  )


def replay(home, policy):
  fresh = set()
  reports = {}
  for phase in PIN:
    driver, items = records(home, phase)
    new = sorted(n for n, v in items.items() if v["form"] not in fresh)
    fresh.update(v["form"] for v in items.values())
    top = count_policies(items)
    alternate = enumerate_attack(items, top)
    actual = {}
    for t in TIERS:
      check(
        top[t]["value"] == sum(v[t] for v in assess(driver, items, alternate[t]["witness"]).values()),
        "Off-target optimum",
      )
      scored = assess(driver, items, top[t]["choice"])
      check(top[t]["covered"] == [k for k, m in scored.items() if m[t]], "Incorrect fixed answer certificate")
      constant = policy["strategies"][t]["choice"]
      tested = assess(driver, items, constant)
      actual[t] = dict(
        constant=constant,
        decisions=tested,
        totals={j: sum(v[j] for v in tested.values()) for j in TIERS},
        fresh={j: sum(tested[n][j] for n in new) for j in TIERS},
      )
    reports[phase] = dict(
      n=len(items),
      forms={k: r["form"] for k, r in items.items()},
      unseen=new,
      posthoc=top,
      full=alternate,
      transferred=actual,
    )
    print(
      phase,
      len(items),
      len(new),
      {k: v["value"] for k, v in top.items()},
      {t: v["totals"][t] for t, v in actual.items()},
      flush=True,
    )
  return reports


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("--expect")
  a = p.parse_args()
  home = a.home.resolve()
  path = home / "blind-policy.json"
  report = policies(home)
  if not a.expect:
    print(sign(path, report))
  else:
    check(a.expect == file_sha(path) and fingerprint(report) == fingerprint(read(path)), "Invalid fixed strategy")
    detail = replay(home, report)
    check(fingerprint(policies(home)) == fingerprint(report), "Policy drift")
    print(sign(home / "blind.json", dict(policy=a.expect, results=detail)))
