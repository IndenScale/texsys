"""Compare the registered rules with independent flow on the complete set of pre-model perturbations."""

from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import joined_issue as source  # noqa:E402
import response_flows as audit  # noqa:E402
from joined_issue import file_sha, check, read, seal  # noqa:E402

METHOD = "sha256:bfc34730764117e7afd1fae4998fb58ef6316e765cd11f86b2e7b0cf43a66963"
ORIGINAL = "sha256:a5afc7f995b380d8b103ee8b09f4312ce3855c23776f97c2d0a9783d623bea72"


def run(w):
  group, rows, _ = source.reopen(w, METHOD, ORIGINAL)
  root = group.restored(rows["group"])
  tasks = read(root / "report.json")["tasks"]
  records = {}
  counts = Counter()
  failures = []
  for key, row in tasks.items():
    if key != row["representative"]:
      continue
    packet = read(root / "parts" / row["source"] / "packet.json")
    check(packet["name"] == key and packet["profile"]["digest"] == row["contract"], "Misbound plant")
    result = audit.replay(packet["profile"], packet["certificate"])
    for x in result["totals"].values():
      counts.update(x)
    if result["disagreements"]:
      failures.append(key)
    records[key] = result
  check(len(records) == rows["group"]["summary"]["classes"], "Incomplete stress coverage")
  group.restored(rows["group"])
  rules = {p.name: file_sha(p) for p in [Path(__file__), Path(audit.__file__), Path(source.flow.__file__)]}
  pin = seal(
    w / "release/perturbations.json",
    dict(
      format="texsys.auxiliary.mutations/1",
      policy=METHOD,
      release=ORIGINAL,
      programs=rules,
      records=records,
      totals=dict(counts),
      disagreements=failures,
    ),
  )
  print(pin, len(records), counts, len(failures))
  check(not failures, "Adjudication differs from independent network optimization")


if __name__ == "__main__":
  a = ArgumentParser(description=__doc__)
  a.add_argument("home", type=Path)
  run(a.parse_args().home.resolve())
