"""Paired CFD case checks. A separate, explicitly selected test runs the pinned image."""

from dataclasses import replace
from pathlib import Path
import math
import tempfile

import pytest

from texsys_hvac.elbow_cfd import BendCase, inspect_run, paired_excess, prepare, execute

CASE = BendCase(0.18, 0.27, 167.5 / 3600, 998, 0.001)


def test_matched_run_inputs_and_stale_case_exclusion(tmp_path):
  assert CASE.reynolds == pytest.approx(328458.47, rel=1e-6)
  assert CASE.length_m == pytest.approx(32 * 0.18 + math.pi * 0.27 / 2)
  samples = []
  for bent in (True, False):
    f = tmp_path / str(bent)
    prepare(f, CASE, bent=bent, refinement=4, steps=700)
    samples.append({p.relative_to(f).as_posix(): p.read_text() for p in f.rglob("*") if p.is_file()})
    with pytest.raises(ValueError, match="fresh"):
      prepare(f, CASE, bent=bent, refinement=4, steps=700)
    with pytest.raises(ValueError, match="stale solver"):
      inspect_run(f, replace(CASE, flow_m3_s=0.05), steps=700, bent=bent, refinement=4)
    (f / "log.mesh").write_text("Mesh OK.\n")
    (f / "log.solve").write_text("Time = 10\n")
    with pytest.raises(ValueError, match="complete"):
      inspect_run(f, CASE, steps=700, bent=bent, refinement=4)
  assert [k for k in samples[0] if samples[0][k] != samples[1][k]] == ["system/blockMeshDict"]
  assert "kOmegaSST" in samples[0]["constant/turbulenceProperties"]


@pytest.mark.parametrize(
  "bad",
  [
    dict(intensity=0),
    dict(turn_m=0.06),
    dict(inlet_diameters=3),
    dict(flow_m3_s=1e-7),
    dict(density_kg_m3=math.nan),
    dict(viscosity_pa_s=True),
  ],
)
def test_invalid_application_rejected(bad):
  with pytest.raises(ValueError):
    replace(CASE, **bad)


def test_pairing_requires_identical_reference():
  ref = dict(
    bent=False,
    case_digest="one",
    refinement=8,
    steps=1200,
    cells=128000,
    dynamic_pa=1750.0,
    ends={"inlet": {"area_m2": 0.025}},
    k_total=0.42,
  )
  bend = ref | dict(bent=True, k_total=0.55)
  assert paired_excess(bend, ref) == pytest.approx(0.13)
  for override in (
    dict(refinement=4),
    dict(steps=900),
    dict(k_total=0.6),
    dict(case_digest="two"),
    dict(bent=True),
    dict(dynamic_pa=1725.0),
    dict(k_total=math.inf),
  ):
    with pytest.raises(ValueError):
      paired_excess(bend, ref | override)


@pytest.mark.e2e
def test_same_flow_reference_in_openfoam():
  from texsys_hvac.airflow_cfd_openfoam import openfoam_available

  if not openfoam_available():
    pytest.skip("needs the pinned offline OpenFOAM image")
  rows = []
  with tempfile.TemporaryDirectory(dir=Path.home(), prefix=".texsys-elbow-test-") as d:
    for bent in (True, False):
      folder = Path(d) / str(bent)
      opts = dict(steps=700, refinement=4, bent=bent)
      prepare(folder, CASE, **opts)
      execute(folder)
      rows.append(inspect_run(folder, CASE, **opts))
  assert 0 < paired_excess(*rows) < 1
