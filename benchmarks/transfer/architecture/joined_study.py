"""Repeat two-catalog arbitration over full publications, preserving all prior failures and all receipts."""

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
import model_books as model  # noqa:E402
from model_books import sourcebook as prior, read, file_sha, save, check, c  # noqa:E402
from reconcile_counts import Joined, ft  # noqa:E402

VERSION = "sha256:a662fbbcadf163e68020cf88f4710e937de4b1ab265813fd62e16f00b1880af0"
PUBLISHED = {
  "dev": "sha256:ac34d6b90f84aded92069dd4f2d81134c64ce30e7497a40334f649e5928490ac",
  "first": "sha256:81d3d14b2bbd5dc9f9ad499d4373fcb1dd4d8b3402dabeb59c37a033634bceb0",
}
PRIOR = {
  "dev": "sha256:d61dca74ead698cc0d263d5e313f9ef0157098d8e5edcb56be3a6bfea4cbe7dd",
  "first": "sha256:347a347581eb8eb7b27013122d9f1aba09e847c0fae22b9aa72980bdfa8ce3f5",
}


def registration(home):
  prespec = prior.valid(home, model.POLICY)
  for phase in prior.SPLITS:
    driver = Joined(c, home, phase)
    check(ft.fingerprint(ft.source_batch.freeze(driver)) == VERSION, "Unbound intake")
    if phase in PUBLISHED:
      ft.grouped.trusted(driver, home / "raw" / phase, home / ("reconciled-" + phase), PUBLISHED[phase])
  paths = [
    Path(model.__file__),
    Path(__file__),
    HERE / "reconciliation.md",
    HERE / "caption_view.mjs",
    HERE / "replay_books.py",
    prior.FACTORY / "test_reconcile_counts.py",
  ]
  return dict(
    format="texsys.architecture.review/2",
    engine=VERSION,
    old=model.POLICY,
    previous=PRIOR,
    supersedes="sha256:55f3e9d6d89e05bfd83e13b4ef792acc8635217bc50a0138038e9027ce8c15a9",
    opened=PUBLISHED,
    assets={str(p.relative_to(prior.ROOT)): file_sha(p) for p in paths},
    controls=prespec["model"],
    common=prespec["baseline"],
  )


def valid(home, pin):
  rec = home / "joint.json"
  check(pin and file_sha(rec) == pin and registration(home) == read(rec), "Protocol changed")
  return read(rec)


def locate(home, phase):
  return home / ("reconciled-" + phase)


def collect(home, phase, original):
  check(original and PRIOR.get(phase, original) == original, "Missing comparison")
  initial = prior.reopen(home, phase, model.POLICY, original)
  root = locate(home, phase)
  driver = Joined(c, home, phase)
  stamp = read(root / "receipt.json")
  check(stamp["content"] == PUBLISHED.get(phase, stamp["content"]), "Initial study changed")
  ft.grouped.trusted(driver, home / "raw" / phase, root, stamp["content"])
  manifest = read(root / "projection/report.json")
  time = read(root / "timing.json")
  batch = root / "batch"
  issued = read(batch / "release/report.json") if batch.exists() else dict(tasks={}, subjects={})
  solve = read(batch / "timing.json") if batch.exists() else {}
  totals = Counter()
  books = {}
  for key, base in initial["groups"].items():
    info = books[key] = dict(
      wanted=base["wanted"],
      available=base["available"],
      prior=base["status"],
      status="indeterminate",
      reason="unreceived",
      claims={},
    )
    if not base["available"]:
      continue
    name = ft.grouped.name(key)
    record = manifest["sources"][name]
    check(record["status"] != "error", "Operational error")
    info.update(status=record["status"], reason=record["blocker"], ms=time["sources"][name]["ms"])
    data = read(root / "projection/sources" / (ft.source_batch.key(name) + ".json")).get("audit")
    if data is None:
      check(not record["objects"], "Lost evidence")
      continue
    check(data["book"] == key and len(data["files"]) == base["available"], "Book mismatch")
    info.update(evidence=ft.fingerprint(data), blocked=data["blocked"], arbitration=data["reconciliation"])
    totals.update(data["blocked"])
    for unit in record["objects"]:
      subject = unit["subject"]
      verdict = issued["subjects"][subject]
      facts = data["claims"][unit["member"]]
      check(
        ft.fingerprint(facts["facts"]) == verdict["observation"] and verdict["admission"] == unit["admission"],
        "Unbound observation",
      )
      claim = info["claims"][unit["member"]] = dict(
        **facts,
        subject=subject,
        status=unit["admission"],
        stage=verdict["stage"],
        blocker=verdict.get("blocker"),
        ms=solve["measurements"][subject],
      )
      if unit["task"]:
        t = issued["tasks"][unit["task"]]
        check(t["source"] == subject and t["contract"] == verdict["contract"], "Solution drift")
        claim.update(
          task=unit["task"],
          representative=t["representative"],
          form=t["form"],
          metrics=verdict["metrics"],
          controls=verdict["controls"],
        )
    old = {ft.fingerprint(v["facts"]): v for v in base["claims"].values() if "task" in v}
    new = {ft.fingerprint(v["facts"]): v for v in info["claims"].values() if "task" in v}
    for k in old.keys() & new.keys():
      check(old[k]["form"] == new[k]["form"] and old[k]["metrics"] == new[k]["metrics"], "Changed physical evaluation")
    info.update(
      retained=len(old.keys() & new.keys()),
      lost=sorted(old.keys() - new.keys()),
      gained=sorted(new.keys() - old.keys()),
    )
  claims = [v for book in books.values() for v in book["claims"].values()]
  tasks = [v for v in claims if "task" in v]
  reps = [v for v in tasks if v["representative"] == v["task"]]
  check(
    len(tasks) == manifest["tasks"] and len(reps) == manifest["classes"] and len(claims) == manifest["projections"],
    "Unknown counts",
  )
  summary = dict(
    registered=len(books),
    available=sum(r["wanted"] == r["available"] for r in books.values()),
    files=sum(r["available"] for r in books.values()),
    prior=initial["summary"]["issued"],
    facts=sum(bool(r["claims"]) for r in books.values()),
    issued=sum(r["status"] == "pass" for r in books.values()),
    failures=dict(Counter(r["reason"] for r in books.values() if r["status"] != "pass")),
    charts=dict(totals),
    claims=len(claims),
    tasks=len(tasks),
    classes=len(reps),
    reuse=len(tasks),
    dedicated_admitted=0,
    controls=sum(r["controls"] for r in tasks),
    recalculation={
      k: sum(v["metrics"]["ablations"][k]["rejected"] for v in reps)
      for k in ("area_only", "mass_only", "nominal", "normal_only")
    },
    product_release=False,
  )
  return dict(
    phase=phase,
    engine=VERSION,
    original=original,
    groups=books,
    summary=summary,
    ms=time["total_ms"],
    pack_ms=solve.get("harbor_ms"),
    receipt=stamp["content"],
    seal=file_sha(root / "receipt.json"),
    human_seconds=None,
  )


