"""Paired 3D RANS test of a single 90° circular elbow and equal-length straight pipe.

The returned excess K is a sensitivity, not a fitting catalogue value. Smooth walls,
constant-property incompressible flow and imposed flow are common to both meshes.
"""

from dataclasses import dataclass
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from texsys.evidence import canonical_json_digest, file_digest
import subprocess

from .airflow_cfd_openfoam import OPENFOAM_IMAGE


@dataclass(frozen=True)
class BendCase:
  inside_m: float
  turn_m: float
  flow_m3_s: float
  density_kg_m3: float
  viscosity_pa_s: float
  inlet_diameters: int = 12
  outlet_diameters: int = 20
  intensity: float = 0.04

  def __post_init__(self):
    if any(type(x) not in (int, float) or not math.isfinite(x) or x <= 0 for x in vars(self).values()):
      raise ValueError("positive finite bend dimensions, fluid and operating point required")
    if self.turn_m < self.inside_m or self.turn_m > 4 * self.inside_m or self.intensity >= 1:
      raise ValueError("unsupported bend radius or turbulence intensity")
    if (
      type(self.inlet_diameters) is not int
      or type(self.outlet_diameters) is not int
      or self.inlet_diameters < 6
      or self.outlet_diameters < 10
      or self.reynolds < 10000
    ):
      raise ValueError("straight sections too short or outside turbulent model range")

  @property
  def length_m(self):
    return self.inside_m * (self.inlet_diameters + self.outlet_diameters) + self.turn_m * math.pi / 2

  @property
  def velocity(self):
    return self.flow_m3_s / (math.pi * self.inside_m**2 / 4)

  @property
  def reynolds(self):
    return self.density_kg_m3 * self.velocity * self.inside_m / self.viscosity_pa_s


def _vector(values):
  return "(" + " ".join(str(x) for x in values) + ")"


def _mesh(case: BendCase, n: int, bent: bool):
  """O-grid with a square core, four graded radial blocks and four successive bend sectors."""
  if type(n) is not int or not 4 <= n <= 18 or type(bent) is not bool:
    raise ValueError("invalid bend refinement or geometry choice")
  d, r = case.inside_m, case.turn_m
  a, b = d * 0.195, d / (2 * math.sqrt(2))
  cross = [(y * p, z * p) for p in (a, b) for y, z in ((-1, -1), (1, -1), (1, 1), (-1, 1))]

  # X is the inlet direction, Y the final direction. Local N and Z form the cross-section plane.
  def point(u, v, s):
    if not bent or s < 0:
      return (s, u, v)
    theta = min(s / r, math.pi / 2)
    return ((r - u) * math.sin(theta), r - (r - u) * math.cos(theta) + max(0, s - r * math.pi / 2), v)

  distance = r * math.pi / 2
  stations = [-case.inlet_diameters * d, *[distance * i / 4 for i in range(5)], distance + case.outlet_diameters * d]
  counts = [n * case.inlet_diameters, *([max(3, round(distance / d * n * 0.5))] * 4), n * case.outlet_diameters]
  faces = [[0, 1, 2, 3], *[[i, i + 4, (i + 1) % 4 + 4, (i + 1) % 4] for i in range(4)]]
  coords = []
  arcs = []
  blocks = []
  walls = []
  for k, s in enumerate(stations):
    base = 8 * k
    coords.extend(_vector(point(y, z, s)) for y, z in cross)
    for i, (y, z) in enumerate([(0, -d / 2), (d / 2, 0), (0, d / 2), (-d / 2, 0)]):
      arcs.append(f"arc {base + 4 + i} {base + 4 + (i + 1) % 4} {_vector(point(y, z, s))}")
    if k == len(stations) - 1:
      break
    if bent and 1 <= k <= 4:
      for i, (y, z) in enumerate(cross):
        mid = _vector(point(y, z, (s + stations[k + 1]) / 2))
        arcs.append(f"arc {base + i} {base + i + 8} {mid}")
    for i, face in enumerate(faces):
      ids = [base + offset + v for offset in (0, 8) for v in face]
      sizes = (n + int(i != 0), n, counts[k])
      grade = (0.14 if i else 1, 1, 1)
      blocks.append(f"hex {_vector(ids)} {_vector(sizes)} simpleGrading {_vector(grade)}")
      if i:
        walls.append(_vector([ids[j] for j in (1, 2, 6, 5)]))
  inlet = " ".join(_vector(reversed(f)) for f in faces)
  outlet = " ".join(_vector(i + 8 * (len(stations) - 1) for i in f) for f in faces)
  return f"""scale 1;
vertices ({" ".join(coords)});
blocks ({" ".join(blocks)});
edges ({" ".join(arcs)});
boundary
(
 inlet {{type patch; faces ({inlet});}}
 outlet {{type patch; faces ({outlet});}}
 wall {{type wall; faces ({" ".join(walls)});}}
);
mergePatchPairs ();
"""


