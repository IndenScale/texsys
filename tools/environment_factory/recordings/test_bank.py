"""Positive, negative, timing, identity and adversarial packaging controls for raw collections."""

from __future__ import annotations
from pathlib import Path
from datetime import datetime, timedelta
from io import BytesIO
import sys
import gzip
import tarfile
import zipfile

import openpyxl
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bank  # noqa: E402
import containers  # noqa: E402
import meters  # noqa: E402
import cadence  # noqa: E402
import source_batch as batch  # noqa: E402
from record_paths import periodic, local, Outside  # noqa: E402

ZERO = datetime(2025, 1, 1)


def text(n=24, dt=900, cut=False):
  return (
    "Time,Active power (W),Case_ID\n"
    + "".join(
      f"{ZERO + timedelta(seconds=dt * i)},{135 + (i % 3)},{'A' if i < n // 2 or not cut else 'B'}\n" for i in range(n)
    )
  ).encode()


def book(path, split):
  doc = openpyxl.Workbook()
  sheet = doc.active
  sheet.append(["Time", "Active power (W)", "Case_ID"])
  for i in range(24):
    sheet.append([ZERO + timedelta(seconds=i * 900), 100, "A" if i < 12 or not split else "B"])
  doc.save(path)


def extract(path):
  return bank.extract(path, dict(seal=local.file_sha(path)))


def test_workbook_and_text_separate_measurements(tmp_path):
  xlsx = tmp_path / "instrument.xlsx"
  csv = tmp_path / "anything"
  book(xlsx, True)
  csv.write_bytes(text(cut=True))
  old, _ = periodic.observe(xlsx.read_bytes())
  assert len(old["scenarios"]) == 1
  for p in (xlsx, csv):
    report, packets = extract(p)
    assert not packets and report["blocker"] == "incomplete_measurements"
  book(xlsx, False)
  csv.write_bytes(text())
  for p in (xlsx, csv):
    assert len(extract(p)[1]) == 1


def test_readers_agree_on_units_limits_and_holds(tmp_path):
  f = tmp_path / "hours"
  f.write_bytes(text(6, 3600))
  x = meters.read_csv(f)[0]
  waves, rows, stats = cadence.raster(x)
  assert rows == [0] and waves.tolist() == [np.repeat(x.values, 4).tolist()]
  assert stats["rule"] == "constant_hold" and stats["added_j"] == 0
  f.write_bytes(text(6, 3600).replace(b"(W)", b"(Wh)"))
  assert not extract(f)[1]
  f.write_bytes(text(6, 3600).replace(b"Active power (W)", b"Output power (W)"))
  assert not extract(f)[1]
  f.write_bytes(text(6, 3600).replace(b",135,", b",-135,"))
  assert not extract(f)[1]


def test_peak_holds_are_conservative_and_gaps_are_blockers(tmp_path):
  f = tmp_path / "trace"
  f.write_bytes(text(21600, 1))
  sensor = meters.read_csv(f)[0]
  load, rows, info = cadence.raster(sensor)
  assert info["rule"] == "minute_maximum" and info["added_j"] == 21600 and info["clock_s"] == 1
  assert list(load[0]) == [137] * 360 and rows == [0]
  x = sensor.seconds
  x[1000] = x[1001]
  with pytest.raises(Outside):
    cadence.raster(sensor)
  x[1000] -= 1
  sensor.values[7543] = 0
  with pytest.raises(Outside):
    cadence.raster(sensor)


def test_limited_compression_containers(tmp_path):
  raw = text()
  for suffix in (".gz", ".zip", ".tar", ".tar.xz"):
    f = tmp_path / ("trial" + suffix)
    if suffix == ".gz":
      f.write_bytes(gzip.compress(raw))
    elif suffix == ".zip":
      with zipfile.ZipFile(f, "x") as z:
        z.writestr("meter.csv", raw)
        z.writestr("analysis.py", b"raise SystemExit(2)")
    else:
      with tarfile.open(f, "w:xz" if suffix.endswith(".xz") else "w") as arch:
        info = tarfile.TarInfo("meter.csv")
        info.size = len(raw)
        arch.addfile(info, BytesIO(raw))
    audit, records = extract(f)
    assert len(records) == 1 and audit["objects"] == 1


def test_unsafe_or_ambiguous_members(tmp_path, monkeypatch):
  f = tmp_path / "folder.zip"
  for name in ("../a", "/clock", "logs\\x", "T:/foo", "a/../b", "a/./b", "same"):
    with zipfile.ZipFile(f, "w") as z:
      z.writestr("Same", text())
      z.writestr(name, text())
    with pytest.raises(Outside):
      extract(f)
  with tarfile.open(f, "w") as t:
    item = tarfile.TarInfo("bad")
    item.type = tarfile.SYMTYPE
    item.linkname = "elsewhere"
    t.addfile(item)
  with pytest.raises(Outside):
    extract(f)
  monkeypatch.setattr(containers, "TOTAL", 32)
  f.write_bytes(gzip.compress(text()))
  with pytest.raises(Outside):
    extract(f)


def test_project_replay_identities(tmp_path):
  src = tmp_path / "data"
  src.mkdir()
  raw = src / "envelope.gz"
  raw.write_bytes(gzip.compress(text()))
  (src / "static").write_bytes(b"total power 300")
  first = tmp_path / "result"
  data = batch.build(bank, src, first)
  pin = data["content"]
  assert data["decisions"] == {"pass": 1, "indeterminate": 1}
  files = local.load(first / "projection/report.json")["sources"]
  obj = files[raw.name]["objects"][0]
  item = local.load(first / "batch/release/parts" / obj["subject"] / "packet.json")
  dest = tmp_path / "proposed.json"
  local.write(dest, item["choices"]["reference"])
  assert batch.score(bank, src, first, pin, obj["task"], dest)["status"] == "pass"
  with pytest.raises(ValueError):
    batch.trusted(bank, first, "untrusted", src)
  raw.write_bytes(gzip.compress(text().replace(b"135", b"844")))
  with pytest.raises(ValueError):
    batch.score(bank, src, first, pin, obj["task"], dest)
  update = batch.build(bank, src, tmp_path / "revision", reuse=(first, pin))
  assert update["cached"] == 1 and update["content"] != pin
  assert batch.build(bank, src, tmp_path / "cold")["content"] == update["content"]
  (first / "projection/data" / obj["file"]).write_text("{}")
  with pytest.raises(ValueError):
    batch.trusted(bank, first, pin)


def test_no_observation_is_a_recorded_outcome(tmp_path):
  src = tmp_path / "input"
  src.mkdir()
  (src / "raster").write_bytes(b"unknown")
  (src / "meter").write_bytes(text(cut=True))
  out = tmp_path / "out"
  result = batch.build(bank, src, out)
  assert result["classes"] == 0 and result["decisions"] == {"indeterminate": 2}
  assert not (out / "batch").exists()
  batch.trusted(bank, out, result["content"], src)
