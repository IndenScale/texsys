"""Repeat only interrupted, whole development shards with unchanged raw bytes, settings and wall budget."""

from argparse import ArgumentParser
from pathlib import Path
import shutil
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import before  # noqa:E402
from before import compact, file_sha, check, read, prev  # noqa:E402


def replay(w, name, pin):
  check(name.split("-")[0] in ("guides", "archives", "same"), "Not a development shard")
  data = before.population(w)
  path = w / "prior" / (name + ".json")
  check(file_sha(path) == pin, "Unconfirmed prior")
  old = read(path)
  keys = data["batches"][name]
  check(
    old["inputs"] == before.INPUT
    and old["method"] == before.METHOD
    and old["code"] == file_sha(Path(prev.__file__))
    and old["run"]["status"] == "error"
    and old["run"]["trace"] == file_sha(w / "legacy" / (name + ".error"))
    and set(keys) == old["results"].keys(),
    "Unconfirmed failure",
  )
  work = w / "retry"
  src = w / "originals" / name
  dest = work / "originals" / name
  check(not dest.exists(), "Repeat already initiated")
  shutil.copytree(src, dest)

  def originals():
    check(
      before.population(w) == data
      and {g.name for g in dest.iterdir()} == set(keys)
      and all(
        {p.name: file_sha(p) for p in (dest / k).iterdir()}
        == {n: r["sha"] for n, r in data["groups"][k]["files"].items()}
        for k in keys
      ),
      "Changed originals",
    )

  originals()
  _, rows, run = prev.shard(work, before.METHOD, name, keys)
  originals()
  check(file_sha(path) == pin and rows.keys() == old["results"].keys(), "History changed")
  ticket = compact(
    work / "prior" / (name + ".json"),
    dict(method=before.METHOD, inputs=before.INPUT, code=old["code"], run=run, results=rows),
  )
  print(
    compact(
      work / "status" / (name + ".json"),
      dict(shard=name, method=file_sha(Path(__file__)), initial=pin, repeat=ticket, first=old["run"], second=run),
    ),
    run["status"],
    flush=True,
  )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("shard")
  p.add_argument("--prior", required=True)
  args = p.parse_args()
  replay(args.home.resolve(), args.shard, args.prior)
