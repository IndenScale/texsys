"""Stationary 3D electrothermal FE model of a lug with an optional through hole.

SI units. Equipotential end faces, electrically insulating sides and an ohmic series contact
whose dissipation is prescribed uniformly at the feed face. The lower surface may have its
own film coefficient. No skin/proximity effect, radiation, torque or current sharing model.
"""

from dataclasses import dataclass
from math import isfinite, pi


@dataclass(frozen=True)
class Terminal:
  dimensions_m: tuple[float, float, float]
  hole_m: tuple[float, float, float] | None
  contact_ohm: float
  rho20_ohm_m: float
  alpha_per_k: float
  conductivity_w_mk: float
  ambient_c: float
  convection_w_m2k: float
  foot_w_m2k: float

  def __post_init__(self):
    for v in (*self.dimensions_m, self.rho20_ohm_m, self.conductivity_w_mk, self.convection_w_m2k, self.foot_w_m2k):
      if type(v) not in (int, float) or not isfinite(v) or v <= 0:
        raise ValueError("positive SI dimensions and coefficients required")
    for v in (self.contact_ohm, self.alpha_per_k, self.ambient_c):
      if type(v) not in (int, float) or not isfinite(v):
        raise ValueError("invalid terminal properties")
    if (
      self.alpha_per_k < 0
      or self.contact_ohm < 0
      or self.ambient_c <= -273.15
      or 1 + self.alpha_per_k * (self.ambient_c - 20) <= 0
    ):
      raise ValueError("nonphysical electrical parameters")
    length, width, _ = self.dimensions_m
    if self.hole_m is not None:
      x, y, r = self.hole_m
      if not all(type(v) in (int, float) and isfinite(v) for v in (x, y, r)) or not 0 < r < min(
        x, y, length - x, width - y
      ):
        raise ValueError("hole must be internal")


