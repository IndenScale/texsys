"""Counterexamples for attaching PTD totals to a stream. No real identifiers are required."""

from __future__ import annotations
from datetime import datetime, timedelta
import json
from hashlib import sha1
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import acquisition as audit  # noqa:E402
from power_paths import Outside, grouped  # noqa:E402

LABEL = "2024-01-04_12-55-00"
HEADER = b"01-04-2024 13:10:00.000: "


def data():
  anchor = datetime(2024, 1, 4, 13)
  samples = []
  log = [
    HEADER + b"Avg watts 200.000000, min watts 100.000000, max watts 300.000000, samples 63, errors 0, valid 63",
    HEADER + b"Response to client sent: Last 63 samples from sum channel",
  ]
  for j in range(63):
    date = (anchor + timedelta(seconds=j)).strftime("%m-%d-%Y %H:%M:%S.000")
    watts = 100 * (1 + j % 3)
    row = f"Time,{date},Watts,{watts},Volts,100,Amps,{watts / 200},PF,1"
    samples.append(row + ",Mark," + LABEL + "_testing")
    log.append((HEADER + b"Response to client sent: " if j % 10 == 0 else b"") + row.encode())
  return "\n".join(samples).encode(), b"\r\n".join(log)


def header(s, logs):
  return json.dumps(
    dict(
      session_name=LABEL,
      ptd_config=dict(channel=[1, 2]),
      results={"run_1/spl.txt": sha1(s).hexdigest(), "power/ptd_logs.txt": sha1(logs).hexdigest()},
    )
  ).encode()


def test_audited_channels():
  trace, logs = data()
  with pytest.raises(Outside, match="meter_factor_disagrees"):
    audit.meters.spl(trace)
  got = audit.verify_trace(header(trace, logs), logs=logs, primary=trace)
  assert got.mw[0] == 100000 and got.features["summary"]["valid"] == len(got.mw) == 63


@pytest.mark.parametrize(
  "part,before,after",
  [
    ("primary", b"Watts,100", b"Watts,111"),
    ("primary", b"Mark", b"Missing"),
    ("log", b"Watts,300", b"Watts,301"),
    ("log", b"errors 0", b"errors 1"),
    ("log", b"valid 63", b"valid 62"),
    ("log", b"63 samples", b"62 samples"),
    ("log", b"sum channel", b"channel 1"),
    ("log", b"Avg watts 200", b"Avg watts 201"),
    ("log", b"max watts 300", b"max watts 310"),
    ("log", b"min watts 100", b"min watts 99"),
    ("both", b"Watts,100", b"Watts,-100"),
    ("both", b"13:00:01", b"13:00:00"),
    ("both", b"PF,1", b"PF,1.5"),
    ("both", b"Amps,1.0", b"Amps,nan"),
    ("profile", b"[1, 2]", b"[1, 1]"),
    ("profile", b"run_1", b"ranging"),
    ("profile", b"ptd_config", b"foo"),
    ("profile", b"2024", b"2025"),
    ("profile", b"channel", b"replaced"),
  ],
)
def test_faults_with_fresh_receipt(part, before, after):
  samples, logs = data()
  if part in ("primary", "both"):
    assert before in samples
    samples = samples.replace(before, after, 1)
  if part in ("log", "both"):
    assert before in logs
    logs = logs.replace(before, after, 1)
  meta = header(samples, logs)
  if part == "profile":
    assert before in meta
    meta = meta.replace(before, after, 1)
  with pytest.raises(Outside):
    audit.verify_trace(meta, logs=logs, primary=samples)


def test_characteristic(tmp_path):
  p = tmp_path / "material" / "duty"
  folder = p / "run"
  folder.mkdir(parents=True)
  trace, log = data()
  meta = header(trace, log)
  (folder / "spl.txt").write_bytes(trace)
  (folder / "server.json").write_bytes(meta)
  (p / "system.json").write_text('{"system_name":"bench","number_of_nodes":1}')

  def run(label):
    return grouped.build(audit, p.parent, tmp_path / label)

  assert run("missing")["blocked"] == {"partial_acquisition": 1}
  (folder / "ptd_logs.txt").write_bytes(log)
  assert run("verified")["tasks"] == 1
  (folder / "ptd_logs.txt").write_bytes(log + b"\n")
  assert run("changed")["blocked"] == {"inconsistent_acquisition_receipt": 1}
  (folder / "ptd_logs.txt").unlink()
  (folder / "server.json").unlink()
  assert run("unpaired")["blocked"] == {"meter_factor_disagrees": 1}
