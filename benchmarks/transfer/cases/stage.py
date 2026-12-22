"""Group original papers and drawings by their parent directory. Run the sealed earlier compiler for each split."""

from __future__ import annotations
from argparse import ArgumentParser
from pathlib import Path, PurePosixPath
from time import perf_counter
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[2] / "tools/environment_factory/fixtures")]
import fixture_lab as lab  # noqa: E402
from acquire import load, write, blob, file_sha, ensure, configuration  # noqa: E402

POOL = "sha256:fdaf23c70bbf80cca26919aac97ed7a77594a20ee96c1ad2d6b5380936bfab4f"
ENGINE = "sha256:35eef182ae49c8aa0740e87f851ddf3dc770f5c39e876bf9c8a44d6c0b0cd00c"


def source(work):
  data = load(work / "pool.json")
  ensure(file_sha(work / "pool.json") == POOL and configuration() == data["programs"], "Changed population")
  return data["records"]


def scopes(records, split):
  out = {}
  for key, row in records.items():
    if row["split"] != split:
      continue
    dirs = sorted(
      {str(PurePosixPath(n).parent) for n, r in row["entries"].items() if r["extension"] == ".dxf" and "seal" in r}
    )
    for i, parent in enumerate(dirs):
      items = [
        n
        for n, r in row["entries"].items()
        if r["extension"] in {".dxf", ".pdf"} and "seal" in r and str(PurePosixPath(n).parent) == parent
      ]
      out[f"{key}-{i + 1:03d}"] = dict(product=key, folder=parent, files=items)
  return out


def initial(work, split):
  start = perf_counter()
  dataset = source(work)
  groups = scopes(dataset, split)
  folder = work / ("input-" + split)
  folder.mkdir()
  for tag, row in groups.items():
    key = row["product"]
    (folder / tag).mkdir()
    for path in row["files"]:
      entry = dataset[key]["entries"][path]
      target = folder / tag / PurePosixPath(path).name
      with target.open("xb") as fp:
        fp.write(blob(work, key, entry))
      ensure(file_sha(target) == entry["seal"], "Materialization drift")
  duration = round(1000 * (perf_counter() - start), 4)
  out = work / ("before-" + split)
  result = lab.build(folder, out, ENGINE)
  lab.trusted(out, result["content"])
  source(work)
  report = dict(
    format="texsys.fixture.external/1",
    pool=POOL,
    engine=ENGINE,
    script=file_sha(Path(__file__)),
    groups=groups,
    ms=duration,
    report=result,
  )
  write(work / ("baseline-" + split + ".json"), report)
  print(split, file_sha(work / ("baseline-" + split + ".json")))
  if split == "dev":
    print(result)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("work", type=Path)
  p.add_argument("split", choices=["dev", "reserve"])
  args = p.parse_args()
  initial(args.work.resolve(), args.split)
