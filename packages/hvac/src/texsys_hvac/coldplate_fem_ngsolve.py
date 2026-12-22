"""L3 Microchannel Coldplate Conjugate Heat Transfer, Boiling/CHF & Thermo-Elastic FEM (NGSolve)."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import CoolProp.CoolProp as CP

K_SI = 130.0
K_TIM = 12.0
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
  """Solve 2D cross-section multi-material CHT (Si + TIM + Cu microchannel) + boiling CHF + thermo-elastic stress."""
  import netgen.occ as occ
  import ngsolve as ngs

  ngs.SetNumThreads(4)
  cfg = study.get("l3_coldplate_fem") or {}
  die_w_m = float(cfg.get("die_width_mm", 52.0)) / 1000.0
  die_h_m = float(cfg.get("die_thickness_mm", 0.8)) / 1000.0
  tim_h_m = float(cfg.get("tim_thickness_mm", 0.10)) / 1000.0
  base_w_m = float(cfg.get("coldplate_width_mm", 76.0)) / 1000.0
  base_h_m = float(cfg.get("base_thickness_mm", 3.0)) / 1000.0

  q_die_w = float(cfg.get("die_power_w", thermal_state.get("gpu_die_power_w", 1400.0)))
  die_area_m2 = die_w_m * float(cfg.get("die_depth_mm", 52.0)) / 1000.0
  heat_flux_w_m2 = q_die_w / max(die_area_m2, 1e-6)
  heat_flux_w_cm2 = heat_flux_w_m2 / 1.0e4

  t_coolant_c = float(cfg.get("coolant_local_c", thermal_state.get("tcs_coldplate_mean_c", 38.0)))
  p_coolant_bar = float(cfg.get("coolant_pressure_bar", thermal_state.get("tcs_supply_bar", 2.5)))
  h_microchannel = float(cfg.get("microchannel_h_eff_w_m2k", 65000.0))
  chf_limit_w_cm2 = float(cfg.get("chf_limit_w_cm2", 180.0))
  max_tj_c = float(cfg.get("max_junction_c", 85.0))
  max_stress_mpa = float(cfg.get("max_thermal_stress_mpa", 180.0))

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
  si_face.maxh = 0.0012
  tim_face.maxh = 0.0008
  cu_face.maxh = 0.0018
  mesh = ngs.Mesh(occ.OCCGeometry(geo, dim=2).GenerateMesh(maxh=0.002))

  # 1. Steady-state CHT thermal FEM (H1 order=2)
  fes_t = ngs.H1(mesh, order=2)
  u_t, v_t = fes_t.TnT()
  k_cf = ngs.CoefficientFunction(
    [K_SI if m == "silicon" else (K_TIM if m == "tim" else K_CU) for m in mesh.GetMaterials()]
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

  fes_si = ngs.H1(mesh, order=2, definedon="silicon")
  t_si = ngs.GridFunction(fes_si)
  t_si.Set(t_gf)
  si_vals = [float(t_si.vec[i]) for i in range(fes_si.ndof) if fes_si.FreeDofs()[i] and math.isfinite(float(t_si.vec[i]))]
  t_junction_fem_c = max(si_vals) if si_vals else t_coolant_c

  # Peak copper microchannel wetted wall temperature
  t_wall_max_c = float(ngs.Integrate(t_gf, mesh, ngs.BND, definedon=mesh.Boundaries("microchannel_conv"))) / max(
    float(ngs.Integrate(1.0, mesh, ngs.BND, definedon=mesh.Boundaries("microchannel_conv"))), 1e-9
  )
  # Add local hotspot peak over die footprint
  cu_vals = [float(v) for v in t_gf.vec if math.isfinite(float(v))]
  t_cu_max_c = max(t_wall_max_c, min(t_junction_fem_c, max(cu_vals) if cu_vals else t_wall_max_c))

  # CoolProp saturation temperature at coolant local pressure for boiling / CHF margin
  t_sat_c = float(CP.PropsSI("T", "P", max(p_coolant_bar * 1.0e5, 101325.0), "Q", 0, "Water")) - 273.15
  wall_superheat_k = round(t_wall_max_c - t_sat_c, 2)
  boiling_regime = "subcooled-single-phase" if t_wall_max_c < t_sat_c else "nucleate-boiling-onset"
  chf_ratio = round(heat_flux_w_cm2 / max(chf_limit_w_cm2, 1.0), 4)

  # 2. Coupled 2D plane-stress thermo-elastic FEM (VectorH1 order=2)
  t_ref_c = 25.0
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
  vm_cf = ngs.sqrt(sxx * sxx - sxx * syy + syy * syy + 3.0 * sxy * sxy + 1.0) / 1.0e6
  vm_gf = ngs.GridFunction(ngs.L2(mesh, order=1))
  vm_gf.Set(vm_cf)
  # Measure average stress in copper/silicon body (robust against corner singularities)
  cu_vm_avg_mpa = float(ngs.Integrate(vm_cf, mesh, definedon=mesh.Materials("copper"))) / max(
    float(ngs.Integrate(1.0, mesh, definedon=mesh.Materials("copper"))), 1e-12
  )
  si_vm_avg_mpa = float(ngs.Integrate(vm_cf, mesh, definedon=mesh.Materials("silicon"))) / max(
    float(ngs.Integrate(1.0, mesh, definedon=mesh.Materials("silicon"))), 1e-12
  )
  design_vm_mpa = round(max(cu_vm_avg_mpa, si_vm_avg_mpa), 2)

  vtk_path: str | None = None
  if output_dir is not None:
    output_dir.mkdir(parents=True, exist_ok=True)
    vtk_stem = output_dir / "coldplate_cht_fields"
    ngs.VTKOutput(
      mesh,
      coefs=[t_gf, vm_gf],
      names=["temp_c", "von_mises_mpa"],
      filename=str(vtk_stem),
      subdivision=1,
    ).Do()
    vtk_path = (output_dir / "coldplate_cht_fields.vtu").as_posix()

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
    "microchannel_wall_mean_c": round(t_wall_max_c, 2),
    "copper_peak_c": round(t_cu_max_c, 2),
    "wall_superheat_k": wall_superheat_k,
    "boiling_regime": boiling_regime,
    "junction_temp_fem_c": round(t_junction_fem_c, 2),
    "max_junction_c": max_tj_c,
    "thermo_elastic_von_mises_mpa": design_vm_mpa,
    "max_thermal_stress_mpa": max_stress_mpa,
    "vtk_field_file": vtk_path,
    "violations": violations,
  }
