"""L3 3D Data-Hall Cold/Hot Aisle Buoyancy Airflow CFD runner via OpenFOAM v2606 (Podman)."""

from __future__ import annotations

import math
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from texsys.evidence import canonical_digest, file_digest

OPENFOAM_DIGEST = "sha256:1d382c2fcc6084f6431cf404d1661120fba7a334815073e50b171502918a810a"
OPENFOAM_IMAGE = f"docker.io/microfluidica/openfoam@{OPENFOAM_DIGEST}"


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
  refinement: int = 1,
  relaxation: str = "original",
) -> None:
  """Generate a deterministic 3D data-hall slice case for OpenFOAM buoyantBoussinesqSimpleFoam."""
  t_sup_k = supply_temp_c + 273.15
  # Volumetric heat rate q / (rho * cp) [K/s] for rack heat-rejection zone (1.2m x 1.2m x 2.0m = 2.88 m^3)
  rho_cp = 1.18 * 1005.0
  rack_vol = 1.2 * 1.2 * 2.0
  # OpenFOAM scalarSemiImplicitSource in explicit mode adds S_u [K/s] * V_cell when volumeMode = specific
  heat_source_k_per_s = rack_air_heat_w / (rho_cp * rack_vol)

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
writePrecision  12;
writeCompression off;
timeFormat      general;
timePrecision   6;
runTimeModifiable true;

