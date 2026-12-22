"""Apply the preceding raw-data pipeline unchanged to three additional published trees."""

from __future__ import annotations
from argparse import ArgumentParser
from pathlib import Path
from contextlib import contextmanager, ExitStack, redirect_stdout
from unittest.mock import patch
from time import perf_counter
import sys

HERE = Path(__file__).resolve().parent
PRIOR = HERE.parent / "power_runs"
sys.path[:0] = [str(HERE), str(PRIOR)]
import measurements as run  # noqa:E402
from measurements import before, check, seal, save, read  # noqa:E402
import prefetch  # noqa:E402
import acquisition  # noqa:E402

source = before.src
catalog = source.c
REPOS = {
  "i07": ["inference_results_v0.7", "89260c7a0bb2bb86f4adaf1d88e0307162eb602b"],
  "i10": ["inference_results_v1.0", "f7759baf2fdb9e17d97f07326db6d461d6dc1ef2"],
  "i11": ["inference_results_v1.1", "760808950d22ebc00a755144731ed9189b6a80be"],
}
# Preserve both existing judgments. Configuration overrides are local to this experiment.
PREVIOUS = "sha256:fdebc3feefee632d70ea048d6fb3ba5d19a1026d46fc0e70e0e8d429da6deb6a"


def registration():
  files = [Path(__file__), HERE / "protocol.md", *[Path(m.__file__) for m in (catalog, source, before, run, prefetch)]]
  check(run.fingerprint(run.source_batch.freeze(acquisition)) == PREVIOUS, "Prior meter evaluator changed")
  return dict(
    repos=REPOS,
    method={str(f.relative_to(HERE.parent)): seal(f) for f in files},
    portfolio=before.ENTRY,
    measurement=PREVIOUS,
  )


@contextmanager
def version(home, pin, ready=False):
  index = home / "full.json"
  check(pin and seal(index) == pin and read(index)["extension"] == registration(), "Unpinned archived inputs")
  with ExitStack() as ctx:
    ctx.enter_context(patch.object(catalog, "REPOS", REPOS))
    ctx.enter_context(patch.object(source, "PIN", pin))
    if ready:
      ctx.enter_context(patch.object(before, "PANEL", seal(home / "selection.json")))
      ctx.enter_context(patch.object(run, "SOURCES", seal(home / "reception-all.json")))
      ctx.enter_context(patch.object(run, "HISTORY", dict(second=seal(home / "earlier/second-pins.json"))))
    yield


def tree(home):
  rules = registration()
  entries = {}
  with patch.object(catalog, "REPOS", REPOS):
    for k in sorted(REPOS):
      entry = catalog.index(home, k)
      entries[k] = save(home / (k + "-index.json"), entry)
      print(k, entry["systems"], len(entry["projects"]), entry["meters"], entry["counts"], flush=True)
  print(
    save(
      home / "full.json", dict(method=seal(Path(catalog.__file__)), releases=REPOS, source=entries, extension=rules)
    ),
    flush=True,
  )


def obtain(home, pin):
  with version(home, pin):
    source.main(home, "plan")
    records = source.inputs(home)["batches"]
    pre = {k: prefetch.fetch(home, k, row) for k, row in records.items()}
    if not (home / "prefetch.json").exists():
      save(home / "prefetch.json", pre)
    source.main(home, "all")
    with patch.object(before, "PANEL", seal(home / "selection.json")):
      before.produce(home, "second", home / "earlier")


def release(home, pin):
  with version(home, pin, True):
    folder = home / "initial"
    destination = home / "hidden.log"
    if not (folder / "study.json").exists():
      start = perf_counter()
      with destination.open("a") as fp, redirect_stdout(fp):
        run.evaluate(home, "second", folder, driver=acquisition, pin=PREVIOUS, sign=pin)
      save(home / "cost-meter.json", dict(seconds=perf_counter() - start, human_seconds=None))
    study = folder / "study.json"
    data = read(study)
    check(
      data["registration"] == pin
      and data["engine"] == PREVIOUS
      and data["previous"] == run.HISTORY["second"]
      and data["sources"] == run.SOURCES,
      "Changed previous publication",
    )
    check(data["releases"].keys() == REPOS.keys(), "Lost a release")
    print(seal(study), flush=True)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("op", choices=("tree", "obtain", "baseline"))
  p.add_argument("--pin")
  a = p.parse_args()
  root = a.home.resolve()
  if a.op == "tree":
    tree(root)
  elif a.op == "obtain":
    obtain(root, a.pin)
  else:
    release(root, a.pin)