def record(home, phase, pin, original):
  valid(home, pin)
  raw = home / "raw" / phase
  driver = Joined(c, home, phase)
  out = locate(home, phase)
  if not out.exists():
    ft.grouped.build(driver, raw, out, VERSION)
  outcome = collect(home, phase, original)
  with TemporaryDirectory(dir=home) as tmp:
    trial = ft.grouped.build(driver, raw, Path(tmp) / "cold", VERSION)
    check(trial["content"] == outcome["receipt"] and outcome == collect(home, phase, original), "Cold replay changed")
  info = dict(format="texsys.architecture.joint/2", protocol=pin, cold=True, **outcome)
  print(save(home / ("joint-" + phase + ".json"), info), outcome["summary"], flush=True)


def reopen(home, phase, pin, stamp):
  reg = valid(home, pin)
  source = home / ("joint-" + phase + ".json")
  check(stamp and file_sha(source) == stamp, "Changed study")
  info = read(source)
  check(
    info
    == dict(format="texsys.architecture.joint/2", protocol=pin, cold=True, **collect(home, phase, info["original"])),
    "Invalid joint record",
  )
  return info, reg


def cost(home, phase, pin, stamp):
  study, _ = reopen(home, phase, pin, stamp)
  driver = Joined(c, home, phase)
  entries = []
  previous = None
  with TemporaryDirectory(dir=home) as tmp:
    workspace = Path(tmp)
    src = workspace / "raw"
    for key in sorted(study["groups"], key=ft.fingerprint):
      if not study["groups"][key]["available"]:
        continue
      start = perf_counter()
      shutil.copytree(home / "raw" / phase / key, src / key)
      dest = workspace / key
      result = ft.grouped.build(driver, src, dest, VERSION, previous)
      t = read(dest / "timing.json")
      name = ft.grouped.name(key)
      adm = read(dest / "projection/report.json")["sources"][name]["status"]
      check(result["cached"] == len(entries) and adm == study["groups"][key]["status"], "Bad prefix")
      previous = (dest, result["content"])
      entries.append(
        dict(
          book=key,
          reused=result["cached"],
          admission=adm,
          total_ms=1000 * (perf_counter() - start),
          projection_ms=t["sources"][name]["ms"],
          build_ms=t["total_ms"],
          receipt=result["content"],
        )
      )
    check(previous and previous[1] == study["receipt"], "Insertion did not equal full rebuild")
  info = dict(parent=stamp, rows=entries, median_ms=median(r["total_ms"] for r in entries), human_seconds=None)
  print(save(home / ("joint-cost-" + phase + ".json"), info), info["median_ms"], flush=True)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("operation", choices=["enroll", "study", "marginal"])
  p.add_argument("--phase", choices=prior.SPLITS)
  p.add_argument("--policy")
  p.add_argument("--source")
  a = p.parse_args()
  home = a.home.resolve()
  if a.operation == "enroll":
    print(save(home / "joint.json", registration(home)))
  elif a.operation == "study":
    record(home, a.phase, a.policy, a.source)
  else:
    cost(home, a.phase, a.policy, a.source)