functions
{{
    outletTemperature
    {{
        type surfaceFieldValue;
        libs (fieldFunctionObjects);
        regionType patch;
        writeFields false;
        log false;
        name hot_return;
        operation weightedAverage;
        weightField phi;
        fields (T);
        writeControl timeStep;
        writeInterval 1;
    }}
    outletFlow
    {{
        type surfaceFieldValue;
        libs (fieldFunctionObjects);
        regionType patch;
        writeFields false;
        log false;
        name hot_return;
        operation sum;
        fields (phi);
        writeControl timeStep;
        writeInterval 1;
    }}
    probes
    {{
        type            probes;
        libs            (sampling);
        writeControl    timeStep;
        writeInterval   1;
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
        value           uniform (0 0 {supply_velocity_m_s});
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

  # The previous 14 layers over 3.6 m injected heat into 2.96229 m³, not 2.88 m³.
  # Align both 0.2 m and 2.2 m faces to cell boundaries at every refinement.
  mesh = files["system/blockMeshDict"]
  for nx in (7, 6, 9):
    mesh = mesh.replace(f"({nx} 4 14)", f"({nx * refinement} {4 * refinement} {18 * refinement})")
  files["system/blockMeshDict"] = mesh
  if relaxation == "damped":
    files["system/fvSolution"] = (files["system/fvSolution"].replace("p_rgh 0.3;", "p_rgh 0.17;")
                                  .replace("U 0.5; T 0.5;", "U 0.25; T 0.30;")
                                  .replace("relTol          0.05", "relTol          0.005"))
  elif relaxation != "original":
    raise ValueError("Unknown SIMPLE relaxation profile")
  for rel, content in files.items():
    target = case_dir / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")


def _observations(path: Path, count: int, step: int) -> list[float]:
  """Do not merge different iteration numbers, shift channels or drop divergent probes."""
  rows = [row for row in path.read_text().splitlines() if row.strip() and not row.lstrip().startswith("#")]
  if not rows:
    raise ValueError("missing-observations")
  values = [float(x) for x in rows[-1].split()]
  if len(values) != count + 1 or values[0] != step or not all(math.isfinite(x) for x in values):
    raise ValueError("incomplete-or-stale-observations")
  return values[1:]


_PROBE_LOCATIONS = ((1.3, 0.6, 0.5), (1.3, 0.6, 1.2), (1.3, 0.6, 1.9), (2.8, 0.6, 1.2), (3.6, 0.6, 3.4))


def _field_values(raw: str, count: int, *, labels: bool = False) -> list:
  """Read ASCII OpenFOAM arrays with a declared count. Never sum a truncated list."""
  match = re.search(r"\n(\d+)\s*\(\s*([^()]+?)\s*\)", raw)
  if match is None or int(match[1]) != count:
    raise ValueError("wrong-field-count")
  data = [int(x) if labels else float(x) for x in match[2].split()]
  if len(data) != count or not all(math.isfinite(x) for x in data):
    raise ValueError("incomplete-field")
  return data


def _patch(raw: str, key: str) -> str:
  blocks = re.findall(r"\b" + key + r"\s*\{([^{}]+)\}", raw)
  if len(blocks) != 1:
    raise ValueError("missing-or-ambiguous-patch-" + key)
  return blocks[0]


def _sample_cells(r, locations, probes, temperatures, *, duct):
  """OpenFOAM's fixed cell probes can lie on an internal face or edge."""
  blocks = [(0., 1.4, 7)] if duct else [(0., 1.4, 7), (1.4, 2.6, 6), (2.6, 4.8, 9)]

  def adjacent(fraction, count):
    u = fraction * count
    return {k for k in (math.floor(u-1e-8), math.floor(u+1e-8)) if 0 <= k < count}

  candidates = []
  for (x, y, z), temp in zip(locations, probes, strict=True):
    offset = 0
    points = set()
    for low, high, nx in blocks:
      if low <= x <= high:
        for k in adjacent(z / 3.6, 18*r):
          for j in adjacent(y / 1.2, 4*r):
            for i in adjacent((x-low)/(high-low), nx*r):
              points.add(offset + i + nx*r*(j + 4*r*k))
      offset += nx*4*18*r**3
    hits = sorted(i for i in points if abs((temp+273.15)-temperatures[i]) <= 1e-6)
    if not hits:
      raise ValueError("probe-temperature-does-not-match-cell")
    candidates.append(hits)
  return candidates


def _boundary_flux(case: Path, step: int, refinement: int, flow: float, mixed_k: float, supplied: float,
                   *, duct: bool = False, samples=None) -> dict:
  """The steady slice has one prescribed inlet and a zero-gradient thermal outlet.

  Resolve the signs on each face before relying on a net heat balance. An inward
  outlet face has no prescribed inlet temperature in this particular model.
  """
  mesh = case / "constant/polyMesh"
  files = [mesh / "boundary", mesh / "owner", case / str(step) / "T", case / str(step) / "phi",
           case / "log.topoSet", case / "log.solver", case / "postProcessing/probes/0/T",
           *(case / f"postProcessing/{name}/0/surfaceFieldValue.dat" for name in ("outletTemperature", "outletFlow"))]
  before = {p.relative_to(case).as_posix(): file_digest(p) for p in files}
  boundary, owner, temp, phi, zones = (p.read_text() for p in files[:5])
  nx = 7 if duct else 22
  cells = nx * 4 * 18 * refinement**3
  # Three internal faces per cell less one half of all boundary faces.
  first = 3 * cells - (nx*4 + nx*18 + 4*18) * refinement**2
  counts = (28, 28, 396) if duct else (28, 36, 1048)
  count_faces = tuple(q*refinement**2 for q in counts)
  owners = _field_values(owner, first+sum(count_faces), labels=True)
  if min(owners) < 0 or max(owners) >= cells:
    raise ValueError("invalid-face-owner")
  selected = re.findall(r"cellZoneSet rackZone now size (\d+)", zones)
  if selected != [str((336 if duct else 240)*refinement**3)]:
    raise ValueError("wrong-heated-cell-count")
  t = _field_values(temp.partition("internalField")[2].partition("boundaryField")[0], cells)
  if min(t) <= 0 or not re.search(r"type\s+zeroGradient\s*;", _patch(temp, "hot_return")):
    raise ValueError("unsupported-temperature-field")
  hits = _sample_cells(refinement, *samples, t, duct=duct) if samples is not None else None
  rates, weighted = {}, 0.0
  for patch, count in zip(("cold_supply", "hot_return", "walls"), count_faces, strict=True):
    info = _patch(boundary, patch)
    if re.findall(r"nFaces\s+(\d+)\s*;", info) != [str(count)] or re.findall(r"startFace\s+(\d+)\s*;", info) != [str(first)]:
      raise ValueError("wrong-boundary-face-range-" + patch)
    record = _patch(phi.partition("boundaryField")[2], patch)
    const = re.search(r"value\s+uniform\s+([^;\s]+)\s*;", record)
    if const:
      q = [float(const[1])] * count
      if not math.isfinite(q[0]):
        raise ValueError("invalid-uniform-flux")
    else:
      q = _field_values(record, count)
    rates[patch] = q
    if patch == "hot_return":
      weighted = math.fsum(v*t[owners[first+j]] for j,v in enumerate(q))
    first += count
  actual_in = -math.fsum(rates["cold_supply"])
  actual_out = math.fsum(rates["hot_return"])
  back = math.fsum(max(-v, 0.) for v in rates["hot_return"])
  if (max(rates["cold_supply"]) >= 0 or any(abs(v)>1e-12 for v in rates["walls"])
      or not math.isclose(supplied,actual_in,rel_tol=1e-8,abs_tol=1e-10)
      or not math.isclose(flow,actual_out,rel_tol=1e-8,abs_tol=1e-10)):
    raise ValueError("signed-face-flow-mismatch")
  if actual_out <= 0 or not math.isclose(weighted / actual_out, mixed_k, rel_tol=0., abs_tol=1e-6):
    raise ValueError("signed-face-temperature-mismatch")
  if any(file_digest(case / k) != value for k,value in before.items()):
    raise ValueError("changed-output-during-review")
  return {"in_m3_s":actual_in, "net_out_m3_s":actual_out, "gross_out_m3_s":actual_out+back,
          "return_backflow_m3_s":back, "backflow_faces":sum(v < 0 for v in rates["hot_return"]),
          "unbound_backflow":back > 1e-12, "outlet_face_count":count_faces[1], "face_weighted_k":weighted/actual_out,
          "heated_cells":int(selected[0]), "field_digests":before, "matching_probe_cells":hits}


def _observed_solution(case_dir: Path, step: int, *, expected=_PROBE_LOCATIONS) -> tuple[list[float], float, float]:
  out = case_dir / "postProcessing"
  path = out / "probes/0/T"
  rows = re.findall(r"^#\s*Probe\s+(\d+)\s+\(([^()]+)\)\s*$", path.read_text(), re.M)
  locations = [(int(i), tuple(float(q) for q in xyz.split())) for i,xyz in rows]
  if locations != list(enumerate(expected)):
    raise ValueError("missing-or-shifted-probe-locations")
  probes = _observations(path, len(locations), step)
  t_out, = _observations(out / "outletTemperature/0/surfaceFieldValue.dat", 1, step)
  flow, = _observations(out / "outletFlow/0/surfaceFieldValue.dat", 1, step)
  if min(*probes, t_out, flow) <= 0:
    raise ValueError("out-of-domain-observations")
  return [value - 273.15 for value in probes], t_out, flow


def _residuals(log: str) -> dict[str, Any]:
  last = log.rsplit("\nTime = ", 1)[-1]
  rows = re.findall(r"Solving for (\w+), Initial residual = (\S+), Final residual = (\S+),", last)
  initial = {name: float(start) for name, start, _ in rows}
  final = {name: float(end) for name, _, end in rows}
  continuity = re.search(r"continuity errors : sum local = (\S+), global = (\S+),", last)
  converged = (
    set(initial) >= {"Ux", "Uy", "Uz", "T", "p_rgh"}
    and all(math.isfinite(x) and 0 <= x <= 1e-4 for x in [*initial.values(), *final.values()])
    and continuity is not None and abs(float(continuity[2])) <= 1e-4 and abs(float(continuity[1])) <= 1e-4
  )
  return {
    "converged": converged, "initial": initial, "final": final,
    "continuity_local": float(continuity[1]) if continuity else None,
    "continuity_global": float(continuity[2]) if continuity else None,
  }


def run_l3_airflow_cfd(
  study: dict[str, Any], air_state: dict[str, Any], *, output_dir: Path | None = None,
) -> dict[str, Any]:
  """Compare the room against the input deck alone. Never use as the engineering gate."""
  result = _solve(study, air_state, output_dir=output_dir, duct=False, bind_samples=False)
  return {**result, "criteria": "project-only", "engineering_release": False}


def run_qualified_airflow_cfd(study, air_state, *, output_dir=None):
  """Apply the intersection of the project and INV-THM-005 to the room."""
  return _qualified(study, air_state, output_dir=output_dir, duct=False)


def run_hotspot_verification(study, air_state, *, output_dir=None):
  """Numerical regression only. No project field can select this alternative geometry."""
  result = _qualified(study, air_state, output_dir=output_dir, duct=True)
  target = "verification_duct"
  if result["status"] == "indeterminate":
    result["unresolved"] = [{"target": target, "reason": result["reason"]}]
  return {**result, "scope": "synthetic-vertical-duct", "engineering_release": False}


def _qualified(study, air_state, *, output_dir, duct):
  cfg = study.get("l3_airflow_cfd") or {}
  declared = cfg.get("max_shi")
  # INV-THM-005 specifies RHI >= 0.90. In this model RHI = 1 - SHI.
  effective = min(declared, 0.10) if type(declared) in (int, float) and 0 <= declared <= 1 else None
  checked = {**study, "l3_airflow_cfd": {**cfg, "max_shi": effective}}
  result = _solve(checked, air_state, output_dir=output_dir, duct=duct)
  return {**result, "criteria": "project-and-INV-THM-005", "engineering_release": False,
          "index_limits": {"project_max_shi": declared if type(declared) in (float, int) and math.isfinite(declared) else None, "min_rhi": 0.90, "effective_max_shi": effective}}


def _solve(study, air_state, *, output_dir, duct, bind_samples=True):
  cfg = study.get("l3_airflow_cfd") or {}
  if cfg.get("image_digest") != OPENFOAM_DIGEST:
    return {"status": "indeterminate", "reason": "missing-or-mismatched-openfoam-image"}
  fields = ("supply_temp_c", "supply_velocity_m_s", "max_rack_inlet_c", "max_shi")
  load = study.get("it_load") or {}
  power, fraction, racks = (load.get(key) for key in ("total_it_kw", "liquid_cooling_fraction", "rack_count"))
  heat = air_state.get("bay_air_heat_w")
  if ("bay_air_heat_w" in cfg or type(cfg.get("iterations")) is not int or not 1 <= cfg["iterations"] <= 10000
      or any(type(x) not in (int, float) or not math.isfinite(x) for x in [power, fraction, heat, *(cfg.get(k) for k in fields)])
      or type(racks) is not int or racks < 2 or not 0 < fraction < 1 or heat <= 0 or power <= 0
      or not math.isclose(heat, 2000 * power * (1 - fraction) / racks, abs_tol=0.05000001)
      or cfg["supply_velocity_m_s"] <= 0 or min(cfg["supply_temp_c"], cfg["max_rack_inlet_c"]) <= -273.15
      or not 0 <= cfg["max_shi"] <= 1 or cfg.get("relaxation", "original") not in ("original", "damped")):
    return {"status": "indeterminate", "reason": "unbound-or-invalid-cfd-boundary"}
  from . import airflow_reference

  locations = airflow_reference.PROBES if duct else _PROBE_LOCATIONS
  target = "verification_duct" if duct else "data_hall_3d_cfd"
  runs = []
  for refinement in (1, 2, 3):
    result = _run_grid(study, air_state, output_dir=output_dir, refinement=refinement, duct=duct, bind_samples=bind_samples)
    runs.append(result)
    if result["status"] == "error" or "max_rack_inlet_c" not in result:
      return {**result, "mesh_study": runs}
  fine = dict(runs[-1])
  channels = []
  for run in runs:
    probes = run.get("rack_inlet_probes_c")
    if (not isinstance(probes, list) or len(probes) != 3
        or any(type(x) not in (int, float) or not math.isfinite(x) for x in probes)
        or max(probes) != run["max_rack_inlet_c"] or "boundary_flux" not in run):
      fine.update(status="indeterminate", reason="unbound-airflow-field", mesh_study=runs, violations=[])
      return fine
    channels.append([*probes, run["rack_exhaust_c"], run["crah_return_c"]])
  differences = [abs(a-b) for a,b in zip(channels[-2], channels[-1], strict=True)]
  delta = max(differences)
  fine.update(mesh_study=runs, last_delta_k=delta, last_probe_deltas_k=differences,
              probe_locations_m=[list(p) for p in locations],
              scope="3D steady laminar buoyant two-rack air slice, volumetric heating")
  # With insulated walls, no other inlets and nonnegative heating, the inlet boundary
  # is a lower bound. A divergent numerical iterate alone cannot establish a hotspot.
  temperature_gap = cfg["max_rack_inlet_c"] - fine["max_rack_inlet_c"]
  index_gap = cfg["max_shi"] - fine["shi"]
  index_delta = abs(fine["shi"] - runs[-2]["shi"])
  fine.update(last_delta_shi=index_delta, inlet_margin_k=temperature_gap, shi_margin=index_gap)
  if cfg["supply_temp_c"] > cfg["max_rack_inlet_c"]:
    fine.update(status="fail", violations=[{
      "rule": "THM-L3-CFD-HOTSPOT-001", "domain": "THERMAL-L3-CFD", "target": target,
      "message": "Prescribed supply already exceeds the rack inlet limit in the positive-heat adiabatic model.",
      "basis": "inlet-boundary-lower-bound",
    }])
  elif any(run["boundary_flux"].get("unbound_backflow") is not False for run in runs):
    fine.update(status="indeterminate", reason="airflow-return-backflow-without-inflow-temperature", violations=[])
  elif (not all(run["converged"] for run in runs) or delta >= 0.5
        or not all(0 <= run["shi"] <= 1 for run in runs)):
    fine.update(status="indeterminate", reason="airflow-mesh-or-residual-not-converged", violations=[])
  elif temperature_gap < -delta or index_gap < -index_delta:
    fine.update(status="fail", violations=fine["observed_exceedances"])
  elif temperature_gap <= delta or index_gap <= index_delta or any(run["observed_exceedances"] for run in runs):
    fine.update(status="indeterminate", reason="airflow-threshold-inside-error-band", violations=[])
  return fine


def _run_grid(
  study: dict[str, Any],
  air_state: dict[str, Any],
  *,
  refinement: int,
  output_dir: Path | None = None,
  duct: bool = False,
  bind_samples: bool = True,
) -> dict[str, Any]:
  """Run OpenFOAM v2606 3D steady buoyancy airflow CFD inside Podman and compute inlet hotspot & SHI/RHI."""
  if not openfoam_available():
    return {
      "status": "indeterminate",
      "reason": "openfoam-podman-image-unavailable",
      "solver": "OpenFOAM-v2606",
    }

  cfg = study.get("l3_airflow_cfd") or {}
  supply_temp_c = float(cfg["supply_temp_c"])
  supply_vel = float(cfg["supply_velocity_m_s"])
  rack_air_heat_w = float(air_state["bay_air_heat_w"])
  max_inlet_c = float(cfg["max_rack_inlet_c"])
  max_shi = float(cfg["max_shi"])
  iterations = cfg["iterations"]
  relaxation = cfg.get("relaxation", "original")

  use_temp = output_dir is None
  if use_temp:
    tmp_ctx = tempfile.TemporaryDirectory(prefix="texsys_of_cfd_")
    case_dir = Path(tmp_ctx.name) / "cfd_case"
  else:
    tmp_ctx = None
    output_dir.mkdir(parents=True, exist_ok=True)
    case_dir = Path(tempfile.mkdtemp(prefix=f"openfoam-grid{refinement}-", dir=output_dir))
  case_dir.mkdir(parents=True, exist_ok=True)

  try:
    _write_case_files(
      case_dir,
      supply_temp_c=supply_temp_c,
      supply_velocity_m_s=supply_vel,
      rack_air_heat_w=rack_air_heat_w,
      end_time=iterations, refinement=refinement, relaxation=relaxation,
    )
    locations = _PROBE_LOCATIONS
    if duct:
      from . import airflow_reference
      airflow_reference.apply_geometry(case_dir, refinement, supply_vel, rack_air_heat_w, locations)
      locations = airflow_reference.PROBES
    source_files = {p.relative_to(case_dir).as_posix(): file_digest(p) for p in sorted(case_dir.rglob("*")) if p.is_file()}
    cmd = [
      "podman",
      "run",
      "--rm",
      "--pull=never",
      "--network=none",
      "-v",
      f"{case_dir.resolve()}:/case",
      "-w",
      "/case",
      OPENFOAM_IMAGE,
      "bash",
      "-lc",
      "blockMesh > log.blockMesh 2>&1 && topoSet > log.topoSet 2>&1 && buoyantBoussinesqSimpleFoam > log.solver 2>&1 && foamToVTK -latestTime > log.vtk 2>&1",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=max(90, 0.09 * iterations))
    if proc.returncode != 0:
      solver_log = ""
      for lname in ("log.solver", "log.topoSet", "log.blockMesh"):
        lp = case_dir / lname
        if lp.is_file():
          solver_log = lp.read_text(encoding="utf-8")[-800:]
          break
      return {
        "status": "error",
        "reason": f"openfoam-run-failed (rc={proc.returncode}): {solver_log or proc.stderr}",
        "solver": "OpenFOAM-v2606",
      }

    log = (case_dir / "log.solver").read_text()
    steps = re.findall(r"^Time = (\d+)$", log, re.M)
    if not steps or not 1 <= int(steps[-1]) <= iterations or not re.search(r"^End\s*$", log, re.M):
      return {"status": "indeterminate", "reason": "openfoam-incomplete-run", "solver": "OpenFOAM-v2606"}
    completed = int(steps[-1])
    try:
      if any(file_digest(case_dir / rel) != value for rel, value in source_files.items()):
        raise ValueError("changed-solver-deck")
      probes, t_out_k, flow_out = _observed_solution(case_dir, completed, expected=locations)
      flux = _boundary_flux(case_dir, completed, refinement, flow_out, t_out_k, supply_vel * 1.4 * 1.2, duct=duct,
                            samples=(locations, probes) if bind_samples else None)
    except (ValueError, FileNotFoundError) as error:
      message = f"missing-{Path(error.filename).name}" if isinstance(error, FileNotFoundError) and error.filename else str(error)
      return {"status": "indeterminate", "reason": "missing-or-invalid-flow-observations", "message": message,
              "solver": "OpenFOAM-v2606"}

    inlet_temps = probes[:3]
    rack_out_c = probes[3]
    return_c = probes[4]
    max_rack_inlet_c = max(inlet_temps)
    avg_rack_inlet_c = sum(inlet_temps) / len(inlet_temps)
    denom = return_c - supply_temp_c
    if denom <= 0:
      return {"status": "indeterminate", "reason": "undefined-heat-index", "solver": "OpenFOAM-v2606"}
    shi = (avg_rack_inlet_c - supply_temp_c) / denom
    rhi = 1.0 - shi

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
          "target": "verification_duct" if duct else "data_hall_3d_cfd",
          "message": (
            f"OpenFOAM 3D CFD airflow check failed: max rack inlet {max_rack_inlet_c:.2f} C (limit {max_inlet_c:.1f} C), "
            f"SHI={shi:.3f} (limit {max_shi:.2f})."
          ),
        }
      )

    residuals = _residuals(log)
    t_sup_k = supply_temp_c + 273.15
    flow_in = supply_vel * 1.4 * 1.2
    heat_out = 1.18 * 1005.0 * flow_out * (t_out_k - t_sup_k)
    mass_error = abs(flow_out / flow_in - 1.0)
    energy_error = abs(heat_out / rack_air_heat_w - 1.0)
    converged = residuals["converged"] and mass_error < 1e-3 and energy_error < 0.01 and not flux["unbound_backflow"]
    return {
      "status": ("fail" if violations else "pass") if converged else "indeterminate",
      "observed_exceedances": violations, "boundary_flux": flux,
      "residuals": residuals, "mass_relative_error": mass_error, "heat_relative_error": energy_error,
      "mesh_refinement": refinement, "heat_in_w": rack_air_heat_w, "heat_out_w": heat_out,
      "iterations_completed": completed, "relaxation": relaxation, "case_files": source_files,
      "case_digest": canonical_digest(source_files), "flow_in_m3_s": flow_in, "flow_out_m3_s": flow_out,
      "outlet_flux_weighted_k": t_out_k, "converged": converged,
      "solver": "OpenFOAM-v2606",
      "image": OPENFOAM_IMAGE,
      "mesh_cells": (7 if duct else 22) * 4 * 18 * refinement**3,
      "iterations": iterations,
      "supply_temp_c": round(supply_temp_c, 2),
      "rack_inlet_probes_c": inlet_temps,
      "max_rack_inlet_c": max_rack_inlet_c,
      "rack_exhaust_c": rack_out_c,
      "crah_return_c": return_c,
      "shi": shi,
      "rhi": rhi,
      "vtk_files": vtk_files[:3] if not use_temp else [],
      "violations": violations if converged else [],
    }
  finally:
    if tmp_ctx is not None:
      tmp_ctx.cleanup()
