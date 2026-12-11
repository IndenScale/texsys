"""Tests for deterministic DAG wavefront parallel execution and file_digest caching."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil

import pytest

from texsys.evidence import file_digest, write_json
from texsys.execution import _resolve_build_jobs, build_project
from texsys.packages import TexsysPackage
from texsys.targets import Artifact, TargetDefinition, TargetResult

EXAMPLE = Path(__file__).parents[1] / "examples" / "minimal"


class _WavePackage(TexsysPackage):
  name = "wave"
  version = "1.0.0"

  def __init__(self, definitions: tuple[TargetDefinition, ...]) -> None:
    self._definitions = definitions

  def targets(self) -> tuple[TargetDefinition, ...]:
    return self._definitions


def _make_target(
  identifier: str,
  *,
  dependencies: tuple[str, ...] = (),
  output_name: str | None = None,
  status: str = "pass",
  raise_error: bool = False,
) -> TargetDefinition:
  def builder(context):
    if raise_error:
      raise RuntimeError(f"boom:{identifier}")
    out_rel = output_name or f"{identifier.replace(':', '-')}.json"
    out_path = context.build_path / out_rel
    write_json(out_path, {"id": identifier, "deps": list(dependencies)})
    return TargetResult(status, (Artifact("out", out_path.relative_to(context.root).as_posix()),))

  return TargetDefinition(
    identifier,
    "wave",
    "1.0.0",
    builder,
    profiles=("engineering",),
    default_profile="engineering",
    dependencies=dependencies,
  )


def _setup_project(tmp_path: Path, name: str, default_targets: list[str]) -> Path:
  root = tmp_path / name
  shutil.copytree(EXAMPLE, root)
  manifest = root / "texsys.toml"
  text = manifest.read_text(encoding="utf-8")
  text += f'\n[build]\ndefault_targets = {json.dumps(default_targets)}\n'
  manifest.write_text(text, encoding="utf-8")
  return root


def test_parallel_wavefront_matches_serial_output_and_digests(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
  defs = (
    _make_target("wave:a1"),
    _make_target("wave:a2"),
    _make_target("wave:a3"),
    _make_target("wave:a4"),
    _make_target("wave:join", dependencies=("wave:a1", "wave:a2", "wave:a3", "wave:a4")),
  )
  pkg = _WavePackage(defs)
  monkeypatch.setattr("texsys.execution.project_packages", lambda root: (pkg,))

  p_serial = _setup_project(tmp_path, "serial", [d.id for d in defs])
  monkeypatch.setenv("TEXSYS_BUILD_JOBS", "1")
  res_serial = build_project(p_serial)
  rep_serial = json.loads(res_serial.report.read_text(encoding="utf-8"))

  p_parallel = _setup_project(tmp_path, "parallel", [d.id for d in defs])
  monkeypatch.setenv("TEXSYS_BUILD_JOBS", "4")
  res_parallel = build_project(p_parallel)
  rep_parallel = json.loads(res_parallel.report.read_text(encoding="utf-8"))

  assert res_serial.status == res_parallel.status == "pass"
  assert [t["id"] for t in rep_serial["targets"]] == [t["id"] for t in rep_parallel["targets"]]
  assert [(a["target"], a["path"], a["digest"]) for a in rep_serial["artifacts"]] == [
    (a["target"], a["path"], a["digest"]) for a in rep_parallel["artifacts"]
  ]


def test_parallel_wavefront_rejects_conflicting_paths_and_blocks_downstream(
  tmp_path: Path,
  monkeypatch: pytest.MonkeyPatch,
) -> None:
  defs = (
    _make_target("wave:first", output_name="shared.json"),
    _make_target("wave:second", output_name="shared.json"),
    _make_target("wave:failing", raise_error=True),
    _make_target("wave:downstream", dependencies=("wave:failing",)),
  )
  pkg = _WavePackage(defs)
  monkeypatch.setattr("texsys.execution.project_packages", lambda root: (pkg,))
  monkeypatch.setenv("TEXSYS_BUILD_JOBS", "4")

  proj = _setup_project(tmp_path, "conflict", [d.id for d in defs])
  result = build_project(proj)
  assert result.status == "error"
  report = json.loads(result.report.read_text(encoding="utf-8"))
  by_id = {t["id"]: t for t in report["targets"]}
  assert by_id["wave:first"]["status"] == "pass"
  assert by_id["wave:second"]["status"] == "error"
  assert "conflicts with another artifact" in by_id["wave:second"]["diagnostics"][0]["message"]
  assert by_id["wave:failing"]["status"] == "error"
  assert by_id["wave:downstream"]["execution"] == "blocked"
  assert by_id["wave:downstream"]["status"] == "indeterminate"


def test_resolve_build_jobs_bounds_and_file_digest_invalidates_on_edit(
  tmp_path: Path,
  monkeypatch: pytest.MonkeyPatch,
) -> None:
  for bad in ("0", "-3", "not-an-int"):
    monkeypatch.setenv("TEXSYS_BUILD_JOBS", bad)
    assert _resolve_build_jobs() == 1
  monkeypatch.setenv("TEXSYS_BUILD_JOBS", "4")
  assert _resolve_build_jobs() == 4
  monkeypatch.delenv("TEXSYS_BUILD_JOBS", raising=False)
  assert _resolve_build_jobs() >= 1

  sample = tmp_path / "sample.txt"
  sample.write_bytes(b"aaaa")
  d1 = file_digest(sample)
  # Ensure mtime_ns/size change even on coarse clocks.
  sample.write_bytes(b"bbbbbb")
  os.utime(sample, ns=(sample.stat().st_atime_ns, sample.stat().st_mtime_ns + 10_000))
  d2 = file_digest(sample)
  assert d1 != d2


def test_project_worker_pool_isolates_distinct_locked_closures(tmp_path: Path) -> None:
  from texsys.dependencies import lock_project
  from texsys.project_operations import ProjectWorkerPool

  repo = Path(__file__).resolve().parents[1]
  p_a1 = tmp_path / "minimal-a1"
  p_a2 = tmp_path / "minimal-a2"
  shutil.copytree(EXAMPLE, p_a1)
  shutil.copytree(EXAMPLE, p_a2)

  p_b = tmp_path / "hvac-b"
  shutil.copytree(repo / "examples/hvac-dynamic-station", p_b, ignore=shutil.ignore_patterns("build"))
  manifest_b = p_b / "texsys.toml"
  manifest_b.write_text(
    manifest_b.read_text(encoding="utf-8").replace('"../../packages/', f'"{(repo / "packages").as_posix()}/'),
    encoding="utf-8",
  )
  lock_project(p_b)

  pool = ProjectWorkerPool(max_workers=2)
  try:
    res_a1 = pool.run(p_a1, "check")
    pid_a1 = pool.worker_pid_for(p_a1)
    res_a2 = pool.run(p_a2, "check")
    pid_a2 = pool.worker_pid_for(p_a2)
    assert res_a1["status"] == res_a2["status"] == "pass"
    assert pid_a1 is not None and pid_a1 == pid_a2

    res_b = pool.run(p_b, "check")
    pid_b = pool.worker_pid_for(p_b)
    assert res_b["status"] == "pass"
    assert pid_b is not None and pid_b != pid_a1
  finally:
    pool.close_all()

