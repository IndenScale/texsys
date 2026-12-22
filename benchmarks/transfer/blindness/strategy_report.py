"""Weight by decision, isolate historical interface failures and prove the size of complete answer portfolios."""

from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import strategy_run as workflow  # noqa:E402
import decision_scores as scores  # noqa:E402
import strategy_bound as independent  # noqa:E402
import strategy_freedom as freedom  # noqa:E402
from strategy_replay import actions, arc, check, cyclic, lever, space  # noqa:E402

STORE = arc.EVIDENCE / "transfer-50"
PINS = {
  "raw/12.json": "sha256:f5ccf4eda675724de70f6f933fbec15038ada3b6de21ea1ff555de893b9ef69b",
  "raw/13.json": "sha256:fe0174b4779bfe6f4af556cc1b40dd00b688156af7cd8564bba91e051f75e8a9",
  "raw/14.json": "sha256:26680155d82d7f787410f0f76dd076090e3e01bb08d0a8152db924155e25299d",
  "raw/20-dev.json": "sha256:b34a4a45d6b23ced7d7668847cebc3c19725a95bb411cba6017be9cb3bf04cac",
  "raw/20-first.json": "sha256:8d6c81f929f10bf0a907bcefe7903dbd6cacbbdbcb8f9cc72e63deb37134b73e",
  "raw/20-second.json": "sha256:a92a0549f0d6800bf1c4af58e05df62a6a751f028a1ffc014d34dc125afc051b",
  "raw/22.json": "sha256:b211de46e969e43dfcd19c116924558d9bfd1264a494e4b850facc7c0b466df5",
  "timing/12.json": "sha256:9279fb06a3d1ad1ddb345df3b37faf9826fdbe4b535a06d2a44f9de62e136688",
  "timing/13.json": "sha256:9aff04777df1b18d6cac2d381f9aec88e73b8ce274ebb1e6211f03206f55855a",
  "timing/14.json": "sha256:76c039d630c6b0a24290f53371d5970860705c5a0964bc5fbf9d3ab30534d067",
  "timing/20-dev.json": "sha256:eba2d5628d76d07bc149159b20e6b12270d901b116de2e62a4b392a372074394",
  "timing/20-first.json": "sha256:6a953098b50142a6a84df719e47733c06de038c63b19900f33eef62fcb3cde0e",
  "timing/20-second.json": "sha256:0687ddadccc735024b5f18d5910c2a5fbedee0f2147c2ce6ac15c375bc090d97",
  "timing/22.json": "sha256:75ac24984fd0fbbdc46e54bca3bcc7643760a0df08a50e99da7250fc1e8e8c1b",
}
CADENCE = {"rig": (("dev",), ("hold",)), "supply": (("prior", "dev"), ("first", "second", "additional", "external"))}
CATALOGUES = {"rig": actions.fixture_space(lever.STUDY), "supply": actions.supply_space(cyclic.STUDY)}


def cohort():
  data = []
  times = {}
  for tag in workflow.r.GROUPS:
    file = "raw/" + tag + ".json"
    clock = "timing/" + tag + ".json"
    review = arc.loads(arc.sealed(STORE / file, PINS[file]).decode())
    elapsed = arc.loads(arc.sealed(STORE / clock, PINS[clock]).decode())
    check(review["registration"] == workflow.inputs(tag) and elapsed["report"] == PINS[file], "Study no longer frozen")
    check({k["key"] for k in review["rows"]} == set(elapsed["cpu_ns"]), "Incomplete timing")
    times[tag] = dict(
      replay_s=elapsed["elapsed_s"],
      max_cpu_ns=max([z for row in elapsed["cpu_ns"].values() for z in row.values()], default=None),
    )
    data.extend(review["rows"])
  check(len(data) == len({t["key"] for t in data}), "Duplicate original")
  return data, times


def reconstruct(row):
  cat = CATALOGUES[row["domain"]]
  p = space.Problem.create(row["key"], row["domain"], cat, space.mask_from_hex(row["masks"], len(cat)))
  check(row["class_id"] == p.identity and p.best == row["best"], "Invalid reconstructed decision")
  return p


def prepare(row, problem):
  rig = row["domain"] == "rig"
  short = actions.shortest(lever.STUDY, row["swing"]) if rig else None
  r = freedom.explain(problem, row["domain"], short)
  row["restrictions"] = r
  if row["phase"] != "prior":
    informed = row["choices"]["informed"]
    check(not any(k.get("timeout") for k in row["choices"].values()), "Policy exceeded predeclared budget")
    check(
      informed["value"] == r["limits"]["short" if rig else "continuous"],
      "Strategy missed its stated restricted minimum",
    )
    if not rig:
      check(row["choices"]["simple"] == row["choices"]["original_nameplate"], "Different nameplate policy")
  return row


def distinct(examples, seen):
  group, overlap = scores.unique(examples)
  novel = [x for x in group if x["class_id"] not in seen]
  return group, overlap, novel


