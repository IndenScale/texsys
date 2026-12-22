"""Faults must not be cured by rehashing an inconsistent set of logs or stripping a display channel."""

from datetime import datetime, timedelta
from hashlib import sha1
from pathlib import Path
import sys
import json
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import channel_capture as c  # noqa:E402

LABEL = "2022-03-10_03-41-02"


def capture():
  origin = datetime(2022, 3, 10, 4)

  def label(i):
    return (origin + timedelta(seconds=i)).strftime("%m-%d-%Y %H:%M:%S.000")

  values = []
  for i in range(63):
    w = 10 * (1 + i % 3)
    values.append(
      f"Time,{label(i)},Watts,{w + 90},Volts,-1.000000,Amps,-1.000000,PF,-1.000000,Mark,{LABEL}_testing,Ch1,Watts,{w},Volts,100,Amps,{w / 100},PF,1,Ch2,Watts,90,Volts,100,Amps,1,PF,0.9,Ch3,Watts,0,Volts,0,Amps,0,PF,0"
    )
  lines = [
    f"{label(0)}: Go with mark '{LABEL}_testing'",
    f"{label(0)}: Response to client sent: Starting untimed measurement, maximum 500000 samples at 1000ms with 0 rampup samples",
    f"{label(63)}: Response to client sent: Stopping untimed measurement",
    f"{label(63)}: Completed test",
    f"{label(63)}: Avg watts 110.0, min watts 100, max watts 120, samples 63, errors 0, valid 63",
  ]
  return "\n".join(values).encode(), "\n".join(lines).encode()


def registration(primary, log):
  return json.dumps(
    dict(
      session_name=LABEL,
      ptd_config=dict(channel=[1, 2]),
      ptd_messages=[dict(cmd="Go,1000,0," + LABEL + "_testing")],
      results={"run_1/spl.txt": sha1(primary).hexdigest(), "power/ptd_logs.txt": sha1(log).hexdigest()},
    )
  ).encode()


def test_reconciliation():
  raw, log = capture()
  with pytest.raises(c.Outside, match="negative_Volts"):
    c.meters.spl(raw)
  for ending in [raw, raw.replace(b"\n", b"\r\n")]:
    record = c.verify_trace(registration(ending, log), log, raw)
    assert record.features["energy_nj"] == sum((100 + i % 3 * 10) * 10**9 for i in range(1, 63))
    assert record.features["active"] == 2 and record.features["columns"] == 3
    assert record.mw == tuple(100000 + i % 3 * 10000 for i in range(63))
    assert record.features["links"]["run_1/spl.txt"] == ("bytes" if raw == ending else "crlf")


@pytest.mark.parametrize(
  ("part", "old", "new"),
  [
    ("raw", "Volts,-1.000000", "Volts,0"),
    ("raw", "Amps,-1", "Amps,-2"),
    ("raw", ",PF,-1", ",PF,0"),
    ("raw", "Ch1,Watts,10", "Ch1,Watts,11"),
    ("raw", "Amps,0.1", "Amps,0.11"),
    ("raw", "PF,0.9", "PF,1.1"),
    ("raw", "Ch1,Watts,10", "Ch1,Watts,0"),
    ("raw", "Watts,90", "Watts,-90"),
    ("raw", "Watts,100", "Watts,0"),
    ("raw", "Ch3,Watts,0", "Ch3,Watts,9"),
    ("raw", "Volts,0", "Volts,2"),
    ("raw", "Ch1", "Ch2"),
    ("raw", "Ch2", "Ch1"),
    ("raw", "_testing", "_ranging"),
    ("raw", "04:00:01", "04:00:00"),
    ("raw", "04:00:01", "04:00:51"),
    ("raw", "04:00:00", "03:59:58"),
    ("log", "_testing", "_ranging"),
    ("log", "04:01:03.000", "04:00:07.000"),
    ("log", "samples 63", "samples 62"),
    ("log", "valid 63", "valid 62"),
    ("log", "errors 0", "errors 1"),
    ("log", "min watts 100", "min watts 99"),
    ("log", "max watts 120", "max watts 119"),
    ("log", "Avg watts 110", "Avg watts 109"),
    ("log", "Starting untimed", "Starting timed"),
    ("log", "Stopping untimed", "Stopping timed"),
    ("log", "1000ms", "2000ms"),
    ("log", "\n", "\nERROR: invalid source\n"),
    ("log", "Completed test", "Completed ranging"),
    ("metadata", "[1, 2]", "[1, 1]"),
    ("metadata", "[1, 2]", "[1, 3]"),
    ("metadata", "[1, 2]", "[2]"),
    ("metadata", "[1, 2]", "[true, 2]"),
    ("metadata", "_testing", "_ranging"),
    ("metadata", "1000", "999"),
    ("metadata", "run_1", "ranging"),
  ],
)
def test_adversary(part, old, new):
  raw, log = capture()

  def corrupt(item):
    assert old.encode() in item
    return item.replace(old.encode(), new.encode(), 1)

  if part == "raw":
    raw = corrupt(raw)
  if part == "log":
    log = corrupt(log)
  metadata = registration(raw, log)
  if part == "metadata":
    metadata = corrupt(metadata)
  with pytest.raises(c.Outside):
    c.verify_trace(metadata, log, raw)


def test_cannot_normalize_mixed_endings():
  raw, log = capture()
  mixed = raw.replace(b"\n", b"\r\n", 1)
  with pytest.raises(c.Outside, match="mixed_line_endings"):
    c.verify_trace(registration(raw, log), log, mixed)


def test_replacement_is_not_bound(tmp_path):
  folder = tmp_path / "source"
  base = folder / "anonymous"
  place = base / "event"
  place.mkdir(parents=True)
  (base / "system.json").write_text('{"system_name":"cal","number_of_nodes":1}')
  raw, log = capture()
  (place / "spl.txt").write_bytes(raw)
  (place / "ptd_logs.txt").write_bytes(log)
  assert c.grouped.build(c, folder, tmp_path / "partial")["blocked"] == {"partial_acquisition": 1}
  (place / "server.json").write_bytes(registration(raw, log))
  out = tmp_path / "initial"
  first = c.grouped.build(c, folder, out)
  assert first["tasks"] == 1
  c.grouped.trusted(c, folder, out, first["content"])
  (place / "ptd_logs.txt").write_bytes(log.replace(b"110.0", b"115.0"))
  with pytest.raises(ValueError):
    c.grouped.trusted(c, folder, out, first["content"])
  assert c.grouped.build(c, folder, tmp_path / "changed")["blocked"] == {"acquisition_digest_mismatch": 1}
