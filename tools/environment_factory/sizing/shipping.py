"""Publish bounded engineering exercises through the existing Harbor packager and isolated offline runtime."""

from __future__ import annotations
import shutil
from harbor_pack import (
  Task,
  DatasetManifest,
  DatasetTaskRef,
  Packager,
  copy,
  put,
  runner,
  task_config,
  inventory,
  LEGACY,
)
from texsys.environments.contracts import SOURCE_FILES
from texsys.evidence import canonical_json_digest as fingerprint
from texsys.strict_json import load
from binding import HOME, ROOT
from assessment import FILES

TEXT = {
  "recovery": """Size a parallel, isolable liquid-to-liquid heat transfer fleet for an annual heat recovery target.
The declared target is observed.target_kj kJ per year at the transfer boundary.
All devices operate at the specified approach temperature difference (millikelvins).
Assume compatible fluid, matched temperatures and flows, independent modules and a coincident
source and sink throughout study.concurrent_hours each year. Each online kW delivers 3600 kJ per hour.
Do not credit pump work or temperature lift. Ignore other losses and service clearances.
Meet the target in normal operation and when any ONE installed unit is unavailable for the whole period.
Return plan as an array containing one row. In that row give an integer number of installed
units in [0, study.max_per_type] for each entry in observed.equipment in order.
Minimize total cabinet footprint in square millimetres (sum of count times width_mm times depth_mm).
This is a conditional capacity screen. It gives no assurance of actual useful heat or site compatibility.""",
  "reserve": """Allocate dual feeds for whole racks using the listed UPS inventory.
Expand observed.ups in order, repeating each entry by count. Give one plan row per physical UPS.
A row has TWO consecutive blocks. The first lists counts for feed A in observed.racks order.
The second lists counts for feed B in the same order. Use only nonnegative integers.
A UPS can serve at most one feed. At least one entire block in each row must be zero.
Unused units may be all-zero. Each feed must contain exactly the full inventory of every rack type.
Racks of a type are interchangeable. Full nameplate demand must survive loss of either complete feed.
A UPS with rating va has active limit va*study.rating_ratio_pct/100 watts and apparent limit va VA.
Load PF is study.load_pf_pct/100. Apparent demand equals active demand in watts divided by load PF.
No limit can be exceeded. Minimize the worst utilization over both ratings and all units,
expressed as the ceiling of the maximum fraction times study.parts.
The two feeds are assumed independent for the exercise. Transfer dynamics, source independence
and actual backup duration are outside this steady full-load calculation.""",
}
ENDING = """

Read /work/public/record.json. Facts are in observed. Study conditions are explicit design assumptions.
The initial proposal fails. Replace it with a JSON object with exactly one key, "plan", and no claims.
Write it to /work/out/design.json and use /work/public/check.sh to inspect your proposal.
In a model API use the specified submission envelope. The runtime writes the file.
Quality is evaluated only after feasibility is established.
"""


def exercise(base, job):
  name, profile, record, answer, cases = job
  env = base / "environment"
  for folder in [base / "tests", env / "public"]:
    for key in SOURCE_FILES:
      copy(ROOT / "src/texsys" / key, folder / "src/texsys" / key)
    for key in FILES:
      copy(HOME / key, folder / key)
    put(folder / "score.py", "from grade import main\nmain()\n")
    put(folder / "contract.json", profile)
  put(env / "public/record.json", record)
  put(env / "public/check.sh", runner("/work/public"), mode=0o755)
  put(base / "tests/test.sh", runner("/tests", True), mode=0o755)
  put(base / "solution/design.json", answer)
  put(base / "solution/solve.sh", "#!/bin/sh\nset -eu\ncp /solution/design.json /work/out/design.json\n", mode=0o755)
  for f in ("pyproject.toml", "uv.lock"):
    copy(LEGACY / "runtime" / f, env / f)
  template = (LEGACY / "runtime/Containerfile").read_text()
  for target, pin in [
    (
      "docker.io/library/python:3.12-slim",
      "docker.io/library/python@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016",
    ),
    (
      "docker.io/astral/uv:0.13.9",
      "docker.io/astral/uv@sha256:3c427f748c40dc9fc439a497f48dea59d2386cb02937e49f2399aaba1de8028a",
    ),
  ]:
    if template.count(target) != 1:
      raise ValueError("Runtime identity changed")
    template = template.replace(target, pin)
  put(env / "Dockerfile", template)
  image = "localhost/texsys/transfer:" + fingerprint(inventory(env))[7:31]
  text = task_config(dict(record, name=name), image)
  if text.count('version = "1.0.0"') != 1:
    raise ValueError("Task version template")
  put(base / "task.toml", text.replace('version = "1.0.0"', f'version = "9.0.0-{profile["digest"][7:23]}"'))
  put(base / "instruction.md", "# " + name + "\n\n" + TEXT[record["kind"]] + ENDING)


def emit(root, bundle, seal, previous=None):
  manifest = DatasetManifest(
    dataset=dict(
      name="texsys/capacity-primary",
      version="9.0.0-" + seal[7:23],
      description="Engineering design for capacity and contingency planning",
    )
  )
  controls = {}
  cached = 0
  for job in sorted(bundle, key=lambda j: j[0]):
    name, profile, record, answer, cases = job
    if name in controls:
      raise ValueError("Duplicate export")
    base = root / "tasks" / name
    old = previous / "tasks" / name if previous else None
    if old and old.is_dir():
      if (
        load(old / "tests/contract.json"),
        load(old / "environment/public/record.json"),
        load(old / "solution/design.json"),
      ) != (profile, record, answer):
        raise ValueError("Wrong reusable entry")
      shutil.copytree(old, base)
      cached += 1
    else:
      exercise(base, job)
    task = Task(base)
    image = "localhost/texsys/transfer:" + fingerprint(inventory(base / "environment"))[7:31]
    if (
      task.config.environment.network_mode.value != "no-network"
      or task.config.verifier.environment_mode.value != "separate"
    ):
      raise ValueError("Isolation drift")
    manifest.tasks.append(DatasetTaskRef(name=task.name, digest="sha256:" + Packager.compute_content_hash(base)[0]))
    controls[name] = dict(contract=profile["digest"], controls=cases, image=image)
  if controls:
    put(root / "dataset.toml", manifest.to_toml())
    put(root / "qa.json", dict(receipt=seal, results=controls))
  return len(controls), cached