def analyze(records, problems, *, certificate=False):
  report = scores.scoreboard(records)
  report["freedom"] = freedom.aggregate(records, problems)
  levels = [0, 90, 95, 98, 100]
  report["targets"] = levels
  for method, table in report["outcomes"].items():
    table["hits"] = [
      sum(
        k is not None and k["status"] == "pass" and 100 * z["best"] >= t * k["value"]
        for z in records
        for k in [scores.observations(z).get(method)]
      )
      for t in levels
    ]
    check(table["hits"][0] == table["passed"] and table["hits"][-1] == table["optimal"], "Target consistency")
  if certificate:
    items = [problems[t["key"]] for t in records]
    curve = space.curve(items)
    for point in curve:
      point["check"] = independent.certified(items, point["threshold"], point["plans"])
    report["portfolio"] = curve
  return report


def summary(rows, problems, domain):
  known, splits = CADENCE[domain]
  groups = {phase: [x for x in rows if x["domain"] == domain and x["phase"] == phase] for phase in (*known, *splits)}
  check(all(groups.values()), "Empty partition")
  known_raw = [t for k in known for t in groups[k]]
  held_raw = [t for k in splits for t in groups[k]]
  prior, known_overlap, _ = distinct(known_raw, set())
  ids = {t["class_id"] for t in prior}
  held, repeated, unseen = distinct(held_raw, ids)
  original = {tuple(z["restrictions"]["order"]) for z in prior}
  orders = {tuple(z["restrictions"]["order"]) for z in held}
  check(all(t["class_id"] not in ids for t in unseen), "Repeated class in unseen split")
  by_phase = {}
  previous = set()
  for phase, lines in groups.items():
    panel, _, new = distinct(lines, previous)
    by_phase[phase] = dict(raw=len(lines), classes=len(panel), additional=len(new), sample=[z["key"] for z in new])
    if phase in splits:
      by_phase[phase]["performance"] = analyze(panel, problems)
      by_phase[phase]["additional_performance"] = analyze(new, problems)
    previous.update(r["class_id"] for r in panel)
  check(len(previous) == len(prior) + len(unseen), "Novelty drift")
  report = dict(
    known_reviewed=len(known_raw),
    held_reviewed=len(held_raw),
    known_repetitions=known_overlap,
    held_repetitions=repeated,
    known_classes=len(prior),
    held_classes=len(held),
    novel=len(unseen),
    new_orders=[list(x) for x in sorted(orders - original, key=str)],
    known_orders=len(original),
    held_orders=len(orders),
    per_phase=by_phase,
    development_diagnostics=freedom.aggregate(prior, problems),
    held=analyze(held, problems, certificate=True),
    unseen=analyze(unseen, problems, certificate=True),
    selection={
      name: [k["key"] for k in cohort] for name, cohort in (("known", prior), ("held", held), ("unseen", unseen))
    },
  )
  # Recovered systems came from previously opened sources. Measure sensitivity to dropping them entirely.
  if "additional" in groups:
    _, _, restricted = distinct([k for k in held_raw if k["phase"] != "additional"], ids)
    report["without_recovered"] = analyze(restricted, problems, certificate=True)
  return report


def full():
  rows, times = cohort()
  problems = {x["key"]: reconstruct(x) for x in rows}
  for item in rows:
    prepare(item, problems[item["key"]])
  summaries = {d: summary(rows, problems, d) for d in CADENCE}
  index = {
    k["key"]: dict(
      class_id=k["class_id"], best=k["best"], limits=k["restrictions"]["limits"], one=k["restrictions"]["one"]
    )
    for k in rows
  }
  files = [Path(__file__), Path(independent.__file__), Path(freedom.__file__), Path(scores.__file__)]
  return dict(
    format="texsys.transfer.policy-score/1",
    inputs=PINS,
    implementation={str(k.relative_to(arc.ROOT)): arc.digest(k.read_bytes()) for k in files},
    reviewed_representatives=len(rows),
    turns=Counter(t["status"] for x in rows for h in x["traces"].values() for t in h["history"]),
    timing=times,
    subjects=summaries,
    evidence=index,
  )


def publish(path=None, expect=None):
  result = full()
  digest = arc.digest(arc.encode(result))
  check(not expect or expect == digest, "Reconstructed report differs")
  if path:
    arc.emit(path, result)
  print(digest, result["turns"])
  for label, g in result["subjects"].items():
    print(
      label,
      g["known_classes"],
      g["held_classes"],
      g["novel"],
      len(g["new_orders"]),
      [z["check"]["minimum"] for z in g["unseen"]["portfolio"]],
    )


if __name__ == "__main__":
  cli = ArgumentParser(description=__doc__)
  cli.add_argument("--out", type=Path)
  cli.add_argument("--expect")
  args = cli.parse_args()
  publish(args.out, args.expect)
