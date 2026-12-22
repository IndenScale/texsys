"""Resolve immutable cohorts using their original source checks. No module name comes from a submission."""

from __future__ import annotations
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
LAB = HERE.parent
ROOT = LAB.parents[1]
FACTORY = ROOT / "tools/environment_factory"
sys.path[:0] = [
  str(p) for p in (HERE, LAB, LAB / "annual", LAB / "device_tree", FACTORY / "incremental", FACTORY / "selection")
]
import domains  # noqa:E402
from domains import grouped, raw, check, fingerprint, file_sha, lib  # noqa:E402
import run_study as annual  # noqa:E402
import module_eval as devices  # noqa:E402
from verified_runs import read, sign  # noqa:E402
import observation  # noqa:E402
import visible_model  # noqa:E402

__all__ = ["check", "fingerprint", "file_sha", "read", "sign", "lib"]
STAGES = ("dev", "first", "second")
COLLECTIONS = ("layouts", "power", "cable", "heat", "native", "repaired")
FOLDERS = ("views21", "channels22", "racks23", "registry28", "tree29", "tree29")


@dataclass(frozen=True)
class Batch:
  area: str
  stage: str
  slice: str
  source: str
  pin: str
  article: str
  report: str

  @property
  def key(self):
    return "/".join((self.area, self.stage, self.slice))

  def bind(self, base):
    base = base.resolve()
    home = base / FOLDERS[COLLECTIONS.index(self.area)]
    reference = LAB / "evidence" / self.source
    check(file_sha(reference) == self.article == file_sha(home / self.report), "Source signature changed")
    if self.area == "layouts":
      verifier = layout(home)
      folder = home / ("indexed-" + self.stage) / self.slice
      verifier.verify(home / "raw" / self.slice, folder, self.pin)
      driver = verifier.driver
    elif self.area == "power":
      top = home / (self.stage + "-observed")
      folder = top / "compiled" / self.slice
      driver = domains.meter
      grouped.trusted(driver, top / "inputs" / self.slice, folder, self.pin)
    elif self.area == "cable":
      folder = home / ("reconciled-" + self.stage)
      driver = domains.Joined(domains.corridor, home, self.stage)
      grouped.trusted(driver, home / "raw" / self.stage, folder, self.pin)
    elif self.area == "heat":
      driver = annual.evaluator(home, self.stage)
      folder = annual.basis(home, self.stage)
      raw.trusted(driver, folder, self.pin, home / "source")
    elif self.area == "native":
      driver, _, folder = devices.original.recover(home, self.stage, self.slice, self.article)
    else:
      check(self.area == "repaired", "Unknown task source")
      driver, release = devices.load_scope(home, self.stage, self.slice, devices.bind(home))
      folder = release.parents[1]
    stamp = read(folder / "receipt.json")
    check(stamp["content"] == self.pin, "Different source batch")
    return driver, (folder / "batch/release" if stamp["body"]["batch"] else None)


@lru_cache(maxsize=1)
def layout(home):
  return domains.dual.Study(home)


def roster(archive):
  def series(v, report, area, stage):
    source = f"transfer-{v}/" + report + ".json"
    path = LAB / "evidence" / source
    article = file_sha(path)
    check(archive[source] == article, "Source differs from the reviewed series")
    d = read(path)

    def one(member, pin):
      return Batch(area, stage, member, source, pin, article, report + ".json")

    if area == "layouts":
      yield from (one(k, r["content"]) for k, r in d["shards"].items())
    elif area == "power":
      for k, r in d["releases"].items():
        if r["groups"]:
          yield one(k, r["content"])
        else:
          check(not r.get("content") and not r.get("seal"), "Missing releases")
    elif area == "cable":
      yield one("cable", d["receipt"])
    elif area == "heat":
      yield one("heat", d["content"])
    else:
      yield one(d["track"], d["content" if area == "native" else "stamp"])

  for s in STAGES:
    yield from series(21, "indexed-" + s + "/study", "layouts", s)
  for s in (*STAGES, "archived"):
    yield from series(22, s + "-observed/compiled/study", "power", s)
  for s in STAGES:
    yield from series(23, "joint-" + s, "cable", s)
    yield from series(28, "run-" + s, "heat", s)
    for k in ("wiring", "fixture"):
      yield from series(29, "study-" + s + "-" + k, "native", s)
      yield from series(29, "west/study-" + s + "-" + k, "repaired", s)


def prompt(driver, packet):
  text = "# " + packet["name"] + "\n\n" + driver.prompt(packet["record"]) + "\n\n" + lib.delivery.CONTRACT
  return observation.view(packet["record"], text, packet["name"])


def read_packets(base, batch):
  driver, release = batch.bind(base)
  if release is None:
    return driver, release, {}
  report = read(release / "report.json")
  scope = read(release / "engine.json")["scope"]
  check(scope == driver.SCOPE and report["format"] == lib.batches.VERSION, "Unsupported release")
  original = report["tasks"]
  seen = set()
  out = {}
  for name, item in original.items():
    code = item["source"]
    packet = read(release / "parts" / code / "packet.json")
    profile = packet["profile"]
    check(
      name == packet["name"]
      and report["subjects"][code]["task"] == name
      and code not in seen
      and item["contract"] == profile["digest"] == packet["record"]["contract"],
      "Different assignment",
    )
    check(lib.qualified.bind(profile["recipe"], profile["source"], driver.kernel) == profile, "Unrecognized evaluator")
    seen.add(code)
    visible = prompt(driver, packet)
    if name == item["representative"]:
      task = release / "harbor/primary/tasks" / name
      check(visible_model.binding(task)[:2] == visible, "Mismatch with issued instruction")
    out[name] = (item, packet, observation.fingerprint(visible))
  check(
    set(original) == {v["task"] for v in report["subjects"].values() if v.get("task")}, "Incomplete subject inventory"
  )
  return driver, release, out