def prepare(directory: Path, case: BendCase, *, bent: bool, refinement: int, steps: int):
  if type(steps) is not int or steps < 10 or steps % 10:
    raise ValueError("iterations must be a positive multiple of ten")
  if directory.exists() and any(directory.iterdir()):
    raise ValueError("fresh run directory required")

  def put(name, content, kind="dictionary"):
    path = directory / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
      f"FoamFile\n{{\nversion 2.0; format ascii; class {kind}; object {path.name};\n}}\n" + content + "\n"
    )

  put("system/blockMeshDict", _mesh(case, refinement, bent))
  put(
    "constant/transportProperties",
    f"transportModel Newtonian;\nnu [0 2 -1 0 0 0 0] {case.viscosity_pa_s / case.density_kg_m3};",
  )
  put("constant/turbulenceProperties", "simulationType RAS; RAS {RASModel kOmegaSST; turbulence on; printCoeffs on;}")
  velocity = case.velocity
  k = 1.5 * (velocity * case.intensity) ** 2
  omega = k**0.5 / (0.09**0.25 * 0.07 * case.inside_m)

  def initial(name, dims, x, inlet, outlet, wall):
    put(
      "0/" + name,
      f"""dimensions [{dims} 0 0 0 0];
internalField uniform {x};
boundaryField
{{
 inlet {{ {inlet} }}
 outlet {{ {outlet} }}
 wall {{ {wall} }}
}}""",
      "volVectorField" if name == "U" else "volScalarField",
    )

  zero = "type zeroGradient;"
  initial("p", "0 2 -2", 0, zero, "type fixedValue; value uniform 0;", zero)
  initial(
    "U",
    "0 1 -1",
    f"({velocity} 0 0)",
    f"type flowRateInletVelocity; volumetricFlowRate constant {case.flow_m3_s}; value uniform ({velocity} 0 0);",
    zero,
    "type noSlip;",
  )
  for name, dims, x, wall in (("k", "0 2 -2", k, "kqRWallFunction"), ("omega", "0 0 -1", omega, "omegaWallFunction")):
    initial(name, dims, x, f"type fixedValue; value uniform {x};", zero, f"type {wall}; value uniform {x};")
  calc = "type calculated; value uniform 0;"
  initial("nut", "0 2 -1", 0, calc, calc, "type nutkWallFunction; value uniform 0;")
  put(
    "system/fvSchemes",
    """
ddtSchemes {default steadyState;}
gradSchemes {default Gauss linear; grad(U) cellLimited Gauss linear 1;}
divSchemes
{
  default none;
  div(phi,U) bounded Gauss linearUpwind grad(U);
  div(phi,k) bounded Gauss upwind;
  div(phi,omega) bounded Gauss upwind;
  div((nuEff*dev2(T(grad(U))))) Gauss linear;
}
laplacianSchemes {default Gauss linear corrected;}
interpolationSchemes {default linear;}
snGradSchemes {default corrected;}
wallDist {method meshWave;}
""",
  )
  put(
    "system/fvSolution",
    """
solvers
{
 p {solver GAMG; tolerance 1e-9; relTol 0.04; smoother GaussSeidel; }
 "(U|k|omega)" {solver smoothSolver; smoother symGaussSeidel; tolerance 1e-9; relTol 0.1;}
}
SIMPLE {nNonOrthogonalCorrectors 0;}
relaxationFactors
{
 fields {p 0.3;}
 equations {U 0.72; k 0.7; omega 0.7;}
}
""",
  )
  functions = []
  for face in ("inlet", "outlet"):
    for field, op in (("p", "areaAverage"), ("phi", "sum")):
      functions.append(f"""{face}_{field}
{{
  type surfaceFieldValue; libs (fieldFunctionObjects); writeControl timeStep; writeInterval 10;
  regionType patch; name {face}; operation {op}; fields ({field}); writeFields false;
}}""")
  put(
    "system/controlDict",
    f"""
application simpleFoam;
startFrom startTime;
startTime 0;
stopAt endTime;
endTime {steps};
deltaT 1;
writeControl timeStep;
writeInterval {steps};
writeFormat ascii;
writePrecision 11;
writeCompression off;
timeFormat general;
timePrecision 8;
runTimeModifiable false;
functions
{{
 {" ".join(functions)}
 wallDistance {{type yPlus; libs (fieldFunctionObjects); writeControl writeTime;}}
}}
""",
  )


