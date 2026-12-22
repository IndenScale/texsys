"""Offline checks use a two-cell analytic duct. The larger test uses real locked OpenFOAM outputs."""
from pathlib import Path
import json
import runpy
import shutil
import subprocess

import pytest

from texsys.evidence import canonical_digest, file_digest

ROOT = Path(__file__).resolve().parents[1]
VERIFY = runpy.run_path(str(ROOT / "tools/verify_hotspot_fields.py"))
CONTROLS = runpy.run_path(str(ROOT / "tools/audit_hotspot_fields.py"))


def _write_array(path, vals):
  path.write_text(f"\n{len(vals)}\n(\n" + "\n".join(str(v) for v in vals) + "\n)\n")


def _balance(tmp_path, *, flux=2.1, distort=False, reverse=False, stale=False):
  # Independent vertex and face enumerations. Two cells stacked in the vertical direction.
  points = [(x, y, z) for z in (0, 1.8, 3.6) for y in (0, 1.2) for x in (0, 1.4)]
  if distort:
    points[5] = (1.41, 0, 1.8)
  _write_array(tmp_path / "points", ["(%g %g %g)" % p for p in points])
  sides = [(0,4,6,2), (1,3,7,5), (0,1,5,4), (2,6,7,3)]
  faces = [(4,5,7,6), (0,2,3,1), (8,9,11,10), *sides, *(tuple(i+4 for i in f) for f in sides)]
  if reverse:
    faces[0] = faces[0][::-1]
  _write_array(tmp_path / "faces", ["4(%i %i %i %i)" % f for f in faces])
  _write_array(tmp_path / "neighbour", [0 if stale else 1])
  raw = f"internalField nonuniform List<scalar>\n1\n(\n{flux}\n)\n;\nboundaryField\n"
  patch = """cold_supply { nFaces 1; startFace 1; }
hot_return { nFaces 1; startFace 2; }
walls { nFaces 8; startFace 3; }"""
  return VERIFY["_structured_balance"](tmp_path, raw, 1, 1, 2, patch, [0,0,1]+[0]*4+[1]*4, [-2.1], [2.1])


def test_internal_divergence_is_not_canceled_by_global_balance(tmp_path):
  assert _balance(tmp_path) == (0.,0.)
  # Same inlet and outlet. The upstream cell accumulates volume at the expense of its neighbour.
  with pytest.raises(ValueError, match="cell flux continuity"):
    _balance(tmp_path, flux=2.11)
  local, net = _balance(tmp_path, flux=2.10001)
  assert net == pytest.approx(0., abs=1e-14)
  assert local == pytest.approx(2e-5/(1.4*1.2*3.6))


@pytest.mark.parametrize(("key","reason"), [
  ("distort","mesh coordinates"), ("reverse","face incidence"), ("stale","face incidence"),
])
def test_changed_geometry_or_oriented_connectivity_rejected(tmp_path, key, reason):
  with pytest.raises(ValueError, match=reason):
    _balance(tmp_path, **{key: True})


@pytest.mark.parametrize("bad", ["1 3\n3 4\n", "1 3\n1 4\n3 4\n", "1 3\n2 nan\n3 4\n", "1 3\n2 2 8\n3 4\n"])
def test_readings_must_contain_all_solved_steps(tmp_path, bad):
  raw = tmp_path / "temperature"
  raw.write_text("# time T\n1 3\n2 2\n3 4\n")
  assert VERIFY["_last_measurements"](raw,3,1) == [4.]
  raw.write_text(bad)
  with pytest.raises(ValueError, match="observation"):
    VERIFY["_last_measurements"](raw,3,1)


