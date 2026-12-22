"""Build deterministic Harbor packages, including the development control with new resource tasks."""

from argparse import ArgumentParser
from pathlib import Path
from census import dossier, load, file_sha, write, require, seal, fingerprint
from shipment import pack


def main(work):
  require(load(work / "freeze.json") == seal(), "Methods changed")
  stages = load(work / "measure.json")["stages"]
  proof = {}
  for tag, folder, edition in [("dev", "dev-01", "v8-dev"), ("reserve", "first", "v8")]:
    stage = stages[tag]
    root = dossier.trusted(work / folder, stage["content"])
    data = root / "harbor"
    archive = pack(data, work / ("texsys-harbor-" + edition + ".tar.gz"))
    controls = load(work / ("closed-" + tag + ".json"))
    require(
      controls["content"] == stage["content"] and controls["classes"] == stage["totals"]["classes"], "Wrong control set"
    )
    pin = {f.name: file_sha(f / "dataset.toml") for f in sorted(data.iterdir())}
    proof[tag] = dict(
      **archive, content=stage["content"], classes=controls["classes"], controls=controls["counts"], manifests=pin
    )
    print(tag, proof[tag])
  write(
    work / "dataset.json",
    dict(
      archives=proof,
      engine=fingerprint(dossier.freeze()),
      analysis=file_sha(work / "measure.json"),
      tool=file_sha(Path(__file__)),
    ),
  )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("work", type=Path)
  main(p.parse_args().work.resolve())
