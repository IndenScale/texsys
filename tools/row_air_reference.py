"""独立读取 OpenFOAM 场、面拓扑和逐时观测。禁止以求解器退出码或摘要代替物理复核。"""

from collections import Counter
import math
import re
from zipfile import ZipFile


def check(ok, why):
  if not ok:
    raise ValueError(why)


def finite(items):
  values = [float(x) for x in items]
  check(all(math.isfinite(x) for x in values), "non-finite data")
  return values


def numbers(raw, kind=float):
  match = re.search(r"\n(\d+)\s*\(\s*([^()]+?)\s*\)", raw)
  check(match, "missing OpenFOAM field")
  result = [kind(x) for x in match[2].split()]
  check(
    len(result) == int(match[1]) and result and all(math.isfinite(x) for x in result), "malformed field length or value"
  )
  return result


def block(raw, name):
  match = re.search(r"\b" + name + r"\s*\{([^{}]+)\}", raw)
  check(match, "missing patch or zone " + name)
  return match[1]


def trace(path, steps, dt, columns, *, extrema=False):
  output = []
  for line in path.read_text().splitlines():
    if not line.strip() or line.lstrip().startswith("#"):
      continue
    parts = line.replace("(", " ").replace(")", " ").split()
    if extrema:
      check(len(parts) > 1 and parts.pop(1) == "T", "missing temperature extremes")
    values = finite(parts)
    check(
      len(values) == columns + 1 and abs(values[0] - (len(output) + 1) * dt) < 1e-8,
      "wrong columns or time: " + path.name,
    )
    output.append(values[1:])
  check(len(output) == steps and steps > 0, "missing steps: " + path.name)
  return output


def residuals(log, steps, dt, outer=2):
  check(
    "OPENFOAM=2606" in log and "Exec   : buoyantBoussinesqPimpleFoam" in log and log.strip().endswith("End"),
    "wrong or incomplete solver",
  )
  epochs = log.split("\nTime = ")[1:]
  courant = finite(re.findall(r"Courant Number mean: \S+ max: (\S+)", log))
  check(len(epochs) == steps and len(courant) == steps + 1 and min(courant) >= 0, "missing pressure/velocity steps")
  expected = Counter({"Ux": outer, "Uy": outer, "Uz": outer, "p_rgh": 2 * outer, "T": outer, "k": 1, "epsilon": 1})
  worst = {k: 0.0 for k in expected}
  continuity = 0.0
  for i, epoch in enumerate(epochs):
    check(math.isclose(float(epoch.splitlines()[0]), (i + 1) * dt, abs_tol=1e-9), "solver clock")
    solves = re.findall(r"Solving for (\w+), Initial residual = ([^,]+), Final residual = ([^,]+),", epoch)
    check(Counter(s[0] for s in solves) == expected, "missing equation or correction")
    start, end = {}, {}
    for name, a, b in solves:
      start[name], end[name] = finite([a, b])
      check(min(start[name], end[name]) >= 0, "negative residual")
    errors = re.findall(r"sum local = ([^,]+), global = ([^,]+),", epoch)
    check(len(errors) == 2 * outer, "missing continuity trace")
    continuity = max(continuity, *map(abs, finite(errors[-1])))
    for k in expected:
      worst[k] = max(worst[k], end[k])
  return {
    "max_courant": max(courant),
    "max_last_corrector_continuity": continuity,
    "last_initial": start,
    "last_final": end,
    "max_final_linear_residuals": worst,
    "turbulence_bounding_events": len(re.findall(r"^bounding ", log, re.M)),
  }


