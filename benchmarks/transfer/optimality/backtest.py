"""Apply the same quality compiler to every pre-existing eligible contract, without using historic scores as answers."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
import json
from pathlib import Path
import sys
from time import perf_counter
import zipfile

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "mixed"), str(HERE.parents[2] / "tools/environment_factory/optimality")]
import history  # noqa:E402
from history import st  # noqa:E402
import enrich  # noqa:E402


def originals(base):
  catalog = base / "catalog.json"
  st.check(st.file_sha(catalog) == history.REFERENCE["packets2"], "Catalogue changed")
  for name, t in st.read(catalog)["tasks"].items():
    path = base / "tasks" / (name + ".zip")
    st.check(st.file_sha(path) == t["archive"], "Document changed")
    with zipfile.ZipFile(path) as z:
      profile = json.loads(z.read("contract.json"))
      design = json.loads(z.read("design.json"))
    st.check(profile["digest"] == t["contract"], "Contract split")
    yield name, profile, design


def inputs(release):
  tasks = st.read(release / "tasks.json")["items"]
  for k, v in sorted(tasks.items()):
    path = release / "compiled" / k
    profile = st.read(path / "contract.json")
    st.check(v["contract"] == profile["digest"], "Intake contract changed")
    yield k, profile, st.read(path / "reference.json")


def inventory(src):
  for k, v in st.read(src / "catalog.json")["tasks"].items():
    job = st.read(src / "parts" / v["scope"] / "jobs" / (k + ".json"))
    st.check(job[0] == k and job[1]["digest"] == v["contract"], "Wrong input")
    yield k, job[1], job[3]


def analyze(records):
  selected = {}
  outside = Counter()
  for key, profile, ref in records:
    family = profile["recipe"]["family"]
    if family not in enrich.attainment.SUPPORTED:
      outside[family] += 1
      continue
    v, cert = enrich.compile_quality(profile, ref)
    if cert is not None:
      st.check(enrich.attainment.recover(profile, cert) == cert, "Certificate altered")
    selected[key] = v
  return dict(skipped=dict(outside), counts=enrich.summary(selected.values()), trials=selected)


def regression(home, tag):
  study = home / tag
  study.mkdir()
  start = perf_counter()
  signature = enrich.version()
  cases = {}
  checks = {}
  durations = {}
  for name, seal in history.REFERENCE.items():
    if not name.startswith(("intake7/", "physical8/", "packets2")):
      continue
    src = home.parent / name
    if name == "packets2":
      records = originals(src)
    else:
      st.check(st.lib.dossier.pipeline.identity(src / "release") == seal, "Release changed")
      records = (inputs if name.startswith("intake7/") else inventory)(src / "release")
    before = perf_counter()
    report = analyze(records)
    durations[name] = round(1000 * (perf_counter() - before), 3)
    for k, v in report["trials"].items():
      cases[name + "/" + k] = v
    path = study / (name.replace("/", "-") + ".json")
    checks[name] = dict(
      content=seal, summary=report["counts"], excluded=report["skipped"], path=path.name, receipt=st.save(path, report)
    )
    c = report["counts"]
    print(name, c["certified"], c["contracts"], c["improved"], durations[name], flush=True)
  st.check(signature == enrich.version(), "Toolchain changed")
  out = dict(
    format="texsys.optimality.regression/1",
    compiler=signature,
    method=st.file_sha(Path(__file__)),
    index=st.file_sha(HERE.parent / "mixed/history.py"),
    runs=checks,
    counts=enrich.summary(cases.values()),
    unique=len({v["contract"] for v in cases.values()}),
    missing={k: v["reason"] for k, v in cases.items() if v["admission"] != "pass"},
  )
  pin = st.save(home / (tag + ".json"), out)
  st.save(
    study / "cost.json",
    dict(reference=pin, total_ms=round((perf_counter() - start) * 1000, 4), part_ms=durations, human_seconds=None),
  )
  print(pin, out["counts"], out["unique"])


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("tag")
  a = p.parse_args()
  regression(a.home.resolve(), a.tag)
