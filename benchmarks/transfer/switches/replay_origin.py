"""Re-evaluate the first zero-origin assumption on all development measurements using the final parsers."""

from argparse import ArgumentParser
from pathlib import Path
import sys
from collections import Counter

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[2] / "tools/environment_factory/travel")]
import rig  # noqa: E402
import joint  # noqa: E402
import origin_trial  # noqa: E402
from travel_paths import check, Outside, source_batch  # noqa: E402
from accumulate import ONE  # noqa: E402
from grouping import group  # noqa: E402
from registry import load, write, seal  # noqa: E402


def original(folder):
  files = folder / "originals/dev"
  prior = folder / "origin-trial.json"
  check(
    seal(prior) == "sha256:cb364d56777c53d5f7586b31c2629f8f8f5f3b4279be49e0a693c82474042ec6", "Original trial drift"
  )
  records = load(prior)
  check(seal(Path(origin_trial.__file__)) == records["program"], "Earlier zero rule changed")
  _, scope = group(folder, "dev")
  projection = source_batch.trusted(rig, folder / "dev-a", ONE, files)
  new = load(projection / "report.json")["sources"]
  check(records["data"].keys() == new.keys(), "Scope mismatch")
  details = {}
  matches = 0
  for item, series in sorted(records["data"].items()):
    source = files / item
    check(series["raw"] == new[item]["raw"] == seal(source), "Untracked original")
    test = dict(raw=seal(source))
    try:
      measurement = rig.reader.read(source.read_bytes())
      test["trace"] = measurement.trace
      curve = origin_trial.convert(measurement)
      test.update(meta=curve.meta, facts=origin_trial.supports(curve))
    except Outside as exc:
      test.update(blocker=str(exc))
    if test != series:
      check(
        test.get("blocker") and series.get("blocker") and "trace" not in series and "trace" not in test,
        "Old acceptance drift",
      )
    details[item] = dict(
      former=series.get("blocker", "read"),
      repeated=test.get("blocker", "read"),
      present=new[item]["status"],
      current_blocker=new[item]["blocker"],
    )
  for key in {k.split("/")[0] for k in scope}:
    members = [v.split("/")[1] for v in scope if v.startswith(key + "/")]
    known = {records["data"][n]["trace"]["raw_pairs"] for n in members if "trace" in records["data"][n]}
    for f in members:
      if details[f]["repeated"] != "derived_workbook_out_of_scope":
        continue
      value = joint.companion((files / f).read_bytes())
      details[f]["raw_match"] = value in known
      matches += value in known
  summary = dict(
    former=dict(Counter(v["former"] for v in details.values())),
    current=dict(Counter(v["present"] for v in details.values())),
    matched_raw=matches,
  )
  return dict(
    format="texsys.origin.replay/1",
    prior=seal(prior),
    current=ONE,
    program=seal(Path(__file__)),
    reader=seal(Path(rig.reader.__file__)),
    summary=summary,
    records=details,
  )


if __name__ == "__main__":
  parser = ArgumentParser(description=__doc__)
  parser.add_argument("work", type=Path)
  work = parser.parse_args().work.resolve()
  target = work / "repeat-origin.json"
  check(not target.exists(), "Keep the original trial")
  result = original(work)
  write(target, result)
  print(result["summary"], seal(target))
