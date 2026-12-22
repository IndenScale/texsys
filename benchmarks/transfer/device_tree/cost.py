"""Recompile every new target, add the whole directory and compare two reissued full task collections."""

from argparse import ArgumentParser
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
import sys
import shutil
from statistics import median

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import run_assembly as ar  # noqa:E402
from run_assembly import cb, check, file_sha, fingerprint, raw  # noqa:E402

from incremental import measure as compare  # noqa:E402
from incremental.measure import delta  # noqa:E402

POLICY = "sha256:c2a0dd419c4cf19685258f7a83f6704dda1ef47deed71d8a7125a57b5dba4c2f"


def single(home, record, group):
  started = perf_counter()
  entries = {}
  for token, metadata in record["entries"].items():
    if group == metadata["group"]:
      v, ms = cb.invoke(home.parent / "corpus/zmk", metadata["target"])
      check(fingerprint(v) == metadata["content"], "Native retry differs")
      entries[token] = ms
  return dict(native_ms=delta.timer(started), targets=entries)


def collect(home, phase, ref):
  ar.registration(home, POLICY)
  driver, study, folder = ar.recover(home, phase, "wiring", ref)
  check(cb.snapshot(home, live=True) == driver.engine, "Wrong native environment")
  cb.ledger.roster.materialize(home.parent / "corpus/zmk.tgz", home.parent / "corpus/zmk", cb.ledger.REV)
  compiled = ar.read(home / (phase + "-compiled") / "receipt.json")
  origin = ar.source(home, phase)
  domain = delta.domains.Domain("wiring", driver, fingerprint(raw.freeze(driver)))
  order = sorted(driver.plan, key=lambda k: fingerprint(["device-cost-29", k]))
  selected = order[: min(12, len(order) - 1)]
  rows = []
  with TemporaryDirectory(dir=home) as temp:
    base = Path(temp)
    corpus = compare.ref.setup(base, {k: origin / k for k in order}, selected)
    normal = incremental = None
    for i, k in enumerate([None, *selected]):
      item = base / str(i)
      item.mkdir()
      if k is not None:
        t = perf_counter()
        shutil.copytree(origin / k, corpus / k)
        overhead = delta.timer(t)
        compilation = single(home, compiled, k)
      else:
        overhead = 0
        compilation = dict(native_ms=0, targets={})
      path = item / "regular"
      pack = item / "receipt.zip"
      if i % 2 == 0:
        earlier = compare.ref.baseline(domain, corpus, path, normal)
      recent = compare.publish(domain, corpus, pack, item / "rehydrated", incremental, i % 4 in (0, 3))
      if i % 2:
        earlier = compare.ref.baseline(domain, corpus, path, normal)
      check(
        all(earlier[field] == recent[field] for field in ("receipt", "classes", "counts", "tasks", "cached")),
        "Different insertion results",
      )
      if k:
        check(earlier["cached"] == len(list(corpus.iterdir())) - 1, "Inputs unnecessarily recompiled")
        status = study["projections"]["sources"][ar.groups.name(k)]["status"]
      else:
        status = None
      normal = path, earlier["receipt"]
      incremental = pack, recent["archive"]
      rows.append(dict(input=k, copy_ms=overhead, **compilation, existing=earlier, revised=recent, status=status))
      print(phase, i, k, status, round(compilation["native_ms"]), flush=True)
    check(normal[1] == study["content"] and domain.check(origin) == domain.check(corpus), "Final collection changed")
  ar.groups.trusted(driver, origin, folder, study["content"])
  check(cb.snapshot(home, live=True) == driver.engine, "Native image changed")
  fields = {}
  for key in ["existing", "revised"]:
    values = [r["copy_ms"] + r["native_ms"] + r[key]["full_ms"] for r in rows[1:]]
    fields[key] = dict(median_ms=median(values), total_ms=sum(values))
  deps = {
    p.relative_to(ar.lib.ROOT).as_posix(): file_sha(p)
    for p in (Path(__file__), Path(compare.__file__), Path(compare.ref.__file__))
  }
  return dict(
    format="texsys.device.insert/1",
    phase=phase,
    policy=POLICY,
    review=ref,
    rows=rows,
    schema=delta.implementation(),
    scripts=deps,
    manual_seconds=None,
    stats=fields,
  )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("phase", choices=cb.STAGES)
  p.add_argument("input")
  a = p.parse_args()
  home = a.home.resolve()
  report = collect(home, a.phase, a.input)
  print(ar.sign(home / ("cost-" + a.phase + ".json"), report), report["stats"])
