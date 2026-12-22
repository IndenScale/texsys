"""Freeze the previous public raw-material entry point on each preregistered directory."""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from time import monotonic
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "interchange"))
import incumbent as prev  # noqa:E402
from incumbent import read, check, compact, file_sha, factory  # noqa:E402

INPUT = "sha256:bfee7a544c6f8750c665ce4ca15bebbda3e3bc478d6f3a4d43e780dddd3f4829"
METHOD = "sha256:3e2b812b371c01bd019f01f6cbc2d6b662d5a21eafcca506ecbb827c7dedc507"


def population(w):
  f = w / "population.json"
  check(file_sha(f) == INPUT and factory.fingerprint(factory.freeze()) == METHOD, "Different compiler or materials")
  data = read(f)
  raw = w / "originals"
  check({d.name for d in raw.iterdir()} == data["batches"].keys(), "Lost batch")
  for name, items in data["batches"].items():
    folder = raw / name
    check({d.name for d in folder.iterdir()} == set(items), "Group changed")
    for k in items:
      members = data["groups"][k]
      check(
        members["batch"] == name
        and {f.name: file_sha(f) for f in (folder / k).iterdir()} == {n: d["sha"] for n, d in members["files"].items()},
        "Changed source material",
      )
  return data


def assess(w, n):
  data = population(w)
  t = monotonic()
  check(not (w / "legacy").exists(), "Preserve prior baseline")
  seals = {}
  with ThreadPoolExecutor(n) as pool:
    order = sorted(data["batches"], key=lambda k: (k.startswith(("first", "second")), k[-3:], k))
    jobs = [pool.submit(prev.shard, w, METHOD, k, data["batches"][k]) for k in order]
    for pending in as_completed(jobs):
      k, r, info = pending.result()
      token = compact(
        w / "prior" / (k + ".json"),
        dict(method=METHOD, code=file_sha(Path(prev.__file__)), inputs=INPUT, results=r, run=info),
      )
      seals[k] = token
      print(k, info["status"], len(r), round(monotonic() - t, 3), flush=True)
  elapsed = monotonic() - t
  check(population(w) == data and seals.keys() == data["batches"].keys(), "Population changed")
  key = compact(
    w / "prior.json",
    dict(
      code=file_sha(Path(__file__)), deployed=METHOD, inputs=INPUT, receipts=seals, workers=n, elapsed=round(elapsed, 5)
    ),
  )
  print(key, flush=True)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("--workers", type=int, choices=range(1, 5), default=3)
  a = p.parse_args()
  assess(a.home.resolve(), a.workers)
