"""Extract or replay the first fully reproducible clash between independent facility choices in a new edition."""

from __future__ import annotations
from argparse import ArgumentParser
from pathlib import Path
import sys
import json
from time import monotonic

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(HERE.parent / "counterexamples"))
import rebuild  # noqa:E402
import replay as pair  # noqa:E402
from replay import pin, check, qualified  # noqa:E402
import coupled_limit as judge  # noqa:E402
from transfer_flow import inspect  # noqa:E402

SECOND = "sha256:40257038db66028073d3d53302c6046fc8676c0d751e4e709fa68a2b8d8a3a6f"


def locate(root, phase, receipt):
  base = "42/" + phase
  edition = rebuild.evidence(base, receipt)
  bundle = rebuild.evidence("42/collection/" + phase + "/edition", edition["edition"])
  findings = rebuild.evidence(base + "-duties", edition["duties"])

  def table(name):
    return rebuild.evidence("42/collection/" + phase + "/" + name + "/record", bundle["scopes"][name])

  main, dc, ch = (table(k) for k in ("joint", "dualfeed", "central"))
  tag = "v42-joint-library-" + phase
  deck = rebuild.evidence("42/bundles/" + phase + "/bundle-" + tag, edition["scopes"]["joint"]["archive"])
  b = rebuild.Bundle(root, "texsys-harbor-" + tag + ".tar.gz", deck["data"])
  qa = b.get("primary/qa")["results"]
  for k, r in sorted(findings["claims"].items()):
    u = r["original"]
    v = r["combined"]
    if u["status"] != "fail" or v.get("classification") != "extra" or u["normal"] != [0, 1, 2]:
      continue
    t = main["stamp"]["entries"][k]
    if t["task"] not in qa:
      continue
    check(
      dc["sources"][k] == ch["sources"][k] == main["sources"][k] and t["form"] == v["form"] and not u["viable"],
      "Contradictory clash",
    )
    ref = qa[t["task"]]
    check(ref["contract"] == t["contract"], "Wrong target")
    p = dc["stamp"]["entries"][k]
    h = ch["stamp"]["entries"][k]
    trace = dict(
      label="ignore_auxiliary",
      origin="separate_optima",
      edition=receipt,
      duties=edition["duties"],
      trace=r["evidence"],
      source=r["source"],
      power=p["contract"],
      plant=h["contract"],
      cold=h["metrics"]["plan"],
      pump_w=u["pump_w"],
      separate=pin(u["connections"]),
      joint=pin(v["flow"]),
    )
    action = dict(plan=[v["assigned"], 1, *p["metrics"]["plan"]])
    obj = rebuild.clipped(b, t["task"], ref["controls"]["reference"]["digest"], action, None, trace, folder="")
    check(obj["positive"]["design"] == dict(plan=v["best"]), "Different positive witness")
    decision = qualified.judge(obj["profile"], judge, json.dumps(action).encode())
    obj["negative"]["decision"] = decision["digest"]
    return obj
  return None


def extract(root):
  prev = rebuild.evidence("42/second", SECOND)["previous"]
  for name, key in (("first", prev), ("second", SECOND)):
    item = locate(root, name, key)
    if item is not None:
      return item
  raise ValueError("No matching representative")


def inspect_pair(item):
  check(item["trace"]["origin"] == "separate_optima", "Not a compositional fault")
  review = pair.review(item)
  old = item["negative"]["design"]["plan"]
  fresh = item["positive"]["design"]["plan"]
  rule = item["profile"]["recipe"]
  trace = item["trace"]
  point = rule["observed"]
  row = point["coolers"][old[0] - 1]
  check([0, 0, row[0], row[1], 2 * row[2]] == trace["cold"] and row[3] == trace["pump_w"], "Wrong cold plant")

  def flow(plan, link):
    return inspect(point["stress_w"], rule["study"]["options"], plan[2:], point["coolers"][plan[0] - 1][3], link)

  earlier = [flow(old, i) for i in range(3)]
  after = flow(fresh, fresh[1] - 1)
  check(
    pin(earlier) == trace["separate"] and pin(after) == trace["joint"] and after["pass_all"],
    "Flow or chosen topology changed",
  )
  losses = []
  for link, study in enumerate(earlier, 1):
    cases = study["deficits_w30"]
    check(not study["pass_all"] and min(cases["normal"].values()) == 0, "Unexpected nominal failure or viable wiring")
    plan = [old[0], link, *old[2:]]
    check(judge.assess(rule, plan)[1] is None, "Disagreement with designated evaluator")
    losses.append({k: min(v.values()) for k, v in cases.items()})
  return dict(
    task=review["task"],
    source=trace["source"],
    before=old,
    after=fresh,
    pump_w=row[3],
    deficits_w30=losses,
    restored=after["pass_all"],
    contract=review["contract"],
    product_release=False,
  )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("--artifacts", type=Path, default=ROOT / "build/engineering")
  p.add_argument("--out", type=Path)
  p.add_argument("--pair", type=Path)
  p.add_argument("--pin")
  a = p.parse_args()
  check(bool(a.pin) == bool(a.pair) and not (a.pair and a.out), "Use both --pair and --pin or rebuild")
  start = monotonic()
  obj = pair.trusted(a.pair, a.pin) if a.pair else extract(a.artifacts)
  answer = inspect_pair(obj)
  if a.out:
    with a.out.open("x", encoding="utf-8") as f:
      f.write(json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False) + "\n")
  print(json.dumps(dict(**answer, seconds=round(monotonic() - start, 6)), sort_keys=True))