def heat_balance(mean, mixed, inlet, outflow, unsigned, *, capacity, volume, supply, initial_k, heat, dt):
  """返回显热以送风焓为基准。剩余项含边界扩散和离散误差，不将缺项补为零。"""
  count = len(mean)
  check(count > 0 and min(heat, capacity, volume, supply, initial_k, dt) > 0, "missing thermal inputs")
  reverse, advected, mass, defect = [], [], [], []
  cumulative = 0.0
  for i, (t, tm, qi, qo, mag) in enumerate(zip(mean, mixed, inlet, outflow, unsigned, strict=True)):
    check(min(t, tm) > 0 and qi < 0 < qo and mag >= qo - 1e-9, "nonphysical signed flux or temperature")
    reverse.append(max(0.0, (mag - qo) / 2))
    mass.append(max(abs(qi + supply), abs(qi + qo), abs(qo - supply)) / supply)
    advected.append(capacity * dt * qo * (tm - initial_k))
    cumulative += advected[-1]
    stored = capacity * volume * (t - initial_k)
    defect.append((cumulative + stored) / (heat * dt * (i + 1)) - 1)
  input_j = heat * dt * count
  return {
    "input_j": input_j,
    "storage_j": stored,
    "net_advected_j": math.fsum(advected),
    "unclosed_j": input_j - stored - math.fsum(advected),
    "max_unclosed_fraction": max(map(abs, defect)),
    "max_imbalance_fraction": max(mass),
    "reverse_volume_m3": dt * math.fsum(reverse),
    "peak_reverse_m3_s": max(reverse),
    "peak_reverse_s": (reverse.index(max(reverse)) + 1) * dt if max(reverse) > 1e-8 else None,
    "reverse_steps_above_1e_8_m3_s": sum(x > 1e-8 for x in reverse),
  }


def _faces(archive, name, count):
  lines = archive.read(name).decode("ascii").splitlines()
  check(len(lines) == count + 2 and lines[0].split()[-2:] == ["FACE_DATA", str(count)], "wrong face count")
  values = {}
  for line in lines[2:]:
    data = finite(line.split())
    check(len(data) == 4, "invalid surface sample")
    xyz = tuple(data[:3])
    check(xyz not in values, "duplicate face centre")
    values[xyz] = data[-1]
  return values


def return_trace(path, *, dt, flow, unsigned, mixed, count, capacity, back_k, initial_k, heat):
  """Independently join T and phi by time and face location. Never swap in a prescribed temperature."""
  samples = []
  reference = None
  mismatch_count = 0
  peak_face = None
  observed_j = 0.0
  with ZipFile(path) as archive:
    check(len(archive.namelist()) == len(set(archive.namelist())) == 2 * len(flow), "unexpected surface file set")
    for i, (net, mag, tm) in enumerate(zip(flow, unsigned, mixed, strict=True), 1):
      stamp = f"{i * dt:.9g}"
      q = _faces(archive, "flow/surface/" + stamp + "/phi_patch_hot_return.raw", count)
      t = _faces(archive, "mixed/surface/" + stamp + "/T_patch_hot_return.raw", count)
      if reference is None:
        reference = set(q)
      check(q.keys() == t.keys() == reference and min(t.values()) > 0, "return face centres or temperatures")
      signed_rate = capacity * math.fsum(v * (t[x] - initial_k) for x, v in q.items())
      check(
        abs(math.fsum(q.values()) - net) < 1e-8 and abs(math.fsum(map(abs, q.values())) - mag) < 1e-8,
        "directional flow differs from patch sum",
      )
      check(abs(signed_rate - capacity * net * (tm - initial_k)) < 3e-5, "signed face heat differs from weighted mean")
      observed_j += dt * signed_rate
      wrong = [
        (xyz, v, t[xyz], capacity * v * (t[xyz] - back_k))
        for xyz, v in q.items()
        if v < -1e-12 and abs(t[xyz] - back_k) >= 1e-6
      ]
      if wrong:
        mismatch_count += len(wrong)
        samples.append((i * dt, math.fsum(abs(w[3]) for w in wrong)))
        for xyz, v, k, difference in wrong:
          if peak_face is None or abs(difference) > abs(peak_face["signed_difference_w"]):
            peak_face = {
              "time_s": i * dt,
              "position_m": list(xyz),
              "phi_m3_s": v,
              "actual_k": k,
              "specified_k": back_k,
              "signed_difference_w": difference,
            }
  check(reference is not None and count > 0, "empty return surface")
  return {
    "face_samples": count * len(flow),
    "net_advected_j": observed_j,
    "mismatched_steps": len(samples),
    "mismatched_faces_over_time": mismatch_count,
    "first_mismatch_s": samples[0][0] if samples else None,
    "peak_face": peak_face,
    "max_abs_difference_w": max((v for t, v in samples), default=0.0),
    "absolute_difference_fraction": math.fsum(v for t, v in samples) / (len(flow) * heat),
  }


