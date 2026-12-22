"""L3 3D Data-Hall Cold/Hot Aisle Buoyancy Airflow CFD runner via OpenFOAM v2606 (Podman)."""

from __future__ import annotations

import math
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

OPENFOAM_IMAGE = "docker.io/microfluidica/openfoam:latest"


def openfoam_available() -> bool:
  """Return True when podman and the local OpenFOAM image are ready."""
  if shutil.which("podman") is None:
    return False
  res = subprocess.run(
    ["podman", "image", "exists", OPENFOAM_IMAGE],
    capture_output=True,
    text=True,
    check=False,
    timeout=10,
  )
  return res.returncode == 0


def _write_case_files(
  case_dir: Path,
  *,
  supply_temp_c: float,
  supply_velocity_m_s: float,
  rack_air_heat_w: float,
  end_time: int = 120,
) -> None:
  """Generate a deterministic 3D data-hall slice case for OpenFOAM buoyantBoussinesqSimpleFoam."""
  t_sup_k = round(supply_temp_c + 273.15, 2)
  # Volumetric heat rate q / (rho * cp) [K/s] for rack heat-rejection zone (1.2m x 1.2m x 2.0m = 2.88 m^3)
  rho_cp = 1.18 * 1005.0
  rack_vol = 1.2 * 1.2 * 2.0
  # OpenFOAM scalarSemiImplicitSource in explicit mode adds S_u [K/s] * V_cell when volumeMode = specific
  heat_source_k_per_s = round(rack_air_heat_w / (rho_cp * rack_vol), 4)

  files: dict[str, str] = {
    "system/controlDict": f"""FoamFile
{{
    version     2.0;
    format      ascii;
    class       dictionary;
    object      controlDict;
}}
application     buoyantBoussinesqSimpleFoam;
startFrom       startTime;
startTime       0;
stopAt          endTime;
endTime         {end_time};
deltaT          1;
writeControl    timeStep;
writeInterval   {end_time};
purgeWrite      1;
writeFormat     ascii;
writePrecision  6;
writeCompression off;
timeFormat      general;
timePrecision   6;
runTimeModifiable true;

functions
{{
    probes
    {{
        type            probes;
        libs            (sampling);
        writeControl    timeStep;
        writeInterval   {end_time};
        fields          (T U);
        probeLocations
        (
            (1.30 0.60 0.50)
            (1.30 0.60 1.20)
            (1.30 0.60 1.90)
            (2.80 0.60 1.20)
            (3.60 0.60 3.40)
        );
    }}
}}
""",
    "system/blockMeshDict": """FoamFile
{
    version     2.0;
    format      ascii;
    class       dictionary;
    object      blockMeshDict;
}
scale 1;

vertices
(
    (0.0 0.0 0.0) (1.4 0.0 0.0) (2.6 0.0 0.0) (4.8 0.0 0.0)
    (0.0 1.2 0.0) (1.4 1.2 0.0) (2.6 1.2 0.0) (4.8 1.2 0.0)
    (0.0 0.0 3.6) (1.4 0.0 3.6) (2.6 0.0 3.6) (4.8 0.0 3.6)
    (0.0 1.2 3.6) (1.4 1.2 3.6) (2.6 1.2 3.6) (4.8 1.2 3.6)
);

blocks
(
    hex (0 1 5 4 8 9 13 12) (7 4 14) simpleGrading (1 1 1)
    hex (1 2 6 5 9 10 14 13) (6 4 14) simpleGrading (1 1 1)
    hex (2 3 7 6 10 11 15 14) (9 4 14) simpleGrading (1 1 1)
);

edges ();

boundary
(
    cold_supply
    {
        type patch;
        faces
        (
            (0 4 5 1)
        );
    }
    hot_return
    {
        type patch;
        faces
        (
            (10 11 15 14)
        );
    }
    walls
    {
        type wall;
        faces
        (
            (1 5 6 2) (2 6 7 3)
            (8 9 13 12) (9 10 14 13)
            (0 8 12 4) (3 7 15 11)
            (0 1 9 8) (1 2 10 9) (2 3 11 10)
            (4 12 13 5) (5 13 14 6) (6 14 15 7)
        );
    }
);
""",
    "system/fvSchemes": """FoamFile
{
    version     2.0;
    format      ascii;
    class       dictionary;
    object      fvSchemes;
}
ddtSchemes { default steadyState; }
gradSchemes { default Gauss linear; }
divSchemes
{
    default         none;
    div(phi,U)      bounded Gauss upwind;
    div(phi,T)      bounded Gauss upwind;
    div((nuEff*dev2(T(grad(U))))) Gauss linear;
}
laplacianSchemes { default Gauss linear orthogonal; }
interpolationSchemes { default linear; }
snGradSchemes { default orthogonal; }
""",
    "system/fvSolution": """FoamFile
{
    version     2.0;
    format      ascii;
    class       dictionary;
    object      fvSolution;
}
solvers
{
    p_rgh
    {
        solver          GAMG;
        smoother        GaussSeidel;
        tolerance       1e-6;
        relTol          0.05;
    }
    "(U|T)"
    {
        solver          PBiCGStab;
        preconditioner  DILU;
        tolerance       1e-6;
        relTol          0.05;
    }
}
SIMPLE
{
    nNonOrthogonalCorrectors 0;
    pRefCell        0;
    pRefValue       0;
    residualControl
    {
        p_rgh           1e-4;
        U               1e-4;
        T               1e-4;
    }
}
relaxationFactors
{
    fields { p_rgh 0.3; }
    equations { U 0.5; T 0.5; }
}
""",
    "constant/g": """FoamFile
{
    version     2.0;
    format      ascii;
    class       uniformDimensionedVectorField;
    object      g;
}
dimensions      [0 1 -2 0 0 0 0];
value           (0 0 -9.81);
""",
    "constant/transportProperties": f"""FoamFile
{{
    version     2.0;
    format      ascii;
    class       dictionary;
    object      transportProperties;
}}
transportModel  Newtonian;
nu              [0 2 -1 0 0 0 0] 1.5e-5;
beta            [0 0 0 -1 0 0 0] 3.4e-3;
TRef            [0 0 0 1 0 0 0] {t_sup_k};
Pr              [0 0 0 0 0 0 0] 0.71;
Prt             [0 0 0 0 0 0 0] 0.85;
""",
    "constant/turbulenceProperties": """FoamFile
{
    version     2.0;
    format      ascii;
    class       dictionary;
    object      turbulenceProperties;
}
simulationType  laminar;
""",
    "constant/fvOptions": f"""FoamFile
{{
    version     2.0;
    format      ascii;
    class       dictionary;
    object      fvOptions;
}}
rackHeatSource
{{
    type            scalarSemiImplicitSource;
    active          true;
    selectionMode   cellZone;
    cellZone        rackZone;
    volumeMode      specific;
    injectionRateSuSp
    {{
        T           ({heat_source_k_per_s} 0);
    }}
}}
""",
    "system/topoSetDict": """FoamFile
{
    version     2.0;
    format      ascii;
    class       dictionary;
    object      topoSetDict;
}
actions
(
    {
        name    rackCells;
        type    cellSet;
        action  new;
        source  boxToCell;
        box     (1.4 0.0 0.2) (2.6 1.2 2.2);
    }
    {
        name    rackZone;
        type    cellZoneSet;
        action  new;
        source  setToCellZone;
        set     rackCells;
    }
);
""",
    "0/U": f"""FoamFile
{{
    version     2.0;
    format      ascii;
    class       volVectorField;
    object      U;
}}
dimensions      [0 1 -1 0 0 0 0];
internalField   uniform (0.1 0 0.1);
boundaryField
{{
    cold_supply
    {{
        type            fixedValue;
        value           uniform (0 0 {round(supply_velocity_m_s, 4)});
    }}
    hot_return
    {{
        type            pressureInletOutletVelocity;
        value           uniform (0 0 0);
    }}
    walls
    {{
        type            noSlip;
    }}
}}
""",
    "0/T": f"""FoamFile
{{
    version     2.0;
    format      ascii;
    class       volScalarField;
    object      T;
}}
dimensions      [0 0 0 1 0 0 0];
internalField   uniform {t_sup_k};
boundaryField
{{
    cold_supply
    {{
        type            fixedValue;
        value           uniform {t_sup_k};
    }}
    hot_return
    {{
        type            zeroGradient;
    }}
    walls
    {{
        type            zeroGradient;
    }}
}}
""",
    "0/p_rgh": """FoamFile
{
    version     2.0;
    format      ascii;
    class       volScalarField;
    object      p_rgh;
}
dimensions      [0 2 -2 0 0 0 0];
internalField   uniform 0;
boundaryField
{
    cold_supply
    {
        type            fixedFluxPressure;
        value           uniform 0;
    }
    hot_return
    {
        type            fixedValue;
        value           uniform 0;
    }
    walls
    {
        type            fixedFluxPressure;
        value           uniform 0;
    }
}
""",
    "0/alphat": """FoamFile
{
    version     2.0;
    format      ascii;
    class       volScalarField;
    object      alphat;
}
dimensions      [0 2 -1 0 0 0 0];
internalField   uniform 0;
boundaryField
{
    cold_supply { type calculated; value uniform 0; }
    hot_return  { type calculated; value uniform 0; }
    walls       { type calculated; value uniform 0; }
}
""",
  }

  for rel, content in files.items():
    target = case_dir / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")


