"""Reusable signed release, input-to-contract joins and independent replay for scoped observations."""

from __future__ import annotations
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import traced  # noqa:E402
from traced import check, lib, fingerprint, file_sha  # noqa:E402


def read(path):
  return lib.load(path, max_bytes=128 * 1024**2)


def seal(path, result):
  if not path.exists():
    lib.write(path, result)
  check(fingerprint(read(path)) == fingerprint(result), "Overwriting a registered receipt")
  return file_sha(path)


class Group:
  def __init__(self, study, items, root, method=None):
    self.study = study
    self.items = items
    self.home = root
    self.src = self.home / "materials"
    self.result = self.home / "batch"
    self.driver = traced.Driver(study, traced.approvals(items))
    self.engine = traced.policy(self.driver)
    check(method is None or method == self.engine, "Changed evaluator")
    self.index = traced.stage(self.items, self.src) if items else {}
    self.selection = fingerprint({k: lib.digest(v) for k, v in self.items.items()})

  def reopen(self, pin):
    root = self.driver.trusted(self.result, pin)
    check(lib.batches.discover(self.src)[1] == read(root / "inputs.json"), "Changed input observations")
    return root

  def assemble(self, replay=True):
    if not self.items:
      return dict(
        engine=self.engine,
        selection=self.selection,
        summary=dict(materials=0, records=0, classes=0),
        entries={},
        release=None,
      )
    if not self.result.exists():
      self.driver.build(self.src, self.result, self.engine)
    pin = read(self.result / "receipt.json")["content"]
    release = self.reopen(pin)
    r = read(release / "report.json")
    idx = read(release / "inputs.json")["entries"]
    stats = read(release / "summary.json")
    entries = {}
    for mid, key in self.index.items():
      name = idx[mid]["subject"]
      row = r["subjects"][name]
      check(row["source"]["primary"] == lib.digest(self.items[key]), "Broken material lineage")
      named = {
        k: row[k]
        for k in ("stage", "admission", "observation", "blocker", "contract", "task", "form", "controls", "metrics")
        if k in row
      }
      entries[key] = dict(subject=name, **named)
    check(
      len(entries) == stats["materials"] == len(r["subjects"])
      and set(v["task"] for v in entries.values() if "task" in v) == r["tasks"].keys(),
      "Cohort drift",
    )
    if replay:
      # Subprocess-free rebuild also exercises release membership and the verifier input closure.
      with TemporaryDirectory(dir=self.home) as tmp:
        src = Path(tmp) / "fresh"
        check(traced.stage(dict(reversed(list(self.items.items()))), src) == self.index, "Input-order dependency")
        rerun = self.driver.build(src, Path(tmp) / "replay", self.engine)
        check(rerun["content"] == pin, "Non-reproducible release")
      seal(self.home / "clock.json", dict(timing=read(self.result / "timing.json"), release=pin))
    return dict(engine=self.engine, selection=self.selection, summary=stats, entries=entries, release=pin)

  def restored(self, stamp):
    current = self.assemble(False)
    check(
      fingerprint(current) == fingerprint(stamp) and not current["summary"].get("admission", {}).get("error"),
      "Unverified material or compiler error",
    )
    return self.reopen(stamp["release"]) if self.items else None

  def sample(self, stamp, count, salt):
    root = self.restored(stamp)
    if not root:
      return {}
    reps = {k: t for k, t in read(root / "report.json")["tasks"].items() if t["representative"] == k}
    names = {v["subject"]: k for k, v in stamp["entries"].items()}
    selected = sorted(reps.values(), key=lambda r: fingerprint([salt, r["form"]]))[:count]
    return {names[r["source"]]: self.items[names[r["source"]]] for r in selected}

  def marginal(self, stamp, uid):
    root = self.restored(stamp)
    check(len(self.items) > 1 and uid in self.items, "Missing input")
    with TemporaryDirectory(dir=self.home) as temp:
      tmp = Path(temp)
      # Produce a genuine prior report from the reduced inventory, then time both ways of restoring one source.
      src = tmp / "materials"
      traced.stage({k: v for k, v in self.items.items() if k != uid}, src)
      prior = self.driver.build(src, tmp / "subset", self.engine)
      t = monotonic()
      addition = self.driver.build(self.src, tmp / "reuse", self.engine, (tmp / "subset", prior["content"]))
      elapsed = monotonic() - t
      t = monotonic()
      full = self.driver.build(self.src, tmp / "cold", self.engine)
      cold = monotonic() - t
      check(
        full["content"] == addition["content"] == stamp["release"]
        and prior["content"] != stamp["release"]
        and addition["cached"] == len(self.items) - 1,
        "Partial invalidation or wrong full replay",
      )
      return dict(
        source=uid,
        prior=prior["content"],
        release=stamp["release"],
        cached=addition["cached"],
        add_seconds=round(elapsed, 6),
        cold_seconds=round(cold, 6),
        contract=stamp["entries"][uid].get("contract"),
        scan_all=file_sha(root / "inputs.json"),
      )