def solve_terminal(spec: Terminal, current_a: float, mesh_m: float, *, max_iter=24, field_sink=None):
  import netgen.occ as occ
  import ngsolve as ng
  import numpy as np

  if (
    type(current_a) not in (int, float)
    or not isfinite(current_a)
    or current_a < 0
    or type(mesh_m) not in (int, float)
    or not isfinite(mesh_m)
    or mesh_m <= 0
    or type(max_iter) is not int
    or max_iter < 1
  ):
    raise ValueError("invalid current, mesh size or iteration limit")
  length, w, d = spec.dimensions_m
  volume = length * w * d
  block = occ.Box((0, 0, 0), (length, w, d))
  if spec.hole_m:
    x, y, r = spec.hole_m
    block = block - occ.Cylinder((x, y, -d), occ.Z, r, 3 * d)
    volume -= pi * r * r * d
  block.faces.name = "air"
  block.faces.Min(occ.X).name = "feed"
  block.faces.Max(occ.X).name = "load"
  block.faces.Min(occ.Z).name = "base"
  mesh = ng.Mesh(occ.OCCGeometry(block, dim=3).GenerateMesh(maxh=mesh_m))
  measured = ng.Integrate(1, mesh)
  feed = mesh.Boundaries("feed")
  area = ng.Integrate(1, mesh, definedon=feed)
  if abs(measured / volume - 1) > 0.02 or abs(area / (w * d) - 1) > 1e-7:
    raise ValueError("incorrect lug mesh")
  electrical = ng.H1(mesh, order=1, dirichlet="feed|load")
  heat = ng.H1(mesh, order=1)
  u, v = electrical.TnT()
  t, s = heat.TnT()
  temperature = ng.GridFunction(heat)
  temperature.Set(spec.ambient_c)
  trial = ng.GridFunction(heat)
  shape = ng.GridFunction(electrical)
  shape.Set(1, definedon=feed)
  robin = {"base": spec.foot_w_m2k, "air": spec.convection_w_m2k}
  a = ng.BilinearForm(heat, symmetric=True)
  a += spec.conductivity_w_mk * ng.grad(t) * ng.grad(s) * ng.dx
  for name, h in robin.items():
    a += h * t * s * ng.ds(name)
  a.Assemble()
  inv = a.mat.Inverse(heat.FreeDofs(), inverse="sparsecholesky")
  contact_w = current_a**2 * spec.contact_ohm
  errors = []
  for _ in range(max_iter):
    # First solve at one volt, then scale the field to the network's per-phase RMS current.
    sigma = 1 / (spec.rho20_ohm_m * (1 + spec.alpha_per_k * (temperature - 20)))
    g = ng.BilinearForm(electrical, symmetric=True)
    g += sigma * ng.grad(u) * ng.grad(v) * ng.dx
    g.Assemble()
    residual = g.mat * shape.vec
    shape.vec.data -= g.mat.Inverse(electrical.FreeDofs(), inverse="sparsecholesky") * residual
    field = ng.grad(shape)
    unit_heat = sigma * ng.InnerProduct(field, field)
    conductance = ng.Integrate(unit_heat, mesh)
    if not isfinite(conductance) or conductance <= 0:
      raise ValueError("disconnected terminal")
    drop = current_a / conductance
    heating = drop**2 * unit_heat
    rhs = ng.LinearForm(heat)
    rhs += heating * s * ng.dx
    rhs += contact_w / area * s * ng.ds("feed")
    rhs.Assemble()
    trial.vec.data = inv * rhs.vec
    values = trial.vec.FV().NumPy()
    values += spec.ambient_c
    old = temperature.vec.FV().NumPy()
    error = float(np.max(np.abs(old - values)))
    if not np.isfinite(values).all() or float(values.min()) < spec.ambient_c - 1e-6:
      raise ValueError("thermal solution out of range")
    errors.append(error)
    old[:] = values
    if error < 1e-7:
      break
  else:
    raise ValueError("electrothermal iteration did not converge")
  heat_loss = sum(
    h * ng.Integrate(temperature - spec.ambient_c, mesh, definedon=mesh.Boundaries(name)) for name, h in robin.items()
  )
  watts = ng.Integrate(heating, mesh)
  total = watts + contact_w
  imbalance = abs(heat_loss - total)
  # Sum reactions over constrained nodes to obtain a second current, independent of the flux integral.
  reactions = shape.vec.CreateVector()
  reactions.data = g.mat * shape.vec
  electrical_end = ng.GridFunction(electrical)

  def end_current(name):
    electrical_end.vec[:] = 0
    electrical_end.Set(1, definedon=mesh.Boundaries(name))
    return drop * ng.InnerProduct(electrical_end.vec, reactions)

  amps = end_current("feed")
  received = -end_current("load")
  if imbalance > 1e-7 * max(1, total) or max(abs(amps - current_a), abs(received - current_a)) > 1e-7 * max(
    1, current_a
  ):
    raise ValueError("terminal charge or energy imbalance")
  peak = int(np.argmax(old))
  xyz = tuple(mesh[ng.NodeId(ng.VERTEX, peak)].point)
  low_z = [i for i in range(mesh.nv) if abs(mesh[ng.NodeId(ng.VERTEX, i)].point[2]) < 1e-9]
  high_z = [i for i in range(mesh.nv) if abs(mesh[ng.NodeId(ng.VERTEX, i)].point[2] - d) < 1e-9]
  if field_sink is not None:
    field_sink(
      mesh,
      {
        "temperature_C": temperature,
        "voltage_V": drop * shape,
        "current_density_A_m2": -sigma * drop * field,
        "joule_W_m3": heating,
      },
    )
  return {
    "mesh_m": mesh_m,
    "tetrahedra": mesh.ne,
    "vertices": mesh.nv,
    "iterations": len(errors),
    "volume_m3": measured,
    "analytic_volume_m3": volume,
    "current_a": current_a,
    "reaction_a": float(amps),
    "received_a": float(received),
    "contact_loss_w": contact_w,
    "bulk_loss_w": watts,
    "power_w": total,
    "terminal_ohm": 1 / conductance + spec.contact_ohm,
    "metal_ohm": 1 / conductance,
    "heat_rejected_w": heat_loss,
    "imbalance_w": imbalance,
    "fixed_point_error_k": errors[-1],
    "peak_c": float(old[peak]),
    "min_c": float(old.min()),
    "peak_xyz_m": xyz,
    "peak_on_base_c": float(old[low_z].max()),
    "peak_on_top_c": float(old[high_z].max()),
  }
