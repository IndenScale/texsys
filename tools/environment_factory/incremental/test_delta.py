"""Immutable publication, re-selection, untrusted members and complete export against the existing compiler."""

from __future__ import annotations
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile
import os
import sys

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import delta  # noqa:E402
from domains import load  # noqa:E402
from delta import domains, grouped, raw, fingerprint, file_sha, transport  # noqa:E402
from texsys.environments.contracts import Outside  # noqa:E402


class Material:
  """A minimal decoder to exercise the real, unchanged corridor and Harbor engines."""

  def __getattr__(self, attr):
    return getattr(domains.corridor, attr)

  def dependencies(self):
    return dict(test=file_sha(Path(__file__)), base=domains.corridor.dependencies())

  def extract_set(self, docs):
    if len(docs) != 1:
      raise Outside("single input")
    text = docs[0].read(40).decode()
    if text == "unavailable":
      raise Outside("no shape")
    if text == "error":
      raise RuntimeError("test exception")
    q = int(text)
    observed = dict(
      scale=dict(units=2, nodes=32, gpus=256, leaves=8, spines=4), populations=[["node_leaf", q], ["leaf_spine", q]]
    )
    audit = dict(counts=observed, seal=docs[0].seal)
    return audit, [("item", dict(facts=observed, binding=fingerprint(audit)))]


@pytest.fixture
def sample(tmp_path):
  driver = Material()
  zone = domains.Domain("cable", driver, fingerprint(raw.freeze(driver)))
  src = tmp_path / "raw"

  def material(name, value):
    path = src / name / "set"
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(value)
    return path

  def build(key, previous=None):
    archive = tmp_path / (key + ".zip")
    item = delta.create(zone, src, archive, previous)
    opened, _ = delta.verify(zone, src, archive, item["archive"])
    pub = tmp_path / (key + "-published")
    received, notice = delta.verify(zone, src, archive, item["archive"], destination=pub)
    legacy = tmp_path / (key + "-standard")
    cold = grouped.build(driver, src, legacy, zone.pin)
    assert cold["content"] == received == opened == item["content"]
    assert notice == load(legacy / "projection/report.json")
    zone.verify(src, pub, received)
    return SimpleNamespace(info=item, root=pub, pin=received, reuse=(archive, item["archive"]))

  return SimpleNamespace(zone=zone, src=src, add=material, build=build)


def test_promote_remove_and_recompile(sample, tmp_path):
  a = sample.add("a", "256")
  b = sample.add("b", "256")
  c = sample.add("c", "128")
  first = sample.build("first")
  assert first.info["classes"] == 2 and first.info["tasks"] == 3
  manifest = load(first.root / "projection/report.json")["sources"]
  report = load(first.root / "batch/release/report.json")
  chosen = next(
    n
    for n in ("a", "b")
    if (lambda task: report["tasks"][task]["representative"] == task)(manifest[grouped.name(n)]["objects"][0]["task"])
  )
  (sample.src / chosen).rename(tmp_path / "removed")
  second = sample.build("second", first.reuse)
  assert second.info["classes"] == 2 and second.info["work"]["minted"] == 1 and second.info["work"]["retained"] == 1
  (tmp_path / "removed").rename(sample.src / chosen)
  third = sample.build("third", second.reuse)
  assert third.pin == first.pin and third.info["cached"] == 2
  c.write_text("256")
  fourth = sample.build("fourth", third.reuse)
  assert fourth.pin != third.pin and fourth.info["classes"] == 1 and fourth.info["cached"] == 2
  for f in (a, b, c):
    f.write_text("unavailable")
  fifth = sample.build("fifth", fourth.reuse)
  assert fifth.info["classes"] == 0 and not (fifth.root / "batch").exists()
  a.write_text("128")
  sixth = sample.build("sixth", fifth.reuse)
  assert sixth.info["classes"] == 1 and sixth.info["cached"] == 2
  unchanged = sample.build("unchanged", sixth.reuse)
  assert (
    unchanged.info["work"]["retained"] == 1 and unchanged.info["work"]["minted"] == 0 and unchanged.pin == sixth.pin
  )


def test_tampered_cache_inputs_and_deliverables(sample, tmp_path):
  doc = sample.add("m", "64")
  a = sample.build("initial")
  archive, stamp = a.reuse
  with pytest.raises(ValueError):
    delta.verify(sample.zone, sample.src, archive, "sha256:" + "0" * 64)
  doc.write_text("65")
  with pytest.raises(ValueError):
    delta.verify(sample.zone, sample.src, archive, stamp)
  doc.write_text("64")
  binary = next((a.root / "batch/release/harbor").glob("**/test.sh"))
  binary.chmod(0o644)
  with pytest.raises(ValueError):
    sample.zone.verify(sample.src, a.root, a.pin)
  link = tmp_path / "sym"
  link.symlink_to(archive)
  with pytest.raises(ValueError):
    delta.verify(sample.zone, sample.src, link, stamp)
  link.unlink()
  os.link(archive, link)
  with pytest.raises(ValueError):
    delta.verify(sample.zone, sample.src, link, stamp)
  link.unlink()
  with ZipFile(archive, "a") as f:
    f.writestr("../../esc", "not executable")
  with pytest.raises(ValueError):
    delta.verify(sample.zone, sample.src, archive, stamp)
  with pytest.raises(ValueError):
    delta.verify(sample.zone, sample.src, archive, file_sha(archive), destination=tmp_path / "tainted")
  with pytest.raises(ValueError):
    delta.create(sample.zone, sample.src, tmp_path / "reused.zip", a.reuse)
  assert not (tmp_path / "tainted").exists() and not (tmp_path / "reused.zip").exists()


@pytest.mark.parametrize(
  "entry", ["/a", "a/..", "a/../b", "a", "", "a/./b", "foo\\bar", "a//b", "a:b", "batch/\x00x", "projection/../bad"]
)
def test_portable_names(entry):
  tree = transport.Tree()
  with pytest.raises(ValueError):
    tree.file(entry, b"sample")
    tree.validate()


def test_abort_keeps_prior(sample, tmp_path):
  doc = sample.add("m", "unavailable")
  a = sample.build("previous")
  doc.write_text("error")
  with pytest.raises(ValueError, match="Failed evaluation"):
    delta.create(sample.zone, sample.src, tmp_path / "invalid.zip", a.reuse)
  assert not (tmp_path / "invalid.zip").exists()
  doc.write_text("unavailable")
  assert delta.verify(sample.zone, sample.src, *a.reuse)[0] == a.pin
  with pytest.raises(ValueError):
    delta.verify(sample.zone, sample.src, *a.reuse, destination=sample.src / "export")