def execute(directory: Path):
  """Run against the already provisioned digest, with networking disabled."""
  cmd = """set -e
blockMesh > log.block 2>&1
checkMesh > log.mesh 2>&1
simpleFoam > log.solve 2>&1
foamToVTK -fields '(U p)' -no-point-data -ascii -latestTime > log.vtk 2>&1
"""
  run = subprocess.run(
    [
      "podman",
      "run",
      "--rm",
      "--network=none",
      "--pull=never",
      "--cpus=2",
      "-v",
      f"{directory.resolve()}:/case",
      "-w",
      "/case",
      OPENFOAM_IMAGE,
      "bash",
      "-lc",
      cmd,
    ],
    text=True,
    capture_output=True,
    timeout=1800,
  )
  if run.returncode:
    logs = [
      (directory / log).read_text()[-650:]
      for log in ("log.block", "log.mesh", "log.solve", "log.vtk")
      if (directory / log).exists()
    ]
    raise RuntimeError("OpenFOAM execution failed: " + run.stderr[-600:] + "\n" + "\n".join(logs[-1:]))


def _patch_totals(path):
  """Integrate flux and mass-flux-weighted total pressure directly from exported end faces."""
  import xml.etree.ElementTree as xml
  import numpy as np

  node = xml.parse(path).find("./PolyData/Piece")
  arrays = {
    v.get("Name"): np.fromstring(v.text, sep=" ", dtype=int if "Int" in v.get("type") else float)
    for v in node.iter("DataArray")
  }
  n = int(node.get("NumberOfPolys"))
  xyz = arrays["Points"].reshape(-1, 3)
  ids = arrays["connectivity"].reshape(n, 4)
  if (
    not np.array_equal(arrays["offsets"], np.arange(1, n + 1) * 4)
    or ids.min() < 0
    or ids.max() >= len(xyz)
    or any(not np.isfinite(a).all() for a in arrays.values())
  ):
    raise ValueError("invalid boundary field")
  a, b, c, d = (xyz[ids[:, i]] for i in range(4))
  normals = np.cross(c - a, d - b) / 2
  area = np.linalg.norm(normals, axis=1)
  velocity = arrays["U"].reshape(n, 3)
  p = arrays["p"]
  flux = (velocity * normals).sum(axis=1)
  if area.min() <= 0 or not (np.all(flux > 0) or np.all(flux < 0)):
    raise ValueError("degenerate or reversed end flow")
  kinetic = 0.5 * (velocity * velocity).sum(axis=1)
  return dict(
    area_m2=float(area.sum()),
    flow_m3_s=float(flux.sum()),
    pressure_m2_s2=float(np.average(p, weights=area)),
    total_m2_s2=float(np.average(p + kinetic, weights=flux)),
  )


def _monitor(folder, name, steps):
  import numpy as np

  paths = list((folder / "postProcessing" / name / "0").glob("*.dat"))
  if len(paths) != 1:
    raise ValueError("missing boundary monitor " + name)
  values = np.loadtxt(paths[0], ndmin=2)
  if (
    len(values) < 6
    or not np.isfinite(values).all()
    or values.shape[1] != 2
    or not np.array_equal(values[:, 0], np.arange(10, steps + 1, 10))
  ):
    raise ValueError("incomplete boundary monitor " + name)
  return values[:, 1]


