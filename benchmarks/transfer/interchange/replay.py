"""Log-only adapter for interchange checks. No changes to task, feedback, scorer or sampler."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import experiment as x  # noqa:E402

POLICY = "sha256:f3805163bdb751cf1e6185df90731c4a727553fc854f88a0dcb9640086571042"
TRIALS = {
  "dev/directbanks": [
    "sha256:2834cc589dbf48fd73c685c08b41da1fad4564ef78adf885f3158d58a0d1a2fa",
    "sha256:baa9d0dbcc1307d490e498fd712cc0ab4c81a95929bf85d8a245ff4edb9e42ea",
  ],
  "dev/racksteps": [
    "sha256:2834cc589dbf48fd73c685c08b41da1fad4564ef78adf885f3158d58a0d1a2fa",
    "sha256:10ad2754f05b2182b1c76b8cfd718303021650ce8474bd661dbe3b35ee9ba42d",
  ],
  "first/directbanks": [
    "sha256:a9ed304989bb62ab14c751e064a8dceff5d9cf4485f5036239910d4d4d84ad7f",
    "sha256:92f054a032a382eb30bdfca5aee6409ffca8a06e629ecfb1b3b2b8935c3ef9f9",
  ],
  "first/racksteps": [
    "sha256:a9ed304989bb62ab14c751e064a8dceff5d9cf4485f5036239910d4d4d84ad7f",
    "sha256:0ab41f676db33ebe5a4399320c07c08826ada0e8a48fe73819d0695dec6eb80a",
  ],
  "second/directbanks": [
    "sha256:e9c20a964baf6593e7d995b4b11f01d64e6a0fe9f2ab9e9ebf31624349620f69",
    "sha256:9a7a56c6b08918813dd1c185cfdde97d6d9544f2ce0421f755805ca2016a9b91",
  ],
  "second/racksteps": [
    "sha256:e9c20a964baf6593e7d995b4b11f01d64e6a0fe9f2ab9e9ebf31624349620f69",
    "sha256:326620fd6fbc7c932d86d7051e28d512b1d13071e3da5490b2f874c9cc1397e6",
  ],
}
q = x.paired.paired
core = q.runner.base
original = core.verify
log = q.ledgers
tag = log.tagged
check = x.check
read = x.read


def names(items):
  result = []
  for row in items:
    name = row.get("rule", row.get("id"))
    check(type(name) is str and name and row.get("id", name) == name, "Missing or conflicting identifier")
    result.append(dict(row, rule=name))
  return result


def verify(public, path):
  feedback, outcome = original(public, path)
  return feedback, dict(outcome, issues=names(outcome["issues"]))


def tagged(hard, merit):
  return tag(dict(hard, checks=names(hard["checks"])), merit)


@contextmanager
def recording():
  with patch.object(core, "verify", verify), patch.object(log, "tagged", tagged):
    yield


def batch(home, key):
  phase, kind = key.split("/")
  group, receipt = TRIALS[key]
  path = home / ("group-" + phase + ".json")
  policy = x.confirmed(home, POLICY)
  check(x.file_sha(path) == group, "Changed cohort")
  result = read(path)
  check(result["policy"] == POLICY and result["phase"] == phase, "Wrong source")
  stamp = result["replays"]["run-" + phase]["pin"]
  return x.trial(home, phase, kind, policy, stamp), receipt


def challenge(session, packet, choice, public):
  candidate = packet["choices"][choice]
  hard, merit = session.evaluator.judge(packet["profile"], packet["certificate"], candidate)
  with TemporaryDirectory() as tmp:
    path = Path(tmp)
    core.write(path / "design.json", candidate)
    before, outcome = original(public, path)
    saved = x.file_sha(path / "checks.json")
    after, logged = verify(public, path)
    check(saved == x.file_sha(path / "checks.json") and before == after, "Changed feedback or authoritative bytes")
    issues = [c for c in hard["checks"] if c["status"] != "pass"]
    check(dict(hard, issues=issues) == outcome == read(path / "checks.json"), "Public scorer disagrees")
    check(logged == dict(outcome, issues=names(issues)), "Changed score")
    return dict(
      case=choice,
      decision=hard["digest"],
      quality=merit["digest"],
      raw=saved,
      feedback=x.fingerprint(after),
      failed=sorted({item["rule"] for item in logged["issues"]}),
    )


def exercise(session, pin):
  links, subset = session.inputs(pin)
  check(not (session.path / "model").exists(), "Run preflight before sampling")
  comparisons = []
  counts = Counter()
  for key, packet in sorted(subset.items()):
    for label, candidate in packet["choices"].items():
      hard, merit = session.evaluator.judge(packet["profile"], packet["certificate"], candidate)
      initial = x.fingerprint([hard, merit])
      try:
        expected = tag(hard, merit)
      except KeyError as e:
        if e.args != ("rule",):
          raise
        expected = None
        counts["legacy_log_error"] += 1
      item = tagged(hard, merit)
      check(initial == x.fingerprint([hard, merit]) and (expected is None or item == expected), "Mutated decision")
      check(
        item["decision"] == hard["digest"]
        and item["merit"] == merit["digest"]
        and item["failed"] == sorted({r["id"] for r in hard["checks"] if r["status"] != "pass"}),
        "Lost rule",
      )
      comparisons.append([key, label, initial, item])
      counts[hard["status"]] += 1
  first = min(subset)
  public = session.tier / "tasks" / first / "environment/public"
  checks = [challenge(session, subset[first], role, public) for role in ["initial", "reference", "boolean"]]
  check(checks[0]["failed"] and not checks[1]["failed"] and counts["legacy_log_error"], "No negative regression")
  return dict(
    representatives=len(subset),
    choices=len(comparisons),
    statuses=dict(counts),
    digest=x.fingerprint(comparisons),
    observation=x.fingerprint(links),
    cli=checks,
  )


def source():
  return dict(
    format="texsys.interchange.logging/1",
    protocol=POLICY,
    trials=TRIALS,
    adapter=x.file_sha(Path(__file__)),
    notes=x.file_sha(HERE / "logging.md"),
  )


def run(home, action, key=None, pin=None):
  path = home / "logging.json"
  meta = source()
  if action == "freeze":
    tests = {}
    for k in TRIALS:
      tests[k] = exercise(*batch(home, k))
      print(k, tests[k]["statuses"], flush=True)
    print(x.paired.sign(path, dict(**meta, preflight=tests)))
    return
  check(pin and x.file_sha(path) == pin, "Unsigned adapter")
  data = read(path)
  cases = data.pop("preflight")
  check(data == meta and cases.keys() == TRIALS.keys() and key in TRIALS, "Changed logging method")
  session, receipt = batch(home, key)
  check(cases[key]["observation"] == x.fingerprint(session.inputs(receipt)[0]), "Observation mismatch")
  with recording():
    if action == "execute":
      session.execute(receipt)
    elif action == "audit":
      session.audit(receipt)
    else:
      raise ValueError(action)
  x.checked(home, session.phase, session.study)
  check(source() == meta and x.file_sha(path) == pin, "Changed while sampling")


if __name__ == "__main__":
  a = ArgumentParser(description=__doc__)
  a.add_argument("home", type=Path)
  a.add_argument("action", choices=("freeze", "execute", "audit"))
  a.add_argument("--key", choices=TRIALS)
  a.add_argument("--logging")
  args = a.parse_args()
  run(args.home.resolve(), args.action, args.key, args.logging)