def _parse_probe_temperatures(probe_file: Path) -> list[float]:
  """Parse last time-step Kelvin temperatures from OpenFOAM postProcessing/probes/0/T."""
  if not probe_file.is_file():
    return []
  lines = [ln.strip() for ln in probe_file.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.startswith("#")]
  if not lines:
    return []
  tokens = lines[-1].split()
  vals: list[float] = []
  for tok in tokens[1:]:
    try:
      v = float(tok)
      if math.isfinite(v):
        vals.append(v - 273.15)
    except ValueError:
      continue
  return vals


def run_l3_airflow_cfd(
  study: dict[str, Any],
  air_state: dict[str, Any],
  *,
  output_dir: Path | None = None,
) -> dict[str, Any]:
  """Run OpenFOAM v2606 3D steady buoyancy airflow CFD inside Podman and compute inlet hotspot & SHI/RHI."""
  if not openfoam_available():
    return {
      "status": "indeterminate",
      "reason": "openfoam-podman-image-unavailable",
      "solver": "OpenFOAM-v2606",
    }

  cfg = study.get("l3_airflow_cfd") or {}
  supply_temp_c = float(cfg.get("supply_temp_c", air_state.get("crah_supply_temp_c", 20.0)))
  supply_vel = float(cfg.get("supply_velocity_m_s", 1.25))
  rack_air_heat_w = float(cfg.get("bay_air_heat_w", air_state.get("bay_air_heat_w", 18000.0)))
  max_inlet_c = float(cfg.get("max_rack_inlet_c", 27.0))
  max_shi = float(cfg.get("max_shi", 0.25))
  iterations = int(cfg.get("iterations", 100))

  use_temp = output_dir is None
  if use_temp:
    tmp_ctx = tempfile.TemporaryDirectory(prefix="texsys_of_cfd_")
    case_dir = Path(tmp_ctx.name) / "cfd_case"
  else:
    tmp_ctx = None
    case_dir = output_dir / "openfoam_case"
    if case_dir.exists():
      shutil.rmtree(case_dir)
  case_dir.mkdir(parents=True, exist_ok=True)

  try:
    _write_case_files(
      case_dir,
      supply_temp_c=supply_temp_c,
      supply_velocity_m_s=supply_vel,
      rack_air_heat_w=rack_air_heat_w,
      end_time=iterations,
    )
    cmd = [
      "podman",
      "run",
      "--rm",
      "-v",
      f"{case_dir.resolve()}:/case",
      "-w",
      "/case",
      OPENFOAM_IMAGE,
      "bash",
      "-lc",
      "blockMesh > log.blockMesh 2>&1 && topoSet > log.topoSet 2>&1 && buoyantBoussinesqSimpleFoam > log.solver 2>&1 && foamToVTK -latestTime > log.vtk 2>&1",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=90)
    if proc.returncode != 0:
      solver_log = ""
      for lname in ("log.solver", "log.topoSet", "log.blockMesh"):
        lp = case_dir / lname
        if lp.is_file():
          solver_log = lp.read_text(encoding="utf-8")[-800:]
          break
      return {
        "status": "indeterminate",
        "reason": f"openfoam-run-failed (rc={proc.returncode}): {solver_log or proc.stderr}",
        "solver": "OpenFOAM-v2606",
      }

    probes = _parse_probe_temperatures(case_dir / "postProcessing" / "probes" / "0" / "T")
    if len(probes) < 5:
      return {
        "status": "indeterminate",
        "reason": "openfoam-probes-missing",
        "solver": "OpenFOAM-v2606",
      }

    inlet_temps = probes[:3]
    rack_out_c = probes[3]
    return_c = probes[4]
    max_rack_inlet_c = round(max(inlet_temps), 2)
    avg_rack_inlet_c = round(sum(inlet_temps) / len(inlet_temps), 2)
    denom = max(return_c - supply_temp_c, 0.5)
    shi = round(max(0.0, min(1.0, (avg_rack_inlet_c - supply_temp_c) / denom)), 4)
    rhi = round(max(0.0, min(1.0, 1.0 - shi)), 4)

    vtk_dir = case_dir / "VTK"
    vtk_files = sorted(
      str(p.as_posix()) for p in vtk_dir.rglob("*") if p.is_file() and p.suffix.lower() in {".vtu", ".vtk", ".vtp"}
    ) if vtk_dir.is_dir() else []

    violations: list[dict[str, Any]] = []
    if max_rack_inlet_c > max_inlet_c or shi > max_shi:
      violations.append(
        {
          "rule": "THM-L3-CFD-HOTSPOT-001",
          "domain": "THERMAL-L3-CFD",
          "target": "data_hall_3d_cfd",
          "message": (
            f"OpenFOAM 3D CFD airflow check failed: max rack inlet {max_rack_inlet_c:.2f} C (limit {max_inlet_c:.1f} C), "
            f"SHI={shi:.3f} (limit {max_shi:.2f})."
          ),
        }
      )

    return {
      "status": "fail" if violations else "pass",
      "solver": "OpenFOAM-v2606",
      "image": OPENFOAM_IMAGE,
      "mesh_cells": 22 * 4 * 14,
      "iterations": iterations,
      "supply_temp_c": round(supply_temp_c, 2),
      "rack_inlet_probes_c": [round(v, 2) for v in inlet_temps],
      "max_rack_inlet_c": max_rack_inlet_c,
      "rack_exhaust_c": round(rack_out_c, 2),
      "crah_return_c": round(return_c, 2),
      "shi": shi,
      "rhi": rhi,
      "vtk_files": vtk_files[:3] if not use_temp else [],
      "violations": violations,
    }
  finally:
    if tmp_ctx is not None:
      tmp_ctx.cleanup()