def inspect_run(directory, case, *, steps, bent, refinement):
  """Require physically consistent fields before inferring a local resistance."""
  import re
  import numpy as np

  with TemporaryDirectory() as staged:
    check = Path(staged)
    prepare(check, case, bent=bent, refinement=refinement, steps=steps)
    for file in check.rglob("*"):
      if file.is_file() and file_digest(file) != file_digest(directory / file.relative_to(check)):
        raise ValueError("stale solver input " + str(file.relative_to(check)))
  mesh = (directory / "log.mesh").read_text()
  raw = (directory / "log.solve").read_text()

  def find(text, pattern):
    match = re.search(pattern, text)
    if not match:
      raise ValueError("missing solver observation " + pattern)
    return match.group(1)

  if "Mesh OK." not in mesh or not raw.rstrip().endswith("End"):
    raise ValueError("mesh or solver did not complete")
  cells = int(find(mesh, r"\bcells:\s+(\d+)"))
  volume = float(find(mesh, r"Total volume = (\S+?)\. "))
  body = raw.rsplit(f"\nTime = {steps}\n", 1)
  if len(body) != 2:
    raise ValueError("incomplete solver history")
  residuals = {k: float(v) for k, v in re.findall(r"Solving for (\w+), Initial residual = ([^,]+)", body[1])}
  if set(residuals) != {"Ux", "Uy", "Uz", "p", "omega", "k"} or not all(
    math.isfinite(v) and 0 <= v < 1e-5 for v in residuals.values()
  ):
    raise ValueError(f"residual convergence: {residuals}")
  line = find(body[1], r"patch wall y\+ : (.+)")
  y_plus = {k: float(v) for k, v in re.findall(r"(min|max|average) = ([^,\s]+)", line)}
  if set(y_plus) != {"min", "average", "max"} or not 10 <= y_plus["min"] <= y_plus["average"] <= y_plus["max"] < 350:
    raise ValueError(f"wall resolution: {y_plus}")
  ends = {}
  mass_error = 0.0
  pdiff = 0
  for patch, sign in (("inlet", -1), ("outlet", 1)):
    p = _monitor(directory, patch + "_p", steps)
    flow = _monitor(directory, patch + "_phi", steps)
    pdiff = pdiff - sign * p
    fields = _patch_totals(directory / f"VTK/case_{steps}/boundary/{patch}.vtp")
    if (
      abs(fields["flow_m3_s"] / flow[-1] - 1) > 1.0e-4
      or abs(fields["pressure_m2_s2"] - p[-1]) > 1.0e-4 * case.velocity**2
    ):
      raise ValueError("field and independent boundary monitor disagree")
    mass_error = max(mass_error, float(np.max(np.abs(sign * flow[-6:] / case.flow_m3_s - 1))))
    ends[patch] = fields
  factor = 0.5 * case.velocity**2
  drift = float(np.ptp(pdiff[-6:]) / factor)
  if mass_error > 2.0e-6 or drift > 2.0e-5:
    raise ValueError(f"conservation or pressure drift: {mass_error}, {drift}")
  expected = math.pi / 4 * case.inside_m**2
  area_error = abs(ends["inlet"]["area_m2"] / expected - 1)
  volume_error = abs(volume / (case.length_m * expected) - 1)
  total = ends["inlet"]["total_m2_s2"] - ends["outlet"]["total_m2_s2"]
  if (
    not 0 < total < 10 * factor
    or max(area_error, volume_error) > 0.03
    or abs(ends["inlet"]["area_m2"] / ends["outlet"]["area_m2"] - 1) > 1e-5
  ):
    raise ValueError("geometry or energy mismatch")
  return dict(
    case_digest=canonical_json_digest(vars(case)),
    bent=bent,
    refinement=refinement,
    steps=steps,
    cells=cells,
    volume_m3=volume,
    volume_error=volume_error,
    area_error=area_error,
    ends=ends,
    residuals=residuals,
    wall_y_plus=y_plus,
    flow_error=mass_error,
    pressure_drift=drift,
    static_drop_pa=float(pdiff[-1]) * case.density_kg_m3,
    total_drop_pa=total * case.density_kg_m3,
    dynamic_pa=factor * case.density_kg_m3,
    k_total=total / factor,
  )


def paired_excess(elbow, straight):
  if (
    elbow["bent"] is not True
    or straight["bent"] is not False
    or any(elbow[k] != straight[k] for k in ("case_digest", "refinement", "cells", "steps", "dynamic_pa"))
    or abs(elbow["ends"]["inlet"]["area_m2"] / straight["ends"]["inlet"]["area_m2"] - 1) > 1.0e-6
  ):
    raise ValueError("bend and reference not paired")
  value = elbow["k_total"] - straight["k_total"]
  if not math.isfinite(value) or value <= 0:
    raise ValueError("excess loss is not identified")
  return value
