"""Replay independent water and electrical comparisons and the project physical netlist."""

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from texsys.evidence import write_json

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples/domain-rc"


def verify(output):
  project = output / "project"
  shutil.copytree(EXAMPLE, project, ignore=shutil.ignore_patterns("build", "texsys.lock"))
  manifest = project / "texsys.toml"
  manifest.write_text(manifest.read_text().replace("../../packages/domain-rc", (ROOT / "packages/domain-rc").as_posix()))
  def cli(command, expected=0):
    result = subprocess.run([sys.executable, "-m", "texsys", command, "-p", str(project)], text=True, capture_output=True)
    if result.returncode != expected:
      raise RuntimeError(f"{command}: expected {expected}, got {result.returncode}: {result.stdout} {result.stderr}")
  cli("lock")
  spec_file = project / "src/federation.json"
  layout_file = project / "assets/electrical.json"
  original_spec, original_layout, original_manifest = spec_file.read_bytes(), layout_file.read_bytes(), manifest.read_text()
  def replay(name, code, expected):
    cli("build", code)
    paths = {"water": "hydraulic/lvs", "electrical": "electrical/lvs", "project": "physical-federation"}
    record = {key: json.loads((project / f"build/{path}.json").read_text()) for key, path in paths.items()}
    assert [record[key]["status"] for key in paths] == expected, name
    write_json(output / f"{name}.json", record)
    return record["project"]
  base = replay("coordinated", 0, ["pass"]*3)
  assert len(base["interfaces"]) == 4 and set(base["members"]) == {"distribution", "secondary"}
  spec = json.loads(original_spec)
  power = spec["assets"]["IT-RACK-01"]["bindings"]["distribution"]
  power["instance"] = "rack"
  write_json(spec_file, spec)
  mismatch = replay("wrong-identity", 1, ["pass", "pass", "fail"])
  assert {row["port"] for row in mismatch["mismatches"]} == {"R01.A", "R01.B"}
  spec = json.loads(original_spec)
  spec["members"]["distribution"]["baseline"] = "switchboard-A"
  write_json(spec_file, spec)
  stale = replay("stale-member", 3, ["pass", "pass", "indeterminate"])
  assert "ports" not in stale["members"]["distribution"] and sum(r["status"] == "pass" for r in stale["interfaces"]) == 2
  spec_file.write_bytes(original_spec)
  layout = json.loads(original_layout)
  ends = [r["ends"] for r in layout["routes"].values()]
  ends[0][1], ends[1][1] = ends[1][1], ends[0][1]
  write_json(layout_file, layout)
  replay("feeds-transposed", 1, ["pass", "fail", "pass"])
  spec = json.loads(original_spec)
  spec["members"]["distribution"]["netlist_digest"] = base["members"]["distribution"]["digest"]
  write_json(spec_file, spec)
  pinned = replay("changed-pinned-member", 1, ["pass", "fail", "indeterminate"])
  assert pinned["unresolved"][0]["reason"] == "member-digest-mismatch"
  spec_file.write_bytes(original_spec)
  layout_file.write_bytes(original_layout)
  manifest.write_text(original_manifest.replace('distribution = "build/electrical/physical-netlist.json"', 'distribution = "assets/pending.json"'))
  pending = replay("missing-member", 3, ["pass", "pass", "indeterminate"])
  assert pending["unresolved"] == [{"member": "distribution", "reason": "missing-member"}]
  shutil.copyfile(project / "build/electrical/physical-netlist.json", project / "assets/pending.json")
  arrived = replay("member-delivered", 0, ["pass"]*3)
  assert all(row["status"] == "pass" for row in arrived["interfaces"])
  manifest.write_text(original_manifest)
  assert replay("restored", 0, ["pass"]*3) == base


if __name__ == "__main__":
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--output", type=Path)
  args = parser.parse_args()
  if args.output:
    args.output.mkdir(parents=True)
    verify(args.output.resolve())
  else:
    with tempfile.TemporaryDirectory() as directory:
      verify(Path(directory))
  print("Verified coordinated netlists, identity, source selection, local LVS, missing input and restoration.")
