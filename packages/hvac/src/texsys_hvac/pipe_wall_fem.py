"""A pressure-loaded straight tube, 3D quarter section with free axial expansion.

SI units, uniform internal gauge pressure, linear isotropic solid, open ends. No end-cap
thrust, weight, restraints, thermal gradient, surge, weld, bend or code allowable model.
The Lamé solution below is independent of the displacement discretisation.
"""

from dataclasses import dataclass
from math import isfinite, pi, log


def _positive(v):
  return type(v) in (int, float) and isfinite(v) and v > 0


@dataclass(frozen=True)
class Tube:
  inside_m: float
  outer_m: float
  length_m: float
  young_pa: float
  poisson: float

  def __post_init__(self):
    if (
      not all(_positive(v) for v in (self.inside_m, self.outer_m, self.length_m, self.young_pa))
      or self.outer_m <= self.inside_m
    ):
      raise ValueError("expected positive SI dimensions, wall thickness and Young's modulus")
    if type(self.poisson) not in (int, float) or not -1 < self.poisson < 0.49:
      raise ValueError("invalid Poisson ratio or nearly incompressible solid")


def lame_open_tube(tube: Tube, pressure_pa):
  """Axial stress zero. Hoop average weighted by area, not by radius samples."""
  if not _positive(pressure_pa):
    raise ValueError("positive internal gauge pressure required")
  ri = tube.inside_m / 2
  ro = tube.outer_m / 2
  a = pressure_pa * ri**2 / (ro**2 - ri**2)
  b = a * ro**2
  return dict(
    a_pa=a,
    b_pa_m2=b,
    inner_radial_m=((1 - tube.poisson) * a * ri + (1 + tube.poisson) * b / ri) / tube.young_pa,
    inner_hoop_pa=a + b / ri**2,
    mean_hoop_pa=a + 2 * b * log(ro / ri) / (ro**2 - ri**2),
    quarter_volume_m3=pi / 4 * (ro**2 - ri**2) * tube.length_m,
  )


def solve_tube(tube: Tube, pressure_pa: float, mesh_m: float, *, field_sink=None):
  import netgen.occ as occ
  import ngsolve as ng

  exact = lame_open_tube(tube, pressure_pa)
  if not _positive(mesh_m):
    raise ValueError("invalid mesh size")
  ri = tube.inside_m / 2
  ro = tube.outer_m / 2
  height = tube.length_m
  annulus = occ.Cylinder((0, 0, 0), occ.Z, ro, height) - occ.Cylinder((0, 0, -height), occ.Z, ri, 3 * height)
  body = annulus * occ.Box((0, 0, -height), (2 * ro, 2 * ro, 2 * height))
  for face in body.faces:
    x, y, z = face.center
    if abs(x) < 1e-10:
      face.name = "sx"
    elif abs(y) < 1e-10:
      face.name = "sy"
    elif abs(z) < 1e-10:
      face.name = "sz"
    elif abs(z - height) < 1e-10:
      face.name = "end"
    elif abs(face.mass - pi * ri * height / 2) < 1e-9:
      face.name = "bore"
    else:
      face.name = "outside"
  mesh = ng.Mesh(occ.OCCGeometry(body, dim=3).GenerateMesh(maxh=mesh_m))
  mesh.Curve(2)
  volume = ng.Integrate(1, mesh)
  bore = mesh.Boundaries("bore")
  area = ng.Integrate(1, mesh, definedon=bore)
  if (
    set(mesh.GetBoundaries()) != {"sx", "sy", "sz", "end", "bore", "outside"}
    or abs(volume / exact["quarter_volume_m3"] - 1) > 0.002
    or abs(area / (pi * ri * height / 2) - 1) > 0.002
  ):
    raise ValueError("tube mesh or pressure boundary mismatch")
  fes = ng.VectorH1(mesh, order=2, dirichletx="sx", dirichlety="sy", dirichletz="sz")
  u, v = fes.TnT()
  nu = tube.poisson
  mu = tube.young_pa / (2 * (1 + nu))
  lam = 2 * mu * nu / (1 - 2 * nu)

  def strain(w):
    return ng.Sym(ng.Grad(w))

  def stress(w):
    return 2 * mu * strain(w) + lam * ng.Trace(strain(w)) * ng.Id(3)

  a = ng.BilinearForm(fes, symmetric=True)
  a += ng.InnerProduct(stress(u), strain(v)) * ng.dx
  # The outer normal of the metal points into the bore.
  force = ng.LinearForm(fes)
  force += -pressure_pa * ng.specialcf.normal(3) * v * ng.ds("bore")
  a.Assemble()
  force.Assemble()
  displacement = ng.GridFunction(fes)
  displacement.vec.data = a.mat.Inverse(fes.FreeDofs(), inverse="sparsecholesky") * force.vec
  r = ng.sqrt(ng.x**2 + ng.y**2)
  outward = ng.CF((ng.x, ng.y, 0)) / r
  tangent = ng.CF((-ng.y, ng.x, 0)) / r
  sigma = stress(displacement)
  hoop = (sigma * tangent) * tangent
  radial = (sigma * outward) * outward
  expected = exact["a_pa"] + exact["b_pa_m2"] / (r * r)
  mean = ng.Integrate(hoop, mesh) / volume
  l2 = (ng.Integrate((hoop - expected) ** 2, mesh) / ng.Integrate(expected**2, mesh)) ** 0.5
  shift = ng.Integrate(displacement * outward, mesh, definedon=bore) / area
  work = ng.InnerProduct(force.vec, displacement.vec)
  strain_energy = 0.5 * ng.Integrate(ng.InnerProduct(sigma, strain(displacement)), mesh)
  if (
    not all(_positive(v) for v in (shift, mean, strain_energy, work))
    or not isfinite(l2)
    or abs(2 * strain_energy / work - 1) > 0.0001
  ):
    raise ValueError("invalid pressure response or strain energy")
  if field_sink is not None:
    field_sink(mesh, {"displacement_m": displacement, "hoop_Pa": hoop, "radial_Pa": radial, "axial_Pa": sigma[2, 2]})
  return dict(
    mesh_m=mesh_m,
    tetrahedra=mesh.ne,
    vertices=mesh.nv,
    dofs=fes.ndof,
    quarter_volume_m3=volume,
    pressure_pa=pressure_pa,
    inner_radial_m=shift,
    mean_hoop_pa=mean,
    hoop_l2_relative=l2,
    radial_error=abs(shift / exact["inner_radial_m"] - 1),
    mean_hoop_error=abs(mean / exact["mean_hoop_pa"] - 1),
    strain_energy_j=strain_energy,
    work_j=work,
    exact=exact,
  )
