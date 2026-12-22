"""Register, replay and issue the joined scope. Inputs are the original signed component inventories."""

from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from time import monotonic
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import historical as history  # noqa:E402
from historical import flow, APP, file_sha, read, check, seal, traced  # noqa:E402
import connected  # noqa:E402
from connected import study  # noqa:E402

BEFORE = "sha256:5dcf7dc0667ce7a445e3fe8e7099caf547da11fb5b317ba67560edf280ee6d59"
ORIGINAL = "sha256:f7690546c22fd89f021e8fea82f1ceb833c0e8f2df18f27533cca0e72e8b5695"


def verified(path, pin):
  check(path.is_file() and not path.is_symlink() and file_sha(path) == pin, "Wrong evidence")
  return read(path)


def method(w):
  before = verified(w / "original.json", BEFORE)
  check(
    before["method"] == ORIGINAL and verified(w / "baseline.json", ORIGINAL) == history.policy(w), "Unregistered parent"
  )
  return dict(
    format="texsys.joint.study/1",
    source=BEFORE,
    model=connected.engine(),
    terms={p.name: file_sha(p) for p in (Path(__file__), APP / "test_coupled.py", HERE / "composition.md")},
  )


def original(w):
  prior = verified(w / "original.json", BEFORE)
  rows = {}
  sources = {}
  for name, phase, pairs in history.files(w):
    d = verified(w / "original" / (name + ".json"), prior["sources"][name])
    check(d["batch"] == name and d["method"] == ORIGINAL and d["phase"] == phase, "Different parent")
    for k, r in d["sources"].items():
      unit = {k: v for k, v in r.items() if k != "keys"}
      if k in sources:
        check(unit == sources[k]["origin"], "Source mismatch")
      else:
        sources[k] = dict(origin=unit, scopes=[])
      sources[k]["scopes"].extend(r["keys"])
    for k, r in d["records"].items():
      check(
        k not in rows
        and k in sources[r["parent"]]["scopes"]
        and r["inputs"]["source"] == sources[r["parent"]]["origin"]["source"],
        "Duplicate or absent attribution",
      )
      rows[k] = dict(**r, batch=name, before=d["review"][k])
  check(Counter(k for s in sources.values() for k in s["scopes"]) == Counter(rows.keys()), "Dropped binding")
  return sources, rows


def reopen(w, version, pin):
  policy = verified(w / "method.json", version)
  check(policy == method(w), "Changed method")
  r = verified(w / "release/dev.json", pin)
  check(r["method"] == version and r["phase"] == "dev", "Unknown batch")
  sources, rows = original(w)
  check(sources == r["sources"], "Changed attribution")
  group = connected.assemble(rows, w / "release/dev", policy["model"])
  group.restored(r["group"])
  return group, r, rows


def review(before, r, f, plan):
  price = r["metrics"]["value"]
  m0, c0 = f["reference"]
  factor = m0 * c0
  x = f["coolers"][plan[0] - 1]
  # Compare all three topologies for the original submitted optimum, including representational ties.
  power, plant = before["witnesses"]["dualfeed"], before["witnesses"]["central"]
  choices = [i for i, row in enumerate(f["coolers"], 1) if [0, 0, row[0], row[1], 2 * row[2]] == plant["plan"]]
  check(len(choices) == 1 and price >= 2 * factor, "Unmatched plant or improving below both lower bounds")
  rule = study.recipe(f)
  links = []
  for a in (1, 2, 3):
    joined = [choices[0], a, *power["plan"]]
    control = study.kernel.assess(rule, joined)[1]
    check(
      study.proof.calculate(rule, dict(plan=joined)) == (control["value"] if control else None),
      "Cut disagreement on previous design",
    )
    if control:
      links.append(a - 1)
  check(links == before["before"]["viable"], "Disagreement with original maximum flow")
  test = flow.inspect(f["stress_w"], rule["study"]["options"], plan[2:], x[3], plan[1] - 1)
  check(test["pass_all"], "No network flow for best witness")
  mass = sum(rule["study"]["options"][a - 1][2] // 1000 * n for a, n in zip(plan[2::2], plan[3::2], strict=True))
  check(mass >= m0 and x[-1] >= c0 and price == mass * c0 + x[-1] * m0, "Inconsistent objective")
  category = "retained" if links else "other_tie" if price == 2 * factor else "extra"
  check(not links or price == 2 * factor, "Missed earlier optimum")
  return dict(
    form=r["form"],
    claim=before["inputs"]["locator"],
    status="pass",
    prior=before["before"]["status"],
    classification=category,
    best=plan,
    baseline=[m0, c0],
    components=[mass, x[-1]],
    difference=price - 2 * factor,
    pump_w=x[3],
    assigned=choices[0],
    old_wiring=links,
    flow=test,
  )


def issue(w, version):
  policy = verified(w / "method.json", version)
  check(policy == method(w), "Registration expired")
  t = monotonic()
  sources, rows = original(w)
  group = connected.assemble(rows, w / "release/dev", policy["model"])
  t1 = monotonic()
  stamp = group.assemble()
  t2 = monotonic()
  log = {}
  for k, r in rows.items():
    if r["blocked"]:
      log[k] = dict(status=r["before"]["status"], reason="incomplete_parent")
      continue
    q = stamp["entries"][k]
    if not q.get("task"):
      log[k] = dict(status=q["admission"], reason=q.get("blocker"))
      continue
    f = traced.loads(group.items[k].decode())["facts"]
    log[k] = review(r, q, f, q["metrics"]["plan"])
  t3 = monotonic()
  classes = Counter(r.get("classification", r["status"]) for r in log.values())
  passed = {k for k, row in log.items() if row["status"] == "pass"}
  selected = [k for k, r in sources.items() if passed.intersection(r["scopes"])]
  summary = dict(
    addresses=len(sources),
    available=sum(bool(r["origin"]["source"]) for r in sources.values()),
    with_claim=sum(bool(r["scopes"]) for r in sources.values()),
    issued=len(selected),
    files=len({sources[k]["origin"]["source"] for k in selected}),
    claims=len(log),
    classes=dict(classes),
    distinct=stamp["summary"]["classes"],
    tasks=len(passed),
    old_failures=sum(r["before"]["status"] == "fail" for r in rows.values()),
  )
  check(method(w) == policy and file_sha(w / "method.json") == version, "Program drift")
  record = dict(
    format="texsys.joint.release/1",
    method=version,
    original=BEFORE,
    phase="dev",
    sources=sources,
    group=stamp,
    checks=log,
    summary=summary,
  )
  pin = seal(w / "release/dev.json", record)
  timing = w / "release/dev-time.json"
  if not timing.exists():
    seal(timing, dict(release=pin, projection=t1 - t, build_replay=t2 - t1, independent=t3 - t2))
  print(pin, summary, flush=True)
  check(not classes["error"], "Unsuccessful issuance")
  return pin


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("--version")
  a = p.parse_args()
  w = a.home.resolve()
  if a.version:
    issue(w, a.version)
  else:
    print(seal(w / "method.json", method(w)))