def fields(folder, plan, scale, back, volume, capacity, initial_k):
  mesh = folder / "constant/polyMesh"
  last = folder / f"{plan['end_s']:g}"
  check("Mesh OK." in (folder / "log.check").read_text(), "checkMesh failed")
  n = 7 * 22 * 17 * scale**3

  def scalar(p):
    data = numbers(p.read_text().partition("internalField")[2].partition("boundaryField")[0])
    check(len(data) == n, "field cell count " + p.name)
    return data

  volumes = scalar(folder / "0/V")
  xyz = [scalar(folder / "0" / ("C" + axis)) for axis in "xyz"]
  check(min(volumes) > 0 and math.isclose(math.fsum(volumes), volume, rel_tol=1e-9), "fluid volume")
  zones = (mesh / "cellZones").read_text()
  rates = finite(re.findall(r"T\s+\((\S+) 0\);", (folder / "constant/fvOptions").read_text()))
  check(len(rates) == len(plan["zones"]) == 2, "source count")
  sources = {}
  for i, z in enumerate(plan["zones"]):
    labels = numbers(block(zones, "rack" + str(i)), int)
    wanted = {
      j
      for j, c in enumerate(zip(*xyz, strict=True))
      if all(lo < x < lo + w for x, lo, w in zip(c, z["origin_m"], z["size_m"], strict=True))
    }
    check(set(labels) == wanted and len(wanted) == len(labels) == 216 * scale**3, "misplaced rack heat source")
    v = math.fsum(volumes[j] for j in labels)
    heat = capacity * v * rates[i]
    check(
      math.isclose(v, z["volume_m3"], rel_tol=1e-9) and math.isclose(heat, z["heat_w"], rel_tol=1e-9),
      "source heat mismatch",
    )
    sources[z["rack"]] = {"heat_w": heat, "volume_m3": v, "cells": len(labels)}
  temps = scalar(last / "T")
  for key in ("p_rgh", "k", "epsilon", "nut", "alphat"):
    data = scalar(last / key)
    check(key == "p_rgh" or min(data) >= 0, "negative turbulent property")
  velocities = (last / "U").read_text().partition("internalField")[2].partition("boundaryField")[0]
  vectors = re.findall(r"\(([^()]+)\)", velocities)
  check(len(vectors) == n and all(len(finite(v.split())) == 3 for v in vectors), "missing velocity field")
  owners = numbers((mesh / "owner").read_text(), int)
  boundary = (mesh / "boundary").read_text()
  signed = (last / "phi").read_text().partition("boundaryField")[2]
  temp = (last / "T").read_text().partition("boundaryField")[2]
  flow = {}
  for patch, faces in [("cold_supply", 49), ("hot_return", 63)]:
    patch_info = block(boundary, patch)
    count = re.search(r"nFaces\s+(\d+)", patch_info)
    start = re.search(r"startFace\s+(\d+)", patch_info)
    check(start and count and int(count[1]) == faces * scale**2, "boundary face count")
    first = int(start[1])
    phi = numbers(block(signed, patch))
    check(len(phi) == int(count[1]) and first + len(phi) <= len(owners), "patch flux count")
    flow[patch] = math.fsum(phi)
    if patch == "cold_supply":
      check(max(phi) < 0, "cold inlet reversed")
  # Read the actual mixed patch temperature even on inward faces.
  face_t = numbers(block(temp, "hot_return"))
  check(len(face_t) == len(phi), "return temperatures")
  returned = plan["return_c"] + 273.15 if back == "room" else initial_k
  discrepancies = []
  for j, q in enumerate(phi):
    owner = owners[first + j]
    check(0 <= owner < n, "boundary owner")
    prescribed = temps[owner] if q > 0 else returned
    if abs(q) >= 1e-12 and abs(face_t[j] - prescribed) >= 1e-6:
      discrepancies.append(
        {
          "face": first + j,
          "phi_m3_s": q,
          "actual_k": face_t[j],
          "expected_k": prescribed,
          "signed_difference_w": capacity * q * (face_t[j] - prescribed),
        }
      )
  outwards = capacity * math.fsum(q * (t - initial_k) for q, t in zip(phi, face_t, strict=True))
  return {
    "cells": n,
    "sources": sources,
    "volume_m3": math.fsum(volumes),
    "flow_m3_s": flow,
    "mean_k": math.fsum(v * t for v, t in zip(volumes, temps, strict=True)) / volume,
    "last_max_cell_k": max(temps),
    "last_net_return_w": outwards,
    "last_face_discrepancies": discrepancies,
    "unsigned_m3_s": math.fsum(map(abs, phi)),
  }


