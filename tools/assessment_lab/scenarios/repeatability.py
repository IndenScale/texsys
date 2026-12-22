"""Compare the output of independent interpreters, including the exact allocation, not only its value."""

from argparse import ArgumentParser
from pathlib import Path
from collections import Counter
import os
import sys
import subprocess

sys.path.insert(0, str(Path(__file__).resolve().parent))
import instruments as tool  # noqa:E402
from instruments import read, check, file_sha, fingerprint, dump, EVIDENCE  # noqa:E402

ORIGINAL = "sha256:b40ab3c09e297b5a076011c5b2cf6d8a87646f0b38d75708c825930d256d0ce6"


def compare(old, new):
  first = read(old)
  revised = read(new)
  check(first["scenarios"].keys() == revised["scenarios"].keys(), "Population drift")
  stats = Counter()
  different = []
  for key, left in first["scenarios"].items():
    right = revised["scenarios"][key]
    check(
      left["item"] == right["item"] and left["options"].keys() == right["options"].keys(),
      "Inputs or design roles changed",
    )
    for role, d in left["options"].items():
      r = right["options"][role]
      stats["checked"] += 1
      check(all(r[k] == d[k] for k in ("decision", "merit", "design")), "A decision changed")
      if left["item"]["scope"] == "joint":
        stats["energy"] += 1
        for i, (a, b) in enumerate(zip(d["view"]["states"], r["view"]["states"], strict=True)):
          check(a["deficit"] == b["deficit"], "Outage result changed")
          if a != b:
            different.append([key, role, i])
      else:
        check(r == d, "Unrelated projection changed")
  stats["allocation_changes"] = len(different)
  return dict(stats=dict(stats), difference=different)


def layer(path, ref):
  doc = read(path)
  check(file_sha(path) == ref, "Book changed")
  changes = []
  outputs = []
  for k, r in doc["scenarios"].items():
    item = r["item"]
    if item["scope"] != "joint":
      continue
    for role, original in r["options"].items():
      observed = tool.electric(item["profile"]["recipe"], original["design"])
      check(
        observed["admitted"] == original["view"]["admitted"]
        and [x["deficit"] for x in observed["states"]] == [x["deficit"] for x in original["view"]["states"]],
        "Adjudication changed",
      )
      if observed != original["view"]:
        changes.append([k, role])
      outputs.append([k, role, fingerprint(observed)])
  return dict(checked=len(outputs), changed=changes, digest=fingerprint(outputs))


def verify(home, old, new):
  # Scripts are executed by uv run with the same locked interpreter. -P and -s permit a controlled hash seed.
  stamp = EVIDENCE / "delivery/scenarios"
  check(file_sha(stamp / "history/approval.json") == ORIGINAL, "Unknown earlier contents")
  a = read(stamp / "history/approval.json")
  b = read(stamp / "approval.json")
  check(file_sha(old) == a["content"] and file_sha(new) == b["content"] and a["inputs"] == b["inputs"], "Source drift")
  summary = compare(old, new)
  hashes = {}
  for seed in range(1, 6):
    target = home / ("seed-" + str(seed) + ".json")
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
    env.update(PYTHONHASHSEED=str(seed), PYTHONDONTWRITEBYTECODE="1")
    subprocess.run(
      [
        "uv",
        "run",
        "--locked",
        "--project",
        str(tool.ROOT / "tools/environment_factory/collection"),
        "python",
        "-s",
        "-P",
        "-B",
        str(Path(__file__).resolve()),
        str(home),
        "--worker",
        str(seed),
        "--input",
        str(new),
        "--seal",
        b["content"],
      ],
      check=True,
      env=env,
      cwd=tool.ROOT,
    )
    q = read(target)
    check(
      q["seed"] == seed and q["checked"] == summary["stats"]["energy"] and not q["changed"], "Changed flow allocation"
    )
    hashes[str(seed)] = q
    print(seed, q["checked"], flush=True)
  check(len({r["digest"] for r in hashes.values()}) == 1, "Different independent branches")
  data = dict(
    format="texsys.action.branch-replay/1",
    before=ORIGINAL,
    after=file_sha(stamp / "approval.json"),
    seeds=hashes,
    method=file_sha(Path(__file__)),
    **summary,
  )
  print(dump(home / "repeatability.json", data), summary["stats"])


if __name__ == "__main__":
  a = ArgumentParser(description=__doc__)
  a.add_argument("home", type=Path)
  a.add_argument("--worker", type=int)
  a.add_argument("--input", type=Path)
  a.add_argument("--seal")
  args = a.parse_args()
  root = args.home.resolve()
  if args.worker is not None:
    check(str(args.worker) == os.environ.get("PYTHONHASHSEED"), "Unexpected seed")
    dump(root / ("seed-" + str(args.worker) + ".json"), dict(seed=args.worker, **layer(args.input, args.seal)))
  else:
    verify(root, root / "first/scenarios.json", root / "fixed/scenarios.json")
