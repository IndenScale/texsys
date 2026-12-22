"""Compact regressions for overcapacity, order changes and allocation under a choice of wiring."""

from argparse import ArgumentParser
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import decision_archive as arc  # noqa:E402
from decision_archive import check, encode, loads, pin, sealed  # noqa:E402
from decision_report import STORE, record  # noqa:E402

REPORT = "sha256:77543cce8b40e10b643d15079683739638e732c3ecd4f530cc5bdf06eff3f572"


def extract(root):
  report = loads(sealed(STORE / "results.json", REPORT).decode())["families"]
  examples = {}

  def save(task, label, judgments):
    examples[label] = dict(
      source=task.source,
      task=task.name,
      phase=task.phase,
      form=task.form,
      profile=task.profile,
      ticket=task.ticket,
      reference=task.reference,
      oracle=task.oracle,
      scores={k: {n: v[n] for n in ("choice", "decision", "status", "optimal", "value")} for k, v in judgments.items()},
    )

  for key in report["clearcut"]["tables"]["off_axis"]["keys"]:
    phase, name = key.split("/")
    row = record("clearcut/" + phase + ".json")["tasks"][name]
    task = arc.load_group(root, "clearcut", phase)[0][name]
    save(
      task,
      "placement-" + phase,
      dict(
        oversized=row["choices"]["blind"], axis=row["choices"]["informed"], program=row["traces"]["program"]["final"]
      ),
    )
  joint = arc.load_group(root, "auxiliary", "dev")[0]
  pairs = report["auxiliary"]["equivalence"]["same_feasible_different_order"]
  check(len(pairs) == 1, "Unexpected number of crossing pairs")
  for i, entry in enumerate(pairs[0]["order_difference"]):
    save(joint[entry["task"]], "ranking-" + str(i + 1), dict(zip(("a", "b"), entry["grades"], strict=True)))
  rows = record("auxiliary/dev.json")["tasks"]

  def useful(k):
    r = rows[k]["restrictions"]
    return r["effects"]["pump_pair"] and r["optimal_pump_pairs"] == 3

  k = min((k for k in joint if useful(k)), key=lambda k: (len(encode(joint[k].profile)), k))
  r = rows[k]["restrictions"]
  link = r["effects"]["pump_pair"]
  save(
    joint[k],
    "wiring",
    dict(
      sufficient=link["first"],
      lost=link["second"],
      **{k: v for k, v in r["conditional"].items() if k.startswith("pair")},
    ),
  )
  return dict(source=REPORT, examples=examples)


def verify(payload):
  items = payload["examples"]
  check(
    payload["source"] == REPORT
    and set(items) == {"placement-first", "placement-second", "ranking-1", "ranking-2", "wiring"},
    "Case lost",
  )
  result = {}
  programs = []
  designs = []
  orders = []
  for label, x in sorted(items.items()):
    t = arc.Task(x["phase"], x["task"], x["form"], x["source"], x["profile"], x["ticket"], x["reference"], x["oracle"])
    t.verify()
    actual = {}
    for k, rec in x["scores"].items():
      complete = t.grade(rec["choice"])
      check(
        set(rec) == {"choice", "decision", "status", "optimal", "value"}
        and pin(rec) == pin({c: complete[c] for c in rec}),
        "Changed candidate or outcome",
      )
      actual[k] = complete
    if label.startswith("placement"):
      check(
        set(actual) == {"program", "oversized", "axis"}
        and actual["oversized"]["value"] > actual["axis"]["value"] > t.best,
        "Missing layout gap",
      )
      programs.append((actual["program"]["status"], actual["program"]["optimal"]))
    elif label.startswith("ranking"):
      check(set(actual) == {"a", "b"} and all(z["status"] == "pass" for z in actual.values()), "Lost candidate")
      designs.append([actual[k]["choice"] for k in ("a", "b")])
      orders.append(actual["a"]["value"] - actual["b"]["value"])
    else:
      a, b = actual["sufficient"], actual["lost"]
      check(
        a["status"] == "pass"
        and b["status"] == "fail"
        and [i for i, (u, v) in enumerate(zip(a["choice"]["plan"], b["choice"]["plan"], strict=True)) if u != v] == [1],
        "More than one wiring change",
      )
      check(
        set(actual) == {"sufficient", "lost", "pair1", "pair2", "pair3"}
        and all(
          actual["pair" + str(j)]["optimal"] and actual["pair" + str(j)]["choice"]["plan"][1] == j for j in range(1, 4)
        ),
        "No optimal substitute",
      )
    result[label] = dict(
      best=t.best, observations={k: z["value"] if z["value"] is not None else z["status"] for k, z in actual.items()}
    )
  check(designs[0] == designs[1] and orders[0] * orders[1] < 0, "Not a common reversal")
  check(sorted(programs) == [("fail", 0), ("pass", 1)], "Historical outcomes changed")
  return result


def main():
  p = ArgumentParser(description=__doc__)
  p.add_argument("--packages", type=Path, default=arc.ROOT / "build/engineering")
  p.add_argument("--extract", type=Path)
  p.add_argument("--pin")
  a = p.parse_args()
  if a.extract:
    d = extract(a.packages.resolve())
    verify(d)
    print(arc.emit(a.extract, d))
  else:
    check(a.pin, "An independent receipt is required")
    print(verify(loads(sealed(STORE / "examples.json", a.pin).decode())))


if __name__ == "__main__":
  main()
