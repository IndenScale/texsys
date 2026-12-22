"""从单排原生放置与分热构造启动试算。计算域只代表两柜局部的等效空气体积。"""

from itertools import product
import math
from pathlib import Path

from texsys.evidence import canonical_digest

UNITS = {
  "supply": "m³/s",
  "supply_temperature": "°C",
  "aisle_front": "m",
  "aisle_back": "m",
  "ceiling": "m",
  "density": "kg/m³",
  "specific_heat": "J/(kg·K)",
  "viscosity": "m²/s",
  "expansion": "1/K",
  "prandtl": "1",
  "turbulent_prandtl": "1",
  "intensity": "1",
  "mixing_ratio": "1",
  "gravity": "m/s²",
}
SOLVER = "buoyantBoussinesqPimpleFoam"
END = 12
TRIALS = {
  "coarse": (1, 0.02, "room"),
  "medium": (2, 0.02, "room"),
  "fine": (3, 0.02, "room"),
  "long-step": (2, 0.04, "room"),
  "short-step": (2, 0.01, "room"),
  "four-corrections": (2, 0.01, "room"),
  "cold-return": (2, 0.02, "supply"),
}
LIMITS = {
  "mass_fraction": 0.001,
  "storage_advection_fraction": 0.01,
  "final_residual": 1e-4,
  "courant": 1.0,
  "probe_delta_k": 0.5,
}


def number(value):
  if type(value) not in (float, int) or not math.isfinite(value):
    raise ValueError("non-finite or non-numeric air input")
  return value


def air_input(doc, cfg, source_digest):
  if (
    cfg["kind"] != "texsys.row.air-trial"
    or cfg["schema_version"] != 1
    or cfg["basis"] != "synthetic"
    or not cfg["source"]
    or not cfg["scope"]
    or set(cfg["parameters"]) != set(UNITS)
  ):
    raise ValueError("unsupported air trial")
  props = {}
  for key, unit in UNITS.items():
    spec = cfg["parameters"][key]
    v = number(spec["value"])
    if (
      unit != spec["unit"]
      or not spec["source"]
      or spec["uncertainty"] is not None
      or spec["tolerance"] is not None
      or (v <= 0 and key != "supply_temperature")
    ):
      raise ValueError(f"unsupported air basis: {key}")
    props[key] = v
  room = number(doc["site_conditions"]["room_air_temp_c"])
  if min(room, props["supply_temperature"]) <= -273.15 or max(props["intensity"], props["mixing_ratio"]) >= 1:
    raise ValueError("invalid absolute temperature or turbulence")
  zones = []
  for rack in doc["racks"]:
    matches = [p for p in doc["placements"] if p["id"] == rack["placement_id"] and p["category"] == "rack"]
    if len(matches) != 1:
      raise KeyError(f"{rack['id']} rack placement")
    p = matches[0]
    dims = [number(x) for x in p["size_m"]]
    origin = [number(x) for x in p["origin_m"]]
    frac = number(rack["liquid_cooling_fraction"])
    power = number(rack["power_kw"])
    if len(dims) != 3 or len(origin) != 3 or min(dims) <= 0 or not 0 <= frac < 1 or power <= 0:
      raise ValueError(f"{rack['id']} invalid heat source")
    zones.append(
      {
        "rack": rack["id"],
        "placement": p["id"],
        "origin_m": origin,
        "size_m": dims,
        "heat_w": power * (1 - frac) * 1000,
        "volume_m3": math.prod(dims),
      }
    )
  if len(zones) != 2 or len({z["rack"] for z in zones}) != 2:
    raise ValueError("expected two distinct racks")
  a, b = sorted(zones, key=lambda z: z["origin_m"][0])
  x, y, z = a["origin_m"]
  w, d, h = a["size_m"]
  if (
    z != 0
    or b["origin_m"][1:] != [y, z]
    or b["size_m"][1:] != [d, h]
    or x + w >= b["origin_m"][0]
    or h >= props["ceiling"]
    or h <= 1.9
    or props["aisle_front"] <= 0.1
    or props["aisle_back"] <= 0.1
  ):
    raise ValueError("outside two-rack aligned fluid domain")
  coords = [
    [x, x + w, b["origin_m"][0], b["origin_m"][0] + b["size_m"][0]],
    [y - props["aisle_front"], y, y + d, y + d + props["aisle_back"]],
    [0, h, props["ceiling"]],
  ]
  probes = {
    f"{r['rack']}/{side}/{level}": [r["origin_m"][0] + r["size_m"][0] / 2, at, level]
    for r in (a, b)
    for side, at, levels in (("intake", y - 0.1, (0.5, 1.2, 1.9)), ("rear", y + d + 0.1, (1.2,)))
    for level in levels
  }
  case = {
    "frame": doc["frame"],
    "design_digest": canonical_digest(doc),
    "source_digest": source_digest,
    "trial_digest": canonical_digest(cfg),
    "zones": [a, b],
    "axes_m": coords,
    "probes_m": probes,
    "probe_order": list(probes),
    "params": props,
    "return_c": room,
    "end_s": END,
    "matrix": {name: list(t) for name, t in TRIALS.items()},
    "limits": LIMITS,
    "outer_correctors": {name: 4 if name == "four-corrections" else 2 for name in TRIALS},
    "solver": SOLVER,
    "basis": cfg["basis"],
    "scope": cfg["scope"],
  }
  return {
    **case,
    "input_digest": canonical_digest(case),
    "executed": False,
    "engineering_release": False,
    "status": "indeterminate",
    "required": [
      "封闭机房流体域及障碍物",
      "设备风机曲线与风阻",
      "实测送风、回风与泄漏边界",
      "物性、载荷及测点不确定度",
      "数值独立性与现场测温验证",
    ],
  }


