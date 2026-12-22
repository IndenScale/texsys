"""Freeze source metadata for additional sites and equipment experiments before any file inspection."""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import perf_counter
import sys
import subprocess
import json

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "telemetry"))
from capture import check, file_sha, write, load, valid, transfer  # noqa: E402
import capture  # noqa: E402

CATALOG = {
  "f31654879": "https://api.figshare.com/v2/articles/31654879",
  "z10050368": "https://zenodo.org/api/records/10050368",
  "z6793217": "https://zenodo.org/api/records/6793217",
  "z10069402": "https://zenodo.org/api/records/10069402",
  "z18714476": "https://zenodo.org/api/records/18714476",
  "z23074732": "https://zenodo.org/api/records/23074732",
}


def register(work):
  dst = work / "pool.json"
  check(not dst.exists(), "Do not replace the sample")
  sources = {}
  for key, url in CATALOG.items():
    ref = work / "catalog" / (key + ".json")
    if not ref.exists():
      ref.parent.mkdir(exist_ok=True, parents=True)
      packet = subprocess.check_output(
        [
          "curl",
          "-q",
          "--fail",
          "--silent",
          "--show-error",
          "--location",
          "--proto",
          "=https",
          "--max-time",
          "45",
          "--retry",
          "1",
          url,
        ]
      )
      json.loads(packet)
      ref.write_bytes(packet)
    raw = load(ref)
    data = raw.get("metadata", raw)
    selected = []
    for item in sorted(raw["files"], key=lambda r: r["size"]):
      if key.startswith("f"):
        name = item["name"]
        checksum = item["computed_md5"]
        check(checksum == item["supplied_md5"] and str(raw["id"]) == key[1:], "Unexpected version")
        link = item["download_url"]
        check(link == "https://ndownloader.figshare.com/files/" + str(item["id"]), "Unverified file host")
        links = [link, "https://figshare.com/ndownloader/files/" + str(item["id"])]
      else:
        name = item["key"]
        checksum = item["checksum"].removeprefix("md5:")
        link = item["links"]["self"]
        check(
          str(raw["id"]) == key[1:] and link.startswith(url + "/files/") and link.endswith("/content"),
          "Unverified record",
        )
        links = [link, "https://zenodo.org/records/" + key[1:] + "/files/" + capture.quote(name) + "?download=1"]
      check(
        name
        and Path(name).name == name
        and name not in (".", "..")
        and not any(ord(c) < 32 or c == "\\" for c in name)
        and 0 < item["size"] <= 1024**3
        and len(checksum) == 32,
        "Invalid metadata",
      )
      selected.append(dict(path=name, links=links, md5=checksum, bytes=item["size"]))
    sources[key] = dict(doi=data["doi"], source=url, revision=file_sha(ref), title=data["title"], selected=selected)
  write(dst, dict(format="texsys.recordings.sources/1", scripts=ids(), reserve=sources))
  print(file_sha(dst), sum(len(z["selected"]) for z in sources.values()))


def ids():
  return {p.name: file_sha(p) for p in (HERE / "protocol.md", Path(__file__), Path(capture.__file__))}


def transfers(work, pin, name):
  check(file_sha(work / "pool.json") == pin, "Expected a pinned registry")
  cfg = load(work / "pool.json")
  check(
    cfg["scripts"] == ids() and name.isidentifier() and not (work / (name + ".json")).exists(),
    "Reader or prior campaign",
  )
  items = []
  for k, row in cfg["reserve"].items():
    for i, file in enumerate(row["selected"], 1):
      items.append((work, k, "reserve", f"{k}-{i:02d}", file))
  t0 = perf_counter()
  with ThreadPoolExecutor(max_workers=3) as pool:
    results = list(pool.map(transfer, sorted(items, key=lambda tup: -tup[-1]["bytes"])))
  ledger = dict(
    format="texsys.recordings.acquisition/1", pool=pin, results=results, ms=round(1000 * (perf_counter() - t0), 3)
  )
  check(
    all(
      r["status"] != "received" or valid(work / "originals/reserve" / r["group"] / r["path"], f)
      for r, (_, _, _, _, f) in zip(results, sorted(items, key=lambda tup: -tup[-1]["bytes"]), strict=True)
    ),
    "Damaged original",
  )
  write(work / (name + ".json"), ledger)
  print(file_sha(work / (name + ".json")), sum(r["status"] == "received" for r in results), len(results))


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("work", type=Path)
  p.add_argument("--pin")
  p.add_argument("--receipt", default="downloads")
  a = p.parse_args()
  if a.pin:
    transfers(a.work.resolve(), a.pin, a.receipt)
  else:
    register(a.work.resolve())