@pytest.mark.parametrize(("original", "substitute", "error"), [
  ("0 3 -1 0 0 0 0","1 0 -1 0 0 0 0","field dimensions"),
  ('location "5"', 'location "3"', "field identity"),
  ("oriented oriented", "oriented unoriented", "oriented flux"),
  ("surfaceScalarField", "volScalarField", "field identity"),
  ("internalField", "internalField internalField", "field sections"),
])
def test_flux_identity_and_dimensions(original, substitute, error):
  raw = """FoamFile { class surfaceScalarField; object phi; location "5"; format ascii; }
dimensions [0 3 -1 0 0 0 0];
oriented oriented;
internalField uniform 1;
boundaryField {}"""
  VERIFY["_solved_field"](raw,"phi",5)
  with pytest.raises(ValueError,match=error):
    VERIFY["_solved_field"](raw.replace(original,substitute),"phi",5)


def test_rebuilt_deck_binds_original_boundary_and_project(tmp_path):
  from texsys.package_runtime import load_project_packages
  project = ROOT / "examples/aidc-thermal-cooling"
  load_project_packages(project)
  from texsys_hvac import airflow_cfd_openfoam as air
  from texsys_hvac import airflow_reference

  cfg = json.loads((project/"src/thermal.study.json").read_text())["l3_airflow_cfd"]
  air._write_case_files(tmp_path,supply_temp_c=20.,supply_velocity_m_s=1.25,rack_air_heat_w=40000.,end_time=1000)
  airflow_reference.apply_geometry(tmp_path,1,1.25,40000.,air._PROBE_LOCATIONS)
  deck = {p.relative_to(tmp_path).as_posix():file_digest(p) for p in tmp_path.rglob("*") if p.is_file()}
  record = {"case_files":deck,"case_digest":canonical_digest(deck),"image":air.OPENFOAM_IMAGE,
            "mesh_refinement":1,"iterations":1000,"relaxation":"original","supply_temp_c":20.,
            "heat_in_w":40000.,"iterations_completed":50,"boundary_flux":{"field_digests":{}}}
  # The correct deck reaches the independent check for mandatory observations.
  with pytest.raises(ValueError,match="observation set"):
    VERIFY["_verify_deck"](tmp_path,record,cfg,1,40000.)
  extra = tmp_path / "system/fvOptions"
  extra.write_text((tmp_path / "constant/fvOptions").read_text())
  with pytest.raises(ValueError,match="input inventory"):
    VERIFY["_verify_deck"](tmp_path,record,cfg,1,40000.)
  extra.unlink()
  target = tmp_path / "0/T"
  target.write_text(target.read_text().replace("293.15","291.15"))
  deck["0/T"] = file_digest(target)
  record["case_digest"] = canonical_digest(deck)
  with pytest.raises(ValueError,match="input deck"):
    VERIFY["_verify_deck"](tmp_path,record,cfg,1,40000.)


@pytest.mark.slow
@pytest.mark.integration
def test_independent_hotspot_controls_on_real_fields(tmp_path):
  from texsys.package_runtime import load_project_packages
  load_project_packages(ROOT/"examples/aidc-thermal-cooling")
  from texsys_hvac.airflow_cfd_openfoam import openfoam_available
  if shutil.which("podman") is None or not openfoam_available():
    pytest.skip("Local locked OpenFOAM image unavailable")
  fields, report, audit = (tmp_path / key for key in ("duct","fmea.json","controls.json"))

  def invoke(tool, *args, rc):
    run = subprocess.run(["uv","run","--locked", str(ROOT/"tools"/tool),*args],cwd=ROOT,
                         capture_output=True,text=True,timeout=1200)
    assert run.returncode == rc, (run.stdout[-600:],run.stderr[-600:])

  invoke("audit_invariants.py","--air-evidence",fields,"--output",report,rc=3)
  original=file_digest(report)
  invoke("audit_hotspot_fields.py","--air-evidence",fields,"--report",report,"--output",audit,rc=0)
  response=json.loads(audit.read_text())
  assert response["status"] == "pass" and response["engineering_release"] is False
  assert set(response["cases"]) == set(CONTROLS["CASES"])
  assert all(case["matches"] and case["actual"] != "accepted" for case in response["cases"].values())
  assert response["control"]["normal"]["peak_c"] < 27 < response["control"]["fault"]["peak_c"]
  assert original == file_digest(report)
