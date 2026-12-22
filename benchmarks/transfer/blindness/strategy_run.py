"""Run only the designated original evaluators. Store CPU measurements separately from deterministic evidence."""

from argparse import ArgumentParser
from pathlib import Path
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import strategy_replay as r  # noqa:E402

PROTOCOL = "sha256:4b01a84d26c9b97047fe1e3fc605233313b17ca30073dcbf5f7ab10a104ee5fc"
SCREEN = "sha256:8f5d75b4b973e10592d43bf3d543ca53547b756ead7d1b3abcffe8d7cd21bb18"
arc = r.arc


def inputs(tag):
  arc.sealed(HERE / "protocol.md", PROTOCOL)
  arc.sealed(arc.EVIDENCE / "transfer-50/identity.json", SCREEN)
  scripts = [Path(m.__file__) for m in (r, r.actions, r.space, arc, r.qualified)] + [Path(__file__)]
  return dict(
    protocol=PROTOCOL,
    screen=SCREEN,
    tag=tag,
    inputs=r.releases(tag)[0],
    code={str(p.relative_to(arc.ROOT)): arc.digest(p.read_bytes()) for p in scripts},
  )


def replay(root, tag):
  env = inputs(tag)
  rows = []
  delays = {}
  for task, model in r.study(root, tag):
    problem, row, times = task.play(model)
    row.update(masks=task.ticket["proof"]["masks"], swing=task.rule["observed"].get("travel_um"))
    rows.append(row)
    delays[task.key] = times
  arc.check(inputs(tag) == env, "Inputs changed")
  return dict(format="texsys.transfer.policy-review/1", registration=env, rows=rows), delays


def process(root, out, tags, timing):
  for tag in tags:
    start = time.perf_counter()
    results, times = replay(root, tag)
    digest = arc.emit(out / (tag + ".json"), results)
    elapsed = round(time.perf_counter() - start, 6)
    if timing:
      arc.emit(timing / (tag + ".json"), dict(report=digest, elapsed_s=elapsed, cpu_ns=times))
    print(tag, len(results["rows"]), digest, elapsed, flush=True)


if __name__ == "__main__":
  parser = ArgumentParser(description=__doc__)
  parser.add_argument("--packages", type=Path, default=arc.ROOT / "build/engineering")
  parser.add_argument("--out", type=Path, required=True)
  parser.add_argument("--timing", type=Path)
  parser.add_argument("tags", nargs="*")
  args = parser.parse_args()
  process(args.packages, args.out, args.tags or list(r.GROUPS), args.timing)
