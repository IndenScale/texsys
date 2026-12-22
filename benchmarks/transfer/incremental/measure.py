"""Paired, order-balanced incremental production. Both paths materialize and recheck every complete release."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter
import sys
import shutil

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import cohorts as ref  # noqa:E402
from cohorts import check, save, file_sha, load, fingerprint  # noqa:E402
import delta  # noqa:E402

PANELS = "sha256:234ea344f434049dd9aba8250377f13d0ca6046a444776bc94a765739a7490e8"


def preserved(work, key):
  f = work / "old" / (key + ".json")
  check(load(f)["panels"] == PANELS, "Different study")
  return file_sha(f)


def lock(work):
  files = [
    Path(__file__),
    Path(ref.__file__),
    ref.ENGINE / "test_delta.py",
    ref.ENGINE / "release.py",
    HERE / "protocol.md",
  ]
  return dict(
    format="texsys.cost.method/1",
    sources=PANELS,
    version=delta.implementation(),
    assets={str(f.relative_to(HERE.parents[2])): file_sha(f) for f in files},
    prior={k: preserved(work, k) for k in ref.PINS},
  )


def validate(work, stamp):
  cmd = work / "method.json"
  check(file_sha(cmd) == stamp and load(cmd) == lock(work), "Different method")


def publish(driver, source, archive, folder, previous, reverse):
  start = perf_counter()
  item = delta.create(driver, source, archive, previous)
  built = delta.timer(start)
  clocks = {}
  details = []
  for kind in ("restore", "snapshot") if reverse else ("snapshot", "restore"):
    start = perf_counter()
    seal, summary = delta.verify(
      driver, source, archive, item["archive"], destination=folder if kind == "restore" else None
    )
    clocks[kind] = delta.timer(start)
    check(seal == item["content"] and not summary["decisions"].get("error"), "Corrupted release")
    details.append(fingerprint(summary))
  check(details[0] == details[1], "Different reports")
  return dict(
    receipt=item["content"],
    archive=item["archive"],
    tasks=item["tasks"],
    classes=item["classes"],
    counts=item["counts"],
    cached=item["cached"],
    work=item["work"],
    files=item["files"],
    objects=item["objects"],
    expanded=item["expanded"],
    bytes=item["bytes"],
    build_ms=built,
    restore_ms=clocks["restore"],
    verify_ms=clocks["snapshot"],
    ready_ms=built + clocks["snapshot"],
    full_ms=built + clocks["restore"],
  )


def calculate(measures):
  stats = {}
  selected = [m for m in measures if m["label"]]
  for method, channel in (("existing", "full"), ("revised", "full"), ("revised", "ready")):
    values = [m[method][channel + "_ms"] + m["copy_ms"] for m in selected]
    stats[method + "_" + channel] = dict(
      median_ms=median(values), total_ms=sum(values), min_ms=min(values), max_ms=max(values)
    )
  for channel in ("full", "ready"):
    ratios = [
      (m["existing"]["full_ms"] + m["copy_ms"]) / (m["revised"][channel + "_ms"] + m["copy_ms"]) for m in selected
    ]
    stats[channel] = dict(
      paired_median=median(ratios),
      faster=sum(q > 1 for q in ratios),
      count=len(ratios),
      overall=stats["existing_full"]["total_ms"] / stats["revised_" + channel]["total_ms"],
    )
  stats["items"] = dict(Counter(m["status"] for m in selected))
  stats["reuse"] = dict(
    retained=sum((m["revised"]["work"] or {}).get("retained", 0) for m in selected),
    classes=sum(m["revised"]["classes"] for m in selected),
  )
  return stats


def measure(work, key, stamp):
  validate(work, stamp)
  driver, places, order, _ = ref.seal(work, key, PANELS)
  old = load(work / "old" / (key + ".json"))
  rows = []
  earlier = None
  previous = None
  with TemporaryDirectory(dir=work) as tmp:
    space = Path(tmp)
    raw = ref.setup(space, places, order)
    sequence = ([None] if len(places) > len(order) else []) + order
    for i, (label, target) in enumerate(zip(sequence, old["rows"], strict=True)):
      start = perf_counter()
      if label:
        shutil.copytree(places[label], raw / label)
      copying = delta.timer(start)
      std = space / ("std-" + str(i))
      package = space / (str(i) + ".zip")
      out = space / ("pub-" + str(i))
      reverse = (i + list(ref.PINS).index(key)) % 2 == 1
      if not reverse:
        original = ref.baseline(driver, raw, std, earlier)
      variant = publish(driver, raw, package, out, previous, i % 4 in (1, 2))
      if reverse:
        original = ref.baseline(driver, raw, std, earlier)
      check(
        target["label"] == label
        and all(target[n] == original[n] == variant[n] for n in ("receipt", "classes", "counts", "tasks", "cached")),
        "Release differs from original",
      )
      previous = package, variant["archive"]
      earlier = std, original["receipt"]
      rows.append(
        dict(
          label=label,
          status=target["status"],
          copy_ms=copying,
          first="revised" if reverse else "existing",
          snapshot_first=i % 4 not in (1, 2),
          existing=original,
          revised=variant,
        )
      )
      print(
        key,
        i,
        original["classes"],
        *[round(m) for m in (original["full_ms"], variant["full_ms"], variant["ready_ms"])],
        flush=True,
      )
    check(previous and earlier and old["cold"]["receipt"] == earlier[1], "No cold equivalence")
    folder = work / "delivery" / key
    folder.mkdir(exist_ok=True, parents=True)
    done = folder / "archive.zip"
    check(not done.exists(), "Fresh destination required")
    validate(work, stamp)
    ref.seal(work, key, PANELS)
    shutil.copyfile(previous[0], done)
    check(file_sha(done) == previous[1], "Bound artifact changed")
  result = calculate(rows)
  doc = dict(
    format="texsys.cost.comparison/1",
    key=key,
    stamp=stamp,
    panels=PANELS,
    original=preserved(work, key),
    cold=old["cold"]["receipt"],
    summary=result,
    measurements=rows,
    human_seconds=None,
  )
  print(save(work / "cost" / (key + ".json"), doc), result["full"], result["ready"], flush=True)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("job", choices=["freeze", *ref.PINS])
  p.add_argument("--pin")
  a = p.parse_args()
  home = a.home.resolve()
  if a.job == "freeze":
    print(save(home / "method.json", lock(home)))
  else:
    measure(home, a.job, a.pin)
