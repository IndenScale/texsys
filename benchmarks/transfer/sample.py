"""Deterministically draw unseen firmware families without opening their product definitions."""

from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath
import tarfile

HERE = Path(__file__).resolve().parent
COUNTS = {"qmk": 120, "via": 60, "zmk": 20}
SEED = "texsys-transfer-families-v1"


def family(kind, path):
  parts = path.split("/")
  return (
    "/".join(parts[:2]) if kind == "qmk" and parts[0].lower() in {"handwired", "converter", "community"} else parts[0]
  )


def key(name):
  return sha256((SEED + "\n" + name).encode()).digest()


def draw(manifest, root, *, exclude=(), prefix="Y", counts=None):
  items = []
  stats = {}
  for kind, quota in (counts or COUNTS).items():
    spec = manifest["archives"][kind]
    raw = root / (spec["repo"].split("/")[1] + ".tgz")
    if sha256(raw.read_bytes()).hexdigest() != spec["sha256"]:
      raise ValueError("Input changed.")
    excluded = {family(kind, x["locator"]).casefold() for x in [*manifest["subjects"], *exclude] if x["source"] == kind}
    candidates = {}
    with tarfile.open(raw, "r:gz") as ar:
      for obj in ar:
        path = obj.name.partition("/")[2]
        if not obj.isfile() or not path.startswith(spec["prefix"]):
          continue
        rel = path.removeprefix(spec["prefix"])
        if kind == "qmk" and rel.endswith("/keyboard.json"):
          loc = rel.removesuffix("/keyboard.json")
        elif kind == "via" and rel.endswith(".json"):
          loc = rel
        elif kind == "zmk" and rel.endswith(".zmk.yml") and len(PurePosixPath(rel).parts) == 2:
          loc = rel.split("/")[0]
        else:
          continue
        fam = family(kind, loc).casefold()
        if fam not in excluded:
          candidates.setdefault(fam, []).append(loc)
    stats[kind] = dict(candidates=len(candidates), requested=quota)
    if len(candidates) < quota:
      raise ValueError(stats)
    for fam in sorted(candidates, key=lambda s: key(kind + "/" + s))[:quota]:
      loc = min(candidates[fam], key=lambda s: key(kind + "/" + s))
      items.append(
        dict(
          id=f"{prefix}{len(items) + 1:03}", label=f"{kind.upper()} · {loc}", locator=loc, source=kind, split="external"
        )
      )
  print(stats)
  return items


if __name__ == "__main__":
  cli = argparse.ArgumentParser(description=__doc__)
  cli.add_argument("corpus", type=Path)
  cli.add_argument("out", type=Path)
  candidates = cli.add_mutually_exclusive_group()
  candidates.add_argument("--replication", action="store_true")
  candidates.add_argument("--wiring", action="store_true")
  args = cli.parse_args()
  data = json.loads((HERE / "sources.json").read_text())
  if args.wiring:
    exclude = [
      item
      for group in ("external", "replication")
      for item in json.loads((HERE / group / "sources.json").read_text())["subjects"]
    ]
    data["archives"] = {"qmk": data["archives"]["qmk"]}
    derived = draw(data, args.corpus, exclude=exclude, prefix="W", counts={"qmk": 100})
    pages = None
  elif args.replication:
    exclude = json.loads((HERE / "external/sources.json").read_text())["subjects"]
    derived = draw(data, args.corpus, exclude=exclude, prefix="Z", counts={"qmk": 60, "via": 30, "zmk": 10})
    pages = HERE / "replication/pages.json"
  else:
    derived = draw(data, args.corpus)
    pages = HERE / "external/pages.json"
  data["subjects"] = derived + (json.loads(pages.read_text()) if pages else [])
  with args.out.open("x") as stream:
    json.dump(data, stream, ensure_ascii=False, indent=2)
    stream.write("\n")
