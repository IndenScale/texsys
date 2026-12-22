"""Steady 2D solid conduction with a Robin boundary and plane-stress elasticity."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import CoolProp.CoolProp as CP

from texsys.evidence import finite_scalar, invalid_mesh_field
from texsys.field_evidence import inspect_plane_vtu

K_SI = 130.0
K_CU = 385.0
E_SI = 130.0e9
E_TIM = 2.0e9
E_CU = 115.0e9
NU_SI = 0.28
NU_TIM = 0.40
NU_CU = 0.34
ALPHA_SI = 2.6e-6
ALPHA_TIM = 60.0e-6
ALPHA_CU = 16.5e-6


def solver_available() -> bool:
  """Return True when NGSolve + Netgen OCC backend is importable."""
  try:
    import netgen.occ  # noqa: F401
    import ngsolve  # noqa: F401

    return True
  except Exception:
    return False


def solver_version() -> str | None:
  try:
    import ngsolve

    return str(getattr(ngsolve, "__version__", "unknown"))
  except Exception:
    return None


def run_l3_coldplate_fem(
  study: dict[str, Any],
  thermal_state: dict[str, Any],
  *,
  output_dir: Path | None = None,
) -> dict[str, Any]:
  """Compare three meshes. Only the finest run may publish a field file."""
  cfg = study.get("l3_coldplate_fem") or {}
  for key in (
    "die_width_mm", "die_depth_mm", "die_thickness_mm", "coldplate_width_mm", "base_thickness_mm",
    "microchannel_h_eff_w_m2k", "chf_limit_w_cm2", "max_junction_c", "max_thermal_stress_mpa",
  ):
    value = cfg.get(key)
    if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
      return {"status": "indeterminate", "reason": f"missing-or-invalid-{key}"}
  if cfg["coldplate_width_mm"] < cfg["die_width_mm"]:
    return {"status": "indeterminate", "reason": "die-overhang-out-of-domain"}
  if any(k in cfg for k in ("die_power_w", "coolant_local_c", "coolant_pressure_bar")):
    return {"status": "indeterminate", "reason": "unbound-coldplate-load-override"}
  tim = thermal_state.get("tim")
  if not isinstance(tim, dict) or any(not finite_scalar(tim.get(k)) or tim[k] <= 0 for k in ("thickness_mm","k_w_mk")):
    return {"status": "indeterminate", "reason": "missing-or-invalid-tim"}
  for field, minimum in (("gpu_die_power_w", 0.), ("coolant_pressure_abs_bar", 0.),
                         ("tcs_coldplate_mean_c", -273.15), ("t_junction_steady_c", -273.15)):
    if not finite_scalar(thermal_state.get(field)) or thermal_state[field] <= minimum:
      return {"status": "indeterminate", "reason": f"missing-or-invalid-{field}"}
  power = thermal_state["gpu_die_power_w"]
  runs = []
  for scale in (1.0, 0.75, 0.5):
    grid = _solve_mesh(cfg, thermal_state, scale, output_dir if scale == 0.5 else None)
    invalid = invalid_mesh_field(
      grid, residuals=("conduction", "elastic_free_dofs", "heat_balance"),
      quantities=("heat_out_w", "junction_temp_fem_c", "thermo_elastic_von_mises_mpa", "microchannel_wall_peak_c",
                  "coolant_t_sat_c", "die_heat_flux_w_cm2", "chf_utilization_ratio", "slab_no_spreading_c"),
    )
    if not invalid:
      mismatch = abs(grid["heat_out_w"] - power) / power
      if not math.isclose(mismatch, grid["relative_residuals"]["heat_balance"], abs_tol=1e-12):
        invalid = "heat_out_w"
      elif grid["thermo_elastic_von_mises_mpa"] < 0 or grid["die_heat_flux_w_cm2"] <= 0:
        invalid = "negative-stress-or-nonpositive-flux"
    if invalid:
      return {"status":"indeterminate", "mesh_converged":False, "reason":"invalid-coldplate-mesh-evidence",
              "field":invalid, "mesh_scale":scale, "mesh_study":runs}
    runs.append(grid)
  fine = dict(runs[-1])
  delta_t = abs(fine["junction_temp_fem_c"] - runs[-2]["junction_temp_fem_c"])
  delta_vm = abs(fine["thermo_elastic_von_mises_mpa"] - runs[-2]["thermo_elastic_von_mises_mpa"])
  converged = (
    all(a["mesh_elements"] < b["mesh_elements"] for a, b in zip(runs, runs[1:]))
    and all(max(r["relative_residuals"].values()) < 1e-7 for r in runs)
    and delta_t < 0.25 and delta_vm < 1.0
  )
  fine.update({
    "mesh_study": runs,
    "mesh_converged": converged,
    "last_delta_k": delta_t,
    "last_delta_mean_vm_mpa": delta_vm,
    "scope": "2D solid, perfect interfaces, uniform die flux, empirical Robin cooling, copper edges fixed, plane stress",
    "excluded": ["liquid-domain CFD", "boiling prediction", "clamp contact mechanics", "corner peak stress qualification"],
    "materials": {
      "order": ["Si", "TIM", "Cu"], "k_w_mk": [K_SI, thermal_state["tim"]["k_w_mk"], K_CU],
      "e_pa": [E_SI, E_TIM, E_CU], "poisson": [NU_SI, NU_TIM, NU_CU],
      "alpha_per_k": [ALPHA_SI, ALPHA_TIM, ALPHA_CU], "evidence": "reference model assumptions",
    },
    "boundary": cfg,
    "tim": thermal_state["tim"],
    "coolant_c": thermal_state["tcs_coldplate_mean_c"],
    "coolant_pressure_abs_bar": thermal_state["coolant_pressure_abs_bar"],
    "power_w": thermal_state["gpu_die_power_w"],
    "fast_model_delta_k": fine["junction_temp_fem_c"] - thermal_state["t_junction_steady_c"],
  })
  if not fine["violations"]:
    if not converged:
      fine.update(status="indeterminate", reason="coldplate-mesh-or-residual-not-converged")
    elif fine["boiling_regime"] != "subcooled-single-phase":
      fine.update(status="indeterminate", reason="single-phase-robin-out-of-domain")
    elif (fine["junction_temp_fem_c"] + delta_t >= cfg["max_junction_c"]
          or fine["thermo_elastic_von_mises_mpa"] + delta_vm >= cfg["max_thermal_stress_mpa"]):
      fine.update(status="indeterminate", reason="coldplate-numerical-margin")
  return fine


def _solve_mesh(cfg: dict[str, Any], thermal_state: dict[str, Any], scale: float, output_dir: Path | None) -> dict[str, Any]:
  import netgen.occ as occ
  import ngsolve as ngs

  ngs.SetNumThreads(4)
  die_w_m = cfg["die_width_mm"] / 1000.0
  die_h_m = cfg["die_thickness_mm"] / 1000.0
  tim_h_m = thermal_state["tim"]["thickness_mm"] / 1000.0
  tim_k = thermal_state["tim"]["k_w_mk"]
  base_w_m = cfg["coldplate_width_mm"] / 1000.0
  base_h_m = cfg["base_thickness_mm"] / 1000.0
  q_die_w = thermal_state["gpu_die_power_w"]
  die_depth_m = cfg["die_depth_mm"] / 1000.0
  heat_flux_w_m2 = q_die_w / (die_w_m * die_depth_m)
  heat_flux_w_cm2 = heat_flux_w_m2 / 1.0e4

  t_coolant_c = thermal_state["tcs_coldplate_mean_c"]
  p_coolant_bar = thermal_state["coolant_pressure_abs_bar"]
  h_microchannel = cfg["microchannel_h_eff_w_m2k"]
  chf_limit_w_cm2 = cfg["chf_limit_w_cm2"]
  max_tj_c = cfg["max_junction_c"]
  max_stress_mpa = cfg["max_thermal_stress_mpa"]

  # Build 2D OCC geometry: silicon die (bottom) -> TIM -> copper coldplate base (top)
  si_face = occ.WorkPlane().MoveTo(-die_w_m / 2.0, 0.0).Rectangle(die_w_m, die_h_m).Face()
  si_face.name = "silicon"
  for e in si_face.edges:
    if abs(e.center.y) < 1e-6:
      e.name = "die_heat"

  tim_face = occ.WorkPlane().MoveTo(-die_w_m / 2.0, die_h_m).Rectangle(die_w_m, tim_h_m).Face()
  tim_face.name = "tim"

  cu_face = occ.WorkPlane().MoveTo(-base_w_m / 2.0, die_h_m + tim_h_m).Rectangle(base_w_m, base_h_m).Face()
  cu_face.name = "copper"
  top_y = die_h_m + tim_h_m + base_h_m
  for e in cu_face.edges:
    if abs(e.center.y - top_y) < 1e-6:
      e.name = "microchannel_conv"
    elif abs(abs(e.center.x) - base_w_m / 2.0) < 1e-6:
      e.name = "clamp_edge"

  geo = occ.Glue([si_face, tim_face, cu_face])
  mesh = ngs.Mesh(occ.OCCGeometry(geo, dim=2).GenerateMesh(maxh=0.002 * scale))

  # 1. Steady-state CHT thermal FEM (H1 order=2)
  fes_t = ngs.H1(mesh, order=2)
  u_t, v_t = fes_t.TnT()
  k_cf = ngs.CoefficientFunction(
    [K_SI if m == "silicon" else (tim_k if m == "tim" else K_CU) for m in mesh.GetMaterials()]
  )
  a_t = ngs.BilinearForm(fes_t)
  a_t += k_cf * ngs.grad(u_t) * ngs.grad(v_t) * ngs.dx
  a_t += h_microchannel * u_t * v_t * ngs.ds("microchannel_conv")
  a_t.Assemble()

  f_t = ngs.LinearForm(fes_t)
  f_t += heat_flux_w_m2 * v_t * ngs.ds("die_heat")
  f_t += h_microchannel * t_coolant_c * v_t * ngs.ds("microchannel_conv")
  f_t.Assemble()

  t_gf = ngs.GridFunction(fes_t)
  t_gf.vec.data = a_t.mat.Inverse(fes_t.FreeDofs()) * f_t.vec

  # Second-order H1 coefficients are not temperatures. Sample the physical field.
  def peak_on_face(width: float, y: float) -> float:
    return max(float(t_gf(mesh(width * (i / 256 - 0.5), y))) for i in range(257))

  t_junction_fem_c = peak_on_face(die_w_m, 0.0)
  t_cu_max_c = peak_on_face(base_w_m, die_h_m + tim_h_m)
  t_wall_max_c = peak_on_face(base_w_m, top_y)
  wall = mesh.Boundaries("microchannel_conv")
  t_wall_mean = float(ngs.Integrate(t_gf, mesh, ngs.BND, definedon=wall)) / base_w_m
  q_out_w = (t_wall_mean - t_coolant_c) * h_microchannel * base_w_m * die_depth_m
  # Uniform layered slab, exact for equal widths. Wider bases allow lateral spreading.
  t_slab = t_coolant_c + heat_flux_w_m2 * (
    die_h_m / K_SI + tim_h_m / tim_k + base_h_m / K_CU + 1.0 / h_microchannel
  )

  # CoolProp saturation temperature at coolant local pressure for boiling / CHF margin
  t_sat_c = float(CP.PropsSI("T", "P", p_coolant_bar * 1.0e5, "Q", 0, "Water")) - 273.15
  wall_superheat_k = round(t_wall_max_c - t_sat_c, 2)
  boiling_regime = "subcooled-single-phase" if t_wall_max_c < t_sat_c else "outside-single-phase-model"
  chf_ratio = round(heat_flux_w_cm2 / max(chf_limit_w_cm2, 1.0), 4)

  # 2. Coupled 2D plane-stress thermo-elastic FEM (VectorH1 order=2)
  t_ref_c = cfg["stress_free_temp_c"]
  fes_u = ngs.VectorH1(mesh, order=2, dirichlet="clamp_edge")
  u_el, v_el = fes_u.TnT()
  e_cf = ngs.CoefficientFunction(
    [E_SI if m == "silicon" else (E_TIM if m == "tim" else E_CU) for m in mesh.GetMaterials()]
  )
  nu_cf = ngs.CoefficientFunction(
    [NU_SI if m == "silicon" else (NU_TIM if m == "tim" else NU_CU) for m in mesh.GetMaterials()]
  )
  alpha_cf = ngs.CoefficientFunction(
    [ALPHA_SI if m == "silicon" else (ALPHA_TIM if m == "tim" else ALPHA_CU) for m in mesh.GetMaterials()]
  )
  mu_cf = e_cf / (2.0 * (1.0 + nu_cf))
  lam_cf = e_cf * nu_cf / (1.0 - nu_cf * nu_cf)

  def _eps(w: Any) -> Any:
    return 0.5 * (ngs.grad(w) + ngs.grad(w).trans)

  def _sig(w: Any) -> Any:
    ew = _eps(w)
    return 2.0 * mu_cf * ew + lam_cf * ngs.Trace(ew) * ngs.Id(2)

  a_el = ngs.BilinearForm(fes_u)
  a_el += ngs.InnerProduct(_sig(u_el), _eps(v_el)) * ngs.dx
  a_el.Assemble()

  eps_th = alpha_cf * (t_gf - t_ref_c) * ngs.Id(2)
  sig_th = 2.0 * mu_cf * eps_th + lam_cf * ngs.Trace(eps_th) * ngs.Id(2)
  f_el = ngs.LinearForm(fes_u)
  f_el += ngs.InnerProduct(sig_th, _eps(v_el)) * ngs.dx
  f_el.Assemble()

  u_gf = ngs.GridFunction(fes_u)
  u_gf.vec.data = a_el.mat.Inverse(fes_u.FreeDofs()) * f_el.vec

  sig_net = _sig(u_gf) - sig_th
  sxx, syy, sxy = sig_net[0, 0], sig_net[1, 1], sig_net[0, 1]
  # Sample the stress invariant directly. A linear L2 projection can become negative at vertices.
  vm_cf = ngs.sqrt(0.5 * ((sxx - syy)**2 + sxx**2 + syy**2) + 3.0 * sxy**2) / 1.0e6
  # Measure average stress in copper/silicon body (robust against corner singularities)
  cu_vm_avg_mpa = float(ngs.Integrate(vm_cf, mesh, definedon=mesh.Materials("copper"))) / max(
    float(ngs.Integrate(1.0, mesh, definedon=mesh.Materials("copper"))), 1e-12
  )
  si_vm_avg_mpa = float(ngs.Integrate(vm_cf, mesh, definedon=mesh.Materials("silicon"))) / max(
    float(ngs.Integrate(1.0, mesh, definedon=mesh.Materials("silicon"))), 1e-12
  )
  design_vm_mpa = max(cu_vm_avg_mpa, si_vm_avg_mpa)
  residual_el = f_el.vec.CreateVector()
  residual_el.data = f_el.vec - a_el.mat * u_gf.vec
  residual_el.data = ngs.Projector(fes_u.FreeDofs(), True) * residual_el
  relative_residuals = {
    "conduction": ngs.Norm(f_t.vec - a_t.mat * t_gf.vec) / ngs.Norm(f_t.vec),
    "elastic_free_dofs": ngs.Norm(residual_el) / max(ngs.Norm(f_el.vec), 1e-15),
    "heat_balance": abs(q_out_w - q_die_w) / q_die_w,
  }

  field_check = None
  vtk_path: str | None = None
  if output_dir is not None:
    output_dir.mkdir(parents=True, exist_ok=True)
    vtk_stem = output_dir / "coldplate_cht_fields"
    ngs.VTKOutput(
      mesh,
      coefs=[t_gf, vm_cf],
      names=["temp_c", "von_mises_mpa"],
      filename=str(vtk_stem),
      subdivision=1,
    ).Do()
    vtk_path = (output_dir / "coldplate_cht_fields.vtu").as_posix()
    field_check = inspect_plane_vtu(Path(vtk_path), magnitudes=("von_mises_mpa",), peak_c=t_junction_fem_c)
    expected_area = die_w_m * (die_h_m + tim_h_m) + base_w_m * base_h_m
    if not math.isclose(field_check["area_m2"], expected_area, rel_tol=1e-8):
      raise ValueError("coldplate field does not cover the model section")

  violations: list[dict[str, Any]] = []
  if t_junction_fem_c > max_tj_c or heat_flux_w_cm2 > chf_limit_w_cm2 or t_wall_max_c > t_sat_c + 15.0:
    violations.append(
      {
        "rule": "THM-L3-CHF-001",
        "domain": "THERMAL-L3-FEM",
        "target": "coldplate_cht",
        "message": (
          f"NGSolve coldplate CHT failed: Tj={t_junction_fem_c:.2f} C (max {max_tj_c:.1f} C), "
          f"q''={heat_flux_w_cm2:.1f} W/cm^2 (CHF {chf_limit_w_cm2:.1f}), wall={t_wall_max_c:.1f} C vs Tsat={t_sat_c:.1f} C."
        ),
      }
    )
  if design_vm_mpa > max_stress_mpa:
    violations.append(
      {
        "rule": "THM-L3-THERMAL-STRESS-001",
        "domain": "THERMAL-L3-FEM",
        "target": "coldplate_cht",
        "message": f"NGSolve coldplate thermo-elastic von Mises stress {design_vm_mpa:.1f} MPa > limit {max_stress_mpa:.1f} MPa.",
      }
    )

  return {
    "status": "fail" if violations else "pass",
    "solver": "NGSolve",
    "solver_version": solver_version(),
    "mesh_elements": int(mesh.ne),
    "thermal_dofs": int(fes_t.ndof),
    "elastic_dofs": int(fes_u.ndof),
    "die_heat_flux_w_cm2": round(heat_flux_w_cm2, 2),
    "chf_limit_w_cm2": chf_limit_w_cm2,
    "chf_utilization_ratio": chf_ratio,
    "coolant_t_sat_c": round(t_sat_c, 2),
    "mesh_maxh_m": 0.002 * scale,
    "relative_residuals": relative_residuals,
    "heat_out_w": q_out_w,
    "slab_no_spreading_c": t_slab,
    "slab_delta_k": t_junction_fem_c - t_slab,
    "microchannel_wall_mean_c": t_wall_mean,
    "microchannel_wall_peak_c": t_wall_max_c,
    "copper_peak_c": round(t_cu_max_c, 2),
    "wall_superheat_k": wall_superheat_k,
    "boiling_regime": boiling_regime,
    "junction_temp_fem_c": t_junction_fem_c,
    "max_junction_c": max_tj_c,
    "thermo_elastic_von_mises_mpa": design_vm_mpa,
    "mean_vm_mpa": {"copper": cu_vm_avg_mpa, "silicon": si_vm_avg_mpa},
    "max_thermal_stress_mpa": max_stress_mpa,
    "vtk_field_file": vtk_path, "field_check": field_check,
    "violations": violations,
  }
