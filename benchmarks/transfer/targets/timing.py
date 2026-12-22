"""Prior cohort, same random additions and revocations, explicit question only."""

from argparse import ArgumentParser
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
from time import monotonic
import traceback

sys.path.insert(0, str(Path(__file__).resolve().parent))
import targets as lab  # noqa:E402
from targets import focus, previous, read, dump, file_sha, check  # noqa:E402
import scale  # noqa:E402


def event(w, stage, records, pair, policy):
  a, b, n = pair
  aims = lab.FRESH["layouts" if records[b]["kind"] == "keyboard" else "auxiliary"]
  base = w.parent / "bundle38"
  with TemporaryDirectory(dir=w) as nested:
    home = Path(nested)
    raw = home / "raw"
    raw.mkdir()
    outcomes = {}

    def add(k):
      shutil.copytree(base / "originals" / records[k]["batch"] / k, raw / k)

    def solve(label, old=None):
      prior = (home / old, outcomes[old]["receipt"]) if old else None
      result = focus.build(raw, home / label, aims, engine=policy["engine"], previous=prior, workers=1)
      current = read(home / label / "run/index.json")
      metrics = read(home / label / "timing.json")
      outcomes[label] = dict(
        **result, read=metrics["read"], tasks=current["tasks"], groups=current["groups"], scoped=current["scoped"]
      )

    add(a)
    previous.verify_raw(raw, {a: records[a]})
    solve("one")
    add(b)
    previous.verify_raw(raw, {k: records[k] for k in (a, b)})
    solve("add", "one")
    solve("cold")
    member = raw / b / n
    check(file_sha(member) == records[b]["files"][n]["sha"], "Incorrect revocation")
    member.write_bytes(b"texsys unreadable field\x00\n")
    try:
      focus.verify(raw, home / "add", outcomes["add"]["receipt"], workers=1)
    except ValueError as exc:
      check("association changed" in str(exc), "Unexpected invalidation rejection")
    else:
      raise AssertionError("Accepted superseded source")
    solve("change", "add")
    solve("fresh")
    state = outcomes
    same = state["add"]["content"] == state["cold"]["content"]
    revoked = (
      state["change"]["content"] == state["fresh"]["content"] and state["change"]["content"] != state["add"]["content"]
    )
    no_error = not any(v["summary"]["errors"] for v in state.values())
    return dict(
      status="ok" if same and revoked and no_error else "different",
      equality=same,
      withdrawal=revoked,
      no_error=no_error,
      stage=stage,
      aims=aims,
      inputs=list(pair),
      substitute=file_sha(member),
      results=outcomes,
    )


def run(w, phase, pin, permission):
  policy = previous.pinned(w / "method.json", pin)
  check(lab.method(w) == policy, "Method changed")
  base = w.parent / "bundle38"
  if phase != "dev":
    gate = previous.pinned(base / "run" / (phase + ".json"), permission)
    check(gate["phase"] == phase and gate["method"] == lab.TERMS and gate["complete"], "Not released")
  rows, _ = previous.cohort(base, phase)
  results = {}
  start = monotonic()
  for k, pair in scale.pairs(rows, phase):
    if not k.endswith("-0"):
      continue
    try:
      obj = event(w, phase, rows, pair, policy)
    except Exception as err:
      log = w / ("cost-" + k + ".error")
      with log.open("x") as f:
        f.write(traceback.format_exc())
      obj = dict(inputs=list(pair), status="error", error=type(err).__name__, trace=file_sha(log))
    path = w / "cost" / phase / (k + ".json")
    results[k] = dump(path, obj)
    print(k, obj["status"], round(monotonic() - start, 5), flush=True)
  check(lab.method(w) == policy, "Method drift")
  return dump(
    w / "cost" / (phase + ".json"),
    dict(stage=phase, source=permission, method=pin, measurements=results, seconds=round(monotonic() - start, 6)),
  )


if __name__ == "__main__":
  a = ArgumentParser(description=__doc__)
  a.add_argument("home", type=Path)
  a.add_argument("phase", choices=previous.STAGES)
  a.add_argument("--method", required=True)
  a.add_argument("--input")
  args = a.parse_args()
  print(run(args.home.resolve(), args.phase, args.method, args.input))
