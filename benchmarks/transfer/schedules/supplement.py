"""Join migration receipts and official site links by content. Reapply both legacy readers only to added files."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from time import monotonic
import multiprocessing
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import initial_scan as baseline  # noqa:E402
from initial_scan import duty, ledger, read, file_sha, sign, check, STAGES, digest, encode  # noqa:E402
import public_directory as sites  # noqa:E402
import public_moves as relocation  # noqa:E402

BEFORE = "sha256:9a59ceaa6929446871ef831181d6ef5ac0a0d4c9cbb25e054023211c91f5df92"
DIRECTORY = "sha256:1ce77d20ec32b7bdfaaa5b19e6b5eb86900a19a49a56de6c8c317c12c907ae6a"
PAGES = "sha256:0a1041bfb75477f3d75361124612674ae728eeb4d1aa36c84bf2df41c688b527"
REQUEST = "sha256:38d4baf6b364d7d25e404e7b78d82638a548b4f2c1a88cfb03e15b04646ecc64"
MOVES = "sha256:5d6ed3d60fb370230a965972b884cad0d112ce9ba3ddd847468f4bdceeffa3ca"


def links(w, pin):
  site = w / "directory"
  check(
    file_sha(w / "before.json") == BEFORE
    and file_sha(site / "selection.json") == DIRECTORY
    and file_sha(site / "links.json") == PAGES
    and file_sha(site / "files.json") == pin
    and read(site / "selection.json") == sites.directory(w),
    "Different discovery",
  )
  extra = w / "moves"
  check(
    file_sha(extra / "selection.json") == REQUEST
    and file_sha(extra / "delivery.json") == MOVES
    and read(extra / "selection.json") == relocation.moved(w),
    "Different migration",
  )
  revision = read(site / "files.json")
  catalog = read(site / "links.json")
  check(
    revision["discovery"] == PAGES
    and catalog["selection"] == revision["selection"] == DIRECTORY
    and catalog["documents"].keys() == revision["records"].keys(),
    "Broken document links",
  )
  seen = {}
  for k, rec in catalog["pages"].items():
    file = site / "landing" / (k + ".html")
    check(
      read(file.with_suffix(".json")) == rec and (file_sha(file) if file.exists() else None) == rec["sha"],
      "Page changed",
    )
    if rec["sha"]:
      check(sites.links(file, rec["url"]) == rec["documents"], "Library changed")
    for u in rec.get("documents", {}).get("links", {}):
      seen.setdefault(sites.code(u), dict(url=u, pages=[]))["pages"].append(k)
  for rec in seen.values():
    rec["pages"].sort()
  check(seen == catalog["documents"], "Discovery list drift")
  return read(extra / "delivery.json")["receipts"], revision["records"], seen


def main(w, pin):
  extended = w / "added"
  changed, extra, discovery = links(w, pin)
  first = read(w / "before.json")
  check(
    first["program"] == file_sha(Path(baseline.__file__))
    and first["mixed"] == ledger.policy()
    and first["reader"] == digest(encode(duty.locked())),
    "Different original compiler",
  )
  phases = {}
  originals = {}
  for phase in STAGES:
    start = monotonic()
    source = w / "before" / (phase + ".json")
    check(file_sha(source) == first["phases"][phase], "Missing prior row")
    old = read(source)
    records = old["records"]
    to_read = {}
    if phase == "first":
      for k, r in extra.items():
        check(k not in records and discovery[k]["url"] == r["url"], "Carrier collision")
        records[k] = dict(
          group="directory",
          identity=k,
          pages=discovery[k]["pages"],
          receipt=r["status"],
          source=r["sha"],
          incumbent=ledger.missing(dict(status="unavailable", download=r["status"])),
          duty=dict(status="indeterminate", source=None, reason=r["status"]),
          repeat=None,
        )
    for k, r in records.items():
      if k in changed:
        delta = changed[k]
        check(not r["source"] and delta["selection"] == REQUEST, "Replaced original")
        r.update(previous=r["receipt"], receipt=delta["status"], source=delta["sha"])
      added = k in changed or k in extra
      r["added"] = added
      if not r["source"]:
        if k in changed:
          r["incumbent"] = ledger.missing(dict(status="unavailable", download=r["receipt"]))
          r["duty"] = dict(status="indeterminate", source=None, reason=r["receipt"])
        continue
      if added:
        file = (w / "moves" if k in changed else w / "directory/pdf") / (k + ".pdf")
        check(not file.is_symlink() and file_sha(file) == r["source"], "Replaced addition")
        dest = baseline.source(extended, phase, k)
        dest.parent.mkdir(exist_ok=False, parents=True)
        with dest.open("xb") as output:
          output.write(file.read_bytes())
        to_read[k] = r
      else:
        dest = baseline.source(w, phase, k)
      check(not dest.is_symlink() and file_sha(dest) == r["source"], "Different anonymous projection")
    for k in sorted(records, key=lambda k: (records[k]["added"], records[k]["group"] != "reference", k)):
      row = records[k]
      row["canonical"] = originals.setdefault(row["source"], k) if row["source"] else None
    job = None
    times = {}
    if to_read:
      _, data, job = ledger.old.shard(extended, ledger.ENGINE, phase, list(to_read))
      tasks = [
        (k, baseline.source(extended, phase, k), dict(digest=r["source"], status=r["receipt"]))
        for k, r in to_read.items()
      ]
      with ProcessPoolExecutor(max_workers=5, mp_context=multiprocessing.get_context("spawn")) as pool:
        for k, result, ms in pool.map(duty.one, tasks):
          records[k].update(incumbent=data[k], duty=result)
          times[k] = ms
    card = dict(
      format="texsys.publications.merged/1",
      phase=phase,
      before=file_sha(source),
      directory=pin,
      moves=MOVES,
      job=job,
      timing=times,
      records=records,
      devices=old["devices"],
      seconds=round(monotonic() - start, 5),
    )
    phases[phase] = sign(extended / (phase + ".json"), card)
    print(phase, len(to_read), job["status"] if job else "no_files", flush=True)
  result = dict(
    format="texsys.publications.recovered/1",
    before=BEFORE,
    queue=REQUEST,
    moves=MOVES,
    catalogue=PAGES,
    directory=pin,
    phases=phases,
    program=file_sha(Path(__file__)),
    totals=dict(Counter(r["status"] for r in extra.values())),
  )
  print(result["totals"], sign(w / "merged.json", result), flush=True)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("directory")
  a = p.parse_args()
  main(a.home.resolve(), a.directory)