def vector(values):
  return "(" + " ".join(f"{v:.14g}" for v in values) + ")"


def mesh(axes, r):
  pts = list(product(*axes))
  # Face loops are outward in the S2-Hall coordinate system.
  patches = {"cold_supply": [], "hot_return": [], "walls": []}
  blocks = []
  for i, j, k in product(range(3), range(3), range(2)):
    vs = [
      pts.index((axes[0][i + u], axes[1][j + v], axes[2][k + w]))
      for w in [0, 1]
      for u, v in ((0, 0), (1, 0), (1, 1), (0, 1))
    ]
    zone = f"rack{i // 2}" if j == 1 and k == 0 and i != 1 else ""
    counts = vector([r * n for n in ((3, 1, 3)[i], (7, 6, 9)[j], (12, 5)[k])])
    blocks.append(f"hex {vector(vs)} {zone} {counts} simpleGrading (1 1 1)")
    for exposed, face, patch in (
      (i == 0, (0, 4, 7, 3), "walls"),
      (i == 2, (1, 2, 6, 5), "walls"),
      (j == 0, (0, 1, 5, 4), "walls"),
      (j == 2, (3, 7, 6, 2), "walls"),
      (k == 0, (0, 3, 2, 1), "cold_supply" if j == 0 else "walls"),
      (k == 1, (4, 5, 6, 7), "hot_return" if j == 2 else "walls"),
    ):
      if exposed:
        patches[patch].append(vector([vs[n] for n in face]))
  boundary = "".join(
    f"{p} {{ type {'wall' if p == 'walls' else 'patch'}; faces ({' '.join(fs)}); }}\n" for p, fs in patches.items()
  )
  return f"""scale 1;
vertices ({" ".join(map(vector, pts))});
blocks ({" ".join(blocks)});
edges ();
boundary ({boundary});
mergePatchPairs ();
"""


