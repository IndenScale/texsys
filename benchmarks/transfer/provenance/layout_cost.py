"""Measure reintroducing a single-board source, including extraction failures and full repository release costs."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter, defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import panel_trials as panel  # noqa:E402
from panel_inputs import STAGES, read, seal, check, file_sha, fingerprint, pcb  # noqa:E402
import partition_links as links  # noqa:E402

POLICY = "sha256:8c2d71f9581546bf377cdb4c4dfe3dffb4d8a81f6197a48556fe54480a0d713d"
BATCHES = {
  "dev": "sha256:d93ea6813155799db0fb48fad7a59fbbe12509906bcb963de067c4760386be32",
  "first": "sha256:1f7c94b6069964a48130ebc6ff443763a4b14c649746cef7b83e8c698d9be69e",
  "second": "sha256:c12d11f4accb96c6b2ad929ccda892790d4e9777ae4d650deb1679dd3de010e5",
}


def basket(w, part):
  base = w / "sheets"
  check(file_sha(base / (part + ".json")) == BATCHES[part], "Changed release")
  r = read(base / (part + ".json"))
  folders = w / "profiles"
  check(
    file_sha(folders / (part + ".json")) == r["native"]
    and file_sha(w / "geometry" / (part + ".json")) == r["geometry"],
    "Stale traces",
  )
  native = read(folders / (part + ".json"))
  rows = read(w / "geometry" / (part + ".json"))["records"]
  counts = Counter(k for p in native["paths"].values() for k in p.values())
  cases = defaultdict(list)
  for uid, files in native["paths"].items():
    if len(files) != 1:
      continue
    ((path, key),) = files.items()
    if counts[key] > 1:
      continue
    entry = rows[key]
    if entry["status"] == "pass":
      name = "plain" if entry["rings"] == 1 else "window"
    elif entry["status"] == "indeterminate":
      name = "disagreement" if "rings" in entry else "not_read"
    else:
      continue
    cases[name].append((uid, path, key))
  return {k: min(opts, key=lambda it: fingerprint(["texsys.incremental.mount/1", it[0]])) for k, opts in cases.items()}


def repeat(w, part):
  import profile_traces as traces

  check(traces.method() == read(w / "geometry/controls.json")["tools"], "Other tools")
  group = read(w / "sheets" / (part + ".json"))
  items = read(w / "pool.json")["entries"]
  old = read(w / "geometry" / (part + ".json"))["records"]
  deployments = read(w / "profiles" / (part + ".json"))
  data = {}
  for kind, (uid, alias, key) in sorted(basket(w, part).items()):
    meta = items[uid]
    with TemporaryDirectory(dir=w) as tmp:
      path = Path(tmp)
      payload = path / "raw"
      receipt = links.acq.checked(w, meta["kind"], meta["key"])
      check(receipt["sha"] == meta["source"], "Missing original")
      t = monotonic()
      archive = links.acq.location(w, meta["kind"], meta["key"])[1]
      obs = links.reader.examine(archive, meta["kind"], payload)
      check(obs["files"] == meta["files"] and file_sha(payload / alias) == key, "Archive drift")
      projection = monotonic() - t
      stamp, warm = pcb.measure(path, key, payload / alias, deployments["engine"])
      k, result, ms = traces.verify((path, key, stamp, deployments["engine"]))
      total = monotonic() - t
      check(
        not warm and k == key and result == old[key] and stamp["record"] == deployments["records"][key]["record"],
        "Independent cold observation differs",
      )
      data[kind] = dict(
        repository=uid,
        source=key,
        archive_bytes=receipt["bytes"],
        original_transfer_s=receipt["seconds"],
        status=result["status"],
        projection_s=round(projection, 6),
        native_ms=stamp["ms"],
        geometry_ms=ms,
        combined_s=round(total, 6),
        submitted=key in group["group"]["entries"],
      )
      print(part, kind, round(total, 4), flush=True)
  card = dict(
    format="texsys.layout.marginal/1", phase=part, code=file_sha(Path(__file__)), group=BATCHES[part], measures=data
  )
  print(seal(w / "cost" / (part + ".json"), card), flush=True)


def restore(w, part):
  panel.frozen(w / "sheets", POLICY)
  group, stamp = panel.sources(w, part, w / "sheets", BATCHES[part], POLICY)
  for kind, (uid, _, key) in sorted(basket(w, part).items()):
    if key not in group.items:
      continue
    path = w / "cost" / (part + "-" + kind + ".json")
    if path.exists():
      previous = read(path)
      check(
        previous["code"] == file_sha(Path(__file__))
        and previous["source"] == key
        and previous["release"] == stamp["release"],
        "Stale timing",
      )
      continue
    outcome = group.marginal(stamp, key)
    print(
      part,
      kind,
      outcome["add_seconds"],
      outcome["cold_seconds"],
      seal(path, dict(**outcome, code=file_sha(Path(__file__)), group=BATCHES[part], repository=uid)),
      flush=True,
    )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("action", choices=("acquire", "restore"))
  a = p.parse_args()
  for part in reversed(STAGES):
    (repeat if a.action == "acquire" else restore)(a.home.resolve(), part)