def trial(folder, plan, name):
  scale, dt, back = plan["matrix"][name]
  steps = round(plan["end_s"] / dt)
  p = plan["params"]
  capacity = p["density"] * p["specific_heat"]
  initial_k = p["supply_temperature"] + 273.15
  volume = math.prod(axis[-1] - axis[0] for axis in plan["axes_m"])
  heat = math.fsum(z["heat_w"] for z in plan["zones"])
  numerics = residuals((folder / "log.solver").read_text(), steps, dt, plan["outer_correctors"][name])
  state = fields(folder, plan, scale, back, volume, capacity, initial_k)
  root = folder / "postProcessing"

  def series(key):
    file = "volFieldValue.dat" if key == "mean" else "surfaceFieldValue.dat"
    return [row[0] for row in trace(root / key / "0" / file, steps, dt, 1)]

  mean, mixed, inlet, flow, unsigned = map(series, ("mean", "mixed", "inlet", "flow", "unsigned"))
  closure = heat_balance(
    mean,
    mixed,
    inlet,
    flow,
    unsigned,
    capacity=capacity,
    volume=volume,
    supply=p["supply"],
    initial_k=initial_k,
    heat=heat,
    dt=dt,
  )
  faces = return_trace(
    folder / "return-faces.zip",
    dt=dt,
    flow=flow,
    unsigned=unsigned,
    mixed=mixed,
    count=63 * scale**2,
    capacity=capacity,
    back_k=initial_k if back == "supply" else plan["return_c"] + 273.15,
    initial_k=initial_k,
    heat=heat,
  )
  check(abs(faces["net_advected_j"] - closure["net_advected_j"]) < 0.001, "advected energy integral")
  count = len(plan["probe_order"])
  measurements = trace(root / "probes/0/T", steps, dt, count)
  trace(root / "probes/0/U", steps, dt, count * 3)
  extremes = trace(root / "extrema/0/fieldMinMax.dat", steps, dt, 8, extrema=True)
  for ts, ex, avg in zip(measurements, extremes, mean, strict=True):
    check(
      0 < ex[0] <= ex[4] and ex[0] - 1e-5 <= avg <= ex[4] + 1e-5 and all(ex[0] - 1e-5 <= t <= ex[4] + 1e-5 for t in ts),
      "probe or mean outside raw field",
    )
  for observed, expected in [
    (mean[-1], state["mean_k"]),
    (inlet[-1], state["flow_m3_s"]["cold_supply"]),
    (flow[-1], state["flow_m3_s"]["hot_return"]),
    (unsigned[-1], state["unsigned_m3_s"]),
    (capacity * flow[-1] * (mixed[-1] - initial_k), state["last_net_return_w"]),
    (extremes[-1][4], state["last_max_cell_k"]),
  ]:
    check(math.isclose(observed, expected, rel_tol=1e-8, abs_tol=3e-5), "last raw field and time history disagree")
  peak = max(range(steps), key=lambda i: extremes[i][4])
  probes = {}
  for label, values in zip(plan["probe_order"], zip(*measurements, strict=True), strict=True):
    probes[label] = {
      "peak_c": max(values) - 273.15,
      "at_s": (values.index(max(values)) + 1) * dt,
      "last_c": values[-1] - 273.15,
    }
  limits = plan["limits"]
  checks = {
    "directional_temperature": not (state["last_face_discrepancies"] or faces["mismatched_steps"]),
    "mass": closure["max_imbalance_fraction"] <= limits["mass_fraction"],
    "storage_and_advection": closure["max_unclosed_fraction"] <= limits["storage_advection_fraction"],
    "courant": numerics["max_courant"] <= limits["courant"],
    "final_linear_solves": max(numerics["max_final_linear_residuals"].values()) <= limits["final_residual"],
    "continuity": numerics["max_last_corrector_continuity"] <= limits["final_residual"],
    "no_turbulence_clipping": not numerics["turbulence_bounding_events"],
  }
  return {
    "grid": scale,
    "dt_s": dt,
    "steps": steps,
    "return_basis": back,
    "checks": checks,
    "numerics": numerics,
    "return_surface": faces,
    "balance": closure,
    "fields": state,
    "probes": probes,
    "peak_field": {
      "time_s": (peak + 1) * dt,
      "temp_c": extremes[peak][4] - 273.15,
      "location_m": extremes[peak][5:],
      "beta_delta_t": p["expansion"] * (extremes[peak][4] - initial_k),
    },
  }, measurements