def write_deck(path: Path, plan, trial):
  r, dt, back = plan["matrix"][trial]
  p = plan["params"]

  def save(name, body, kind="dictionary"):
    f = path / name
    f.parent.mkdir(exist_ok=True, parents=True)
    f.write_text(f"FoamFile\n{{ version 2.0; format ascii; class {kind}; object {f.name}; }}\n{body}\n")

  save("system/blockMeshDict", mesh(plan["axes_m"], r))
  width = plan["axes_m"][0][-1] - plan["axes_m"][0][0]
  length = p["aisle_front"]
  speed = p["supply"] / (width * length)
  kelvin = 273.15 + p["supply_temperature"]
  inflow = plan["return_c"] + 273.15 if back == "room" else kelvin
  k = 1.5 * (speed * p["intensity"]) ** 2
  epsilon = 0.09**0.75 * k**1.5 / (p["mixing_ratio"] * 2 * length * width / (length + width))

  def field(name, units, initial, inlet, outlet, wall):
    save(
      "0/" + name,
      f"""dimensions [{units}];
internalField uniform {initial};
boundaryField
{{
 cold_supply {{ {inlet} }}
 hot_return {{ {outlet} }}
 walls {{ {wall} }}
}}""",
      "volVectorField" if name == "U" else "volScalarField",
    )

  field(
    "T",
    "0 0 0 1 0 0 0",
    kelvin,
    f"type fixedValue; value uniform {kelvin};",
    f"type inletOutlet; inletValue uniform {inflow}; value uniform {inflow};",
    "type zeroGradient;",
  )
  field(
    "U",
    "0 1 -1 0 0 0 0",
    "(0 0 0)",
    f"type fixedValue; value uniform (0 0 {speed});",
    "type pressureInletOutletVelocity; value uniform (0 0 0);",
    "type noSlip;",
  )
  fixed = "type fixedFluxPressure; value uniform 0;"
  field("p_rgh", "0 2 -2 0 0 0 0", 0, fixed, "type fixedValue; value uniform 0;", fixed)
  calc = "type calculated; value uniform 0;"
  field("alphat", "0 2 -1 0 0 0 0", 0, calc, calc, calc)
  field("nut", "0 2 -1 0 0 0 0", 0.09 * k * k / epsilon, calc, calc, "type nutkWallFunction; value uniform 0;")
  for name, units, v, wall in [
    ("k", "0 2 -2 0 0 0 0", k, "kqRWallFunction"),
    ("epsilon", "0 2 -3 0 0 0 0", epsilon, "epsilonWallFunction"),
  ]:
    field(
      name,
      units,
      v,
      f"type fixedValue; value uniform {v};",
      f"type inletOutlet; inletValue uniform {v}; value uniform {v};",
      f"type {wall}; value uniform {v};",
    )
  save("constant/g", f"dimensions [0 1 -2 0 0 0 0]; value (0 0 -{p['gravity']});", "uniformDimensionedVectorField")
  save(
    "constant/transportProperties",
    f"""transportModel Newtonian;
nu [0 2 -1 0 0 0 0] {p["viscosity"]};
beta [0 0 0 -1 0 0 0] {p["expansion"]};
TRef [0 0 0 1 0 0 0] {kelvin};
Pr [0 0 0 0 0 0 0] {p["prandtl"]};
Prt [0 0 0 0 0 0 0] {p["turbulent_prandtl"]};""",
  )
  save("constant/turbulenceProperties", "simulationType RAS; RAS { RASModel kEpsilon; turbulence on; printCoeffs on; }")
  save(
    "constant/fvOptions",
    "".join(
      f"""
source{i}
{{
 type scalarSemiImplicitSource;
 active true;
 selectionMode cellZone;
 cellZone rack{i};
 volumeMode specific;
 injectionRateSuSp {{ T ({zone["heat_w"] / (p["density"] * p["specific_heat"] * zone["volume_m3"])} 0); }}
}}
"""
      for i, zone in enumerate(plan["zones"])
    ),
  )
  save(
    "system/fvSchemes",
    """ddtSchemes { default Euler; }
gradSchemes { default Gauss linear; }
divSchemes
{
 default none;
 div(phi,U) Gauss upwind;
 div(phi,T) Gauss upwind;
 div(phi,k) Gauss upwind;
 div(phi,epsilon) Gauss upwind;
 div((nuEff*dev2(T(grad(U))))) Gauss linear;
}
laplacianSchemes { default Gauss linear orthogonal; }
interpolationSchemes { default linear; }
snGradSchemes { default orthogonal; }""",
  )
  save(
    "system/fvSolution",
    """solvers
{
 p_rgh { solver GAMG; smoother GaussSeidel; tolerance 1e-9; relTol 0.01; }
 p_rghFinal { $p_rgh; relTol 0; }
 "(U|T|k|epsilon)(Final)?" { solver PBiCGStab; preconditioner DILU; tolerance 1e-9; relTol 0; }
}
PIMPLE
{
 momentumPredictor yes;
 nOuterCorrectors @OUTER@;
 nCorrectors 2;
 nNonOrthogonalCorrectors 0;
 pRefCell 0;
 pRefValue 0;
}""".replace("@OUTER@", str(plan["outer_correctors"][trial])),
  )
  funcs = []
  for name, patch, op, fieldname in [
    ("flow", "hot_return", "sum", "phi"),
    ("unsigned", "hot_return", "sumMag", "phi"),
    ("inlet", "cold_supply", "sum", "phi"),
    ("mixed", "hot_return", "weightedAverage", "T"),
    ("mean", "", "volAverage", "T"),
  ]:
    select = f"regionType patch; name {patch};" if patch else "regionType all;"
    weight = "weightField phi;" if name == "mixed" else ""
    funcs.append(f"""{name}
{{
 type {"surface" if patch else "vol"}FieldValue;
 libs (fieldFunctionObjects);
 {select} {weight}
 writeFields {"true; surfaceFormat raw" if name in ("flow", "mixed") else "false"}; log false;
 operation {op}; fields ({fieldname});
 writeControl timeStep; writeInterval 1;
}}""")
  points = " ".join(vector(plan["probes_m"][key]) for key in plan["probe_order"])
  save(
    "system/controlDict",
    f"""application {SOLVER};
startFrom startTime;
startTime 0;
stopAt endTime;
endTime {plan["end_s"]};
deltaT {dt};
writeControl timeStep;
writeInterval {round(plan["end_s"] / dt)};
writeFormat ascii;
writePrecision 12;
writeCompression off;
timeFormat general;
timePrecision 9;
runTimeModifiable false;
adjustTimeStep no;
functions
{{
 {" ".join(funcs)}
 extrema
 {{
  type fieldMinMax; libs (fieldFunctionObjects);
  mode component; fields (T); location true; log false;
  writeControl timeStep; writeInterval 1;
 }}
 probes
 {{
  type probes; libs (sampling);
  writeControl timeStep; writeInterval 1;
  fields (T U); interpolationScheme cellPoint;
  probeLocations ({points});
 }}
}}""",
  )
