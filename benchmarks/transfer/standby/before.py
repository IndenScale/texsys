"""Re-run both sealed facility compilers without reading the held-out results."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from time import perf_counter
import sys

HERE = Path(__file__).resolve().parent
FACTORY = HERE.parents[2] / "tools/environment_factory"
sys.path.insert(0, str(FACTORY / "merit"))
import admit  # noqa: E402
from admit import check, load, write, file_sha, fingerprint, regrade  # noqa: E402
import sizing  # noqa: E402
import compile as prior  # noqa: E402

REGISTRY = "sha256:86b59bc2e7ce5b4518c9527f25b8afd7b22e649b712a3e629b910b8bbc351f38"
CATALOG = "sha256:a161bf0c925ed97d18e6f23e0496e764fa476a2d4c8585edc901d28c2529295d"
TOOLS = [
  "sha256:0f260784e0730e08f8a54b16c27fac4dbe36011ead1bc29728586f688e395ccc",
  "sha256:f01d82c8dab2d969d406a77843032cbfc230c18108c7e02d6d1d315d2fe1a810",
  "sha256:4691ad548090c516bc4f63754aea6e7b03be19c5171882d927c78b925448aaef",
  "sha256:cd30638ebd32b30eb217ca507f1712085d031a9be0d3e40050799876b79d45a9",
]


def versions():
  programs = [fingerprint(prior.code_hashes()), *[fingerprint(m.freeze()) for m in (sizing, regrade, admit)]]
  check(programs == TOOLS, "Unfrozen baseline")
  return dict(
    compilers=programs,
    runner=file_sha(Path(__file__)),
    sample=REGISTRY,
    protocol=file_sha(HERE / "protocol.md"),
    catalog=CATALOG,
    lock=file_sha(FACTORY / "assemblies/uv.lock"),
  )


def inventory(home, fold, receipt):
  pool = home / "pool.json"
  sources = home / "downloads.json"
  check(file_sha(pool) == REGISTRY and file_sha(sources) == receipt, "Batch changed")
  rows = load(pool)["rows"]
  files = load(sources)
  check(files["sample"] == REGISTRY and set(files["files"]) == {r["id"] for r in rows}, "Acquisition changed")
  folder = home / "originals" / fold
  docs = {}
  selected = {}
  for record in rows:
    if record["partition"] != fold:
      continue
    key = record["id"]
    selected[key] = record["registry"]
    for n, info in files["files"][key].items():
      if info["state"] != "received":
        continue
      rel = key + "/" + n
      check(info["sha"] == file_sha(folder / rel), "Changed file")
      docs[rel] = dict(
        source="pdf" if n.endswith(".pdf") else "html",
        split=fold,
        label=rel,
        path=rel,
        seal=info["sha"],
        origin=info["url"],
      )
  check({f.relative_to(folder).as_posix() for f in folder.rglob("*") if f.is_file()} == set(docs), "Omitted source")
  return folder, selected, docs


def run(home, fold, receipt, pin):
  meta = versions()
  check(fingerprint(meta) == pin, "Drift")
  src, subjects, items = inventory(home, fold, receipt)
  out = home / ("before-" + fold)
  out.mkdir()
  sheet = home.parent / "public9/catalog/SL-70808.pdf"
  t = perf_counter()
  one = sizing.build(src, out / "base", sheet=sheet, revision=CATALOG, expected=TOOLS[1])
  two = regrade.build(src, out / "base", one["content"], out / "merit", sheet, CATALOG, TOOLS[2])
  three = admit.screen_release(src, out / "merit", two["content"], TOOLS[3])
  write(out / "review.json", three)
  examples = {}
  design = set()
  for n, (key, item) in enumerate(sorted(items.items())):
    row = prior.compile_one(out / "facilities" / str(n), src, item, TOOLS[0])
    examples[key] = row
    if row["tasks"]:
      design.add(key.split("/")[0])
  check((src, subjects, items) == inventory(home, fold, receipt) and meta == versions(), "Inputs changed")
  summary = dict(
    format="texsys.registry.before/1",
    settings=meta,
    pin=pin,
    fold=fold,
    acquisition=receipt,
    registered=subjects,
    actual_files=len(items),
    stages=dict(Counter(x["stage"] for x in examples.values())),
    documents=examples,
    facilities=sorted(design),
    capacity=one,
    extension=two,
    recheck=dict(allow=three["allow"], scope_status=three["status"], receipt=file_sha(out / "review.json")),
    elapsed_ms=sizing.ms(t),
  )
  path = home / ("baseline-" + fold + ".json")
  write(path, summary)
  print(fold, file_sha(path), flush=True)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("--downloads")
  p.add_argument("--pin")
  a = p.parse_args()
  if not a.downloads:
    print(fingerprint(versions()))
  else:
    for fold in ("dev", "reserve"):
      run(a.home.resolve(), fold, a.downloads, a.pin)