def compare(a, b, step_a, step_b, labels):
  """比较共同物理时刻的所有测点，并分别保留进风口与全测点最大偏差。"""
  common = max(step_a, step_b)

  def sample(data, step):
    stride = round(common / step)
    check(math.isclose(stride * step, common) and len(data) % stride == 0, "unaligned time grid")
    return data[stride - 1 :: stride]

  paired = list(zip(sample(a, step_a), sample(b, step_b), strict=True))
  check(paired and all(len(x) == len(y) == len(labels) for x, y in paired), "probe coverage")
  result = {}
  for part in ("all", "intake"):
    delta, i, label = max(
      (abs(x[j] - y[j]), i, label)
      for i, (x, y) in enumerate(paired)
      for j, label in enumerate(labels)
      if part == "all" or "/intake/" in label
    )
    result[part] = {"max_delta_k": delta, "time_s": (i + 1) * common, "probe": label}
  return result


def review(folder, plan):
  trials, series = {}, {}
  for name in plan["matrix"]:
    trials[name], series[name] = trial(folder / name, plan, name)
  comparisons = {}
  for a, b in [
    ("coarse", "medium"),
    ("medium", "fine"),
    ("long-step", "medium"),
    ("medium", "short-step"),
    ("medium", "cold-return"),
    ("short-step", "four-corrections"),
  ]:
    comparisons[a + "/" + b] = compare(series[a], series[b], trials[a]["dt_s"], trials[b]["dt_s"], plan["probe_order"])
  limit = plan["limits"]["probe_delta_k"]
  checks = {
    "outer_corrections": comparisons["short-step/four-corrections"]["all"]["max_delta_k"] <= limit,
    "per_trial": all(all(x["checks"].values()) for x in trials.values()),
    "grid": comparisons["medium/fine"]["all"]["max_delta_k"] <= limit,
    "time": comparisons["medium/short-step"]["all"]["max_delta_k"] <= limit,
    "backflow": comparisons["medium/cold-return"]["all"]["max_delta_k"] <= limit,
  }
  p = plan["params"]
  heat = math.fsum(z["heat_w"] for z in plan["zones"])
  return {
    "status": "indeterminate",
    "checks": checks,
    "engineering_release": False,
    "signed": False,
    "executed": True,
    "basis": plan["basis"],
    "scope": plan["scope"],
    "required": plan["required"],
    "ideal_mixed_steady_rise_k": heat / (p["density"] * p["specific_heat"] * p["supply"]),
    "comparisons": comparisons,
    "trials": trials,
    "limits": plan["limits"],
    "unresolved": [k for k, v in checks.items() if not v]
    + ["unmeasured-air-boundaries", "unresolved-equipment", "diffusive-boundary-heat-not-separated", "startup-only"],
  }
