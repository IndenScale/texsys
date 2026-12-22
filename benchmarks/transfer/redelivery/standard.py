"""Cold rebuild and standard source reintroduction preceding the selective delivery test."""

from argparse import ArgumentParser
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import register as roster  # noqa:E402
from register import seal, read, check, file_sha, traced  # noqa:E402
import reintroduction as replay  # noqa:E402


def prior(g, event, root):
  remove = set(event["removed"])
  check(remove and remove < g.items.keys(), "Not a proper source insertion")
  smaller = {k: v for k, v in g.items.items() if k not in remove}
  traced.stage(smaller, root / "smaller")
  before = g.driver.build(root / "smaller", root / "prior", g.engine)
  check(not before["admission"].get("error"), "Prior errors")
  return root / "prior", before["content"]


def check_run(g, stamp, row, reuse):
  check(
    row["content"] == stamp["release"] and row["reuse"] == reuse and row["seconds"] >= 0 and row["core_ms"] >= 0,
    "Build or reuse changed",
  )


def run(w, prefix, pin, name):
  g, stamp, d = roster.admitted(w, (w / (prefix + ".json"), pin), name)
  source = file_sha(Path(__file__))
  active = {}
  cold = None
  start = monotonic()
  with TemporaryDirectory(dir=w) as temp:
    if g.items:
      cold = replay.build(g, Path(temp) / "cold")
      check_run(g, stamp, cold, 0)
  for key, event in d["events"].items():
    with TemporaryDirectory(dir=w) as temp:
      root = Path(temp)
      pre = prior(g, event, root)
      result = replay.build(g, root / "full", pre)
      check_run(g, stamp, result, len(g.items) - len(event["removed"]))
      check(pre[1] != result["content"], "New input has no effect")
      active[key] = dict(before=pre[1], **result)
      print(name, len(active), len(d["events"]), round(monotonic() - start, 3), flush=True)
  check(source == file_sha(Path(__file__)) and file_sha(w / (prefix + ".json")) == pin, "Changed input")
  return dict(
    format="texsys.scoped.standard/1",
    source=source,
    adapter=file_sha(Path(replay.__file__)),
    roster=pin,
    method=g.engine,
    name=name,
    cold=cold,
    applied=active,
  )


def measure(w, prefix, pin, names):
  check(file_sha(w / (prefix + ".json")) == pin, "Wrong roster")
  totals = read(w / (prefix + ".json"))["groups"]
  for name in names or totals:
    check(name in totals, "Unknown batch")
    path = w / "old" / (name + ".json")
    report = run(w, prefix, pin, name)
    print(name, seal(path, report), flush=True)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("manifest", choices=["groups", "unseen"])
  p.add_argument("pin")
  p.add_argument("batches", nargs="*")
  a = p.parse_args()
  measure(a.home.resolve(), a.manifest, a.pin, a.batches)
