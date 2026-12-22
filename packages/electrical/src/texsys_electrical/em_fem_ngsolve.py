"""L3 Coupled Electromagnetic-Thermal FEM solver powered by NGSolve + Netgen-OCCT."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

MU_0 = 4.0e-7 * math.pi
SIGMA_CU_20 = 5.8e7
ALPHA_CU = 0.00393
K_CU = 385.0
K_OIL_EFF = 16.0  # Rayleigh-Nusselt ONAN natural-convection effective oil conductivity [W/(m*K)]
K_CORE = 35.0


def solver_available() -> bool:
  """Return True when NGSolve + Netgen OCC backend is importable in the locked environment."""
  try:
    import netgen.occ  # noqa: F401
    import ngsolve  # noqa: F401

    return True
  except Exception:
    return False


def solver_version() -> str | None:
  """Return installed NGSolve version string if available."""
  try:
    import ngsolve

    return str(getattr(ngsolve, "__version__", "unknown"))
  except Exception:
    return None


def _solve_busbar_coupled_em_thermal(
  *,
  rms_current_a: float,
  peak_sc_ka: float,
  frequency_hz: float,
  ambient_c: float,
  bar_width_m: float,
  bar_height_m: float,
  pitch_m: float,
  support_span_m: float,
  h_conv_w_m2k: float,
  output_dir: Path | None,
) -> dict[str, Any]:
  """Solve 2D time-harmonic 3-phase eddy current + non-linear thermal FEM + peak Lorentz force in NGSolve."""
  import netgen.occ as occ
  import ngsolve as ngs
  import numpy as np

  ngs.SetNumThreads(4)
  omega = 2.0 * math.pi * frequency_hz
  centers_x = (-pitch_m, 0.0, pitch_m)
  domain_names = ("cu_a", "cu_b", "cu_c")

  bars: list[Any] = []
  for cx, dname in zip(centers_x, domain_names):
    wp = occ.WorkPlane().MoveTo(cx - bar_width_m / 2.0, -bar_height_m / 2.0)
    bar = wp.Rectangle(bar_width_m, bar_height_m).Face()
    bar.name = dname
    bar.edges.name = "cu_bnd"
    bars.append(bar)

  outer_w = max(0.80, 2.0 * pitch_m + 0.50)
  outer_h = max(0.70, bar_height_m + 0.50)
  air_box = occ.WorkPlane().MoveTo(-outer_w / 2.0, -outer_h / 2.0).Rectangle(outer_w, outer_h).Face()
  air_box.name = "air"
  air_box.edges.name = "outer"

  air_only = air_box - (bars[0] + bars[1] + bars[2])
  air_only.name = "air"
  geo = occ.Glue([air_only, bars[0], bars[1], bars[2]])

  maxh_cu = max(min(bar_width_m, bar_height_m) / 3.0, 0.004)
  for b in bars:
    b.maxh = maxh_cu
  mesh = ngs.Mesh(occ.OCCGeometry(geo, dim=2).GenerateMesh(maxh=0.05))

  fes_em = ngs.H1(mesh, order=2, complex=True, dirichlet="outer")
  fes_th = ngs.H1(mesh, order=2, definedon="cu_a|cu_b|cu_c")
  u_em, v_em = fes_em.TnT()
  u_th, v_th = fes_th.TnT()

  t_gf = ngs.GridFunction(fes_th)
  t_gf.Set(ngs.CoefficientFunction(ambient_c + 20.0))

  az_gf = ngs.GridFunction(fes_em)
  area_bar = bar_width_m * bar_height_m
  phases = (
    complex(rms_current_a, 0.0),
    complex(rms_current_a * math.cos(-2.0 * math.pi / 3.0), rms_current_a * math.sin(-2.0 * math.pi / 3.0)),
    complex(rms_current_a * math.cos(2.0 * math.pi / 3.0), rms_current_a * math.sin(2.0 * math.pi / 3.0)),
  )

  # Build rhs vectors per copper bar (for E_s = 1 V/m in each domain) and solve Picard loop
  rhs_units = []
  picard_iters = 0
  k_ac_dc = 1.0
  es_phasors = np.zeros(3, dtype=np.complex128)
  sigma_cf_final: Any = None
  az_basis = [ngs.GridFunction(fes_em) for _ in range(3)]

  for it in range(8):
    picard_iters = it + 1
    sigma_cf = SIGMA_CU_20 / (1.0 + ALPHA_CU * (t_gf - 20.0))
    sigma_cf_final = sigma_cf

    a_em = ngs.BilinearForm(fes_em)
    a_em += (1.0 / MU_0) * ngs.grad(u_em) * ngs.grad(v_em) * ngs.dx
    a_em += 1j * omega * sigma_cf * u_em * v_em * ngs.dx("cu_a|cu_b|cu_c")
    a_em.Assemble()
    inv_em = a_em.mat.Inverse(fes_em.FreeDofs())

    rhs_units = []
    for k, dname in enumerate(domain_names):
      lf = ngs.LinearForm(fes_em)
      lf += sigma_cf * v_em * ngs.dx(dname)
      lf.Assemble()
      az_basis[k].vec.data = inv_em * lf.vec
      rhs_units.append((dname, az_basis[k]))

    y_mat = np.zeros((3, 3), dtype=np.complex128)
    for m, dm in enumerate(domain_names):
      for k, _ in enumerate(domain_names):
        delta = 1.0 if m == k else 0.0
        cur_mk = ngs.Integrate(sigma_cf * (delta - 1j * omega * az_basis[k]), mesh, definedon=mesh.Materials(dm))
        y_mat[m, k] = complex(cur_mk)

    es_phasors = np.linalg.solve(y_mat, np.array(phases, dtype=np.complex128))
    az_gf.vec[:] = 0.0
    for k in range(3):
      az_gf.vec.data += complex(es_phasors[k]) * az_basis[k].vec

    # Build piecewise axial field E_s and Joule heat source q_em = |J_z|^2 / sigma
    es_per_mat = [complex(es_phasors[0]), complex(es_phasors[1]), complex(es_phasors[2])]
    q_terms = []
    p_ac = 0.0
    p_dc = 0.0
    for k, dname in enumerate(domain_names):
      jz_k = sigma_cf * (ngs.CoefficientFunction(es_per_mat[k]) - 1j * omega * az_gf)
      q_k = ngs.Norm(jz_k) ** 2 / sigma_cf
      q_terms.append((dname, q_k))
      p_ac += float(ngs.Integrate(q_k, mesh, definedon=mesh.Materials(dname)))
      sig_avg = float(ngs.Integrate(sigma_cf, mesh, definedon=mesh.Materials(dname))) / area_bar
      p_dc += (abs(phases[k]) ** 2) / (sig_avg * area_bar)
    k_ac_dc = max(1.0, p_ac / max(p_dc, 1e-12))

    # Solve steady thermal conduction in copper bars with boundary Robin cooling
    a_th = ngs.BilinearForm(fes_th)
    a_th += K_CU * ngs.grad(u_th) * ngs.grad(v_th) * ngs.dx("cu_a|cu_b|cu_c")
    a_th += h_conv_w_m2k * u_th * v_th * ngs.ds("cu_bnd")
    a_th.Assemble()

    lf_th = ngs.LinearForm(fes_th)
    for dname, q_k in q_terms:
      lf_th += q_k * v_th * ngs.dx(dname)
    lf_th += h_conv_w_m2k * ambient_c * v_th * ngs.ds("cu_bnd")
    lf_th.Assemble()

    t_next = ngs.GridFunction(fes_th)
    t_next.vec.data = a_th.mat.Inverse(fes_th.FreeDofs()) * lf_th.vec
    diff = max(abs(float(a) - float(b)) for a, b in zip(t_next.vec, t_gf.vec))
    t_gf.vec.data = t_next.vec
    if diff < 0.05:
      break

  # Reuse final admittance matrix for worst-case phase-to-phase peak short-circuit (+I_p, -I_p, 0)
  i_peak_a = peak_sc_ka * 1000.0
  sc_targets = np.array([complex(i_peak_a, 0.0), complex(-i_peak_a, 0.0), complex(0.0, 0.0)], dtype=np.complex128)
  es_sc = np.linalg.solve(y_mat, sc_targets)
  az_sc = ngs.GridFunction(fes_em)
  az_sc.vec[:] = 0.0
  for k in range(3):
    az_sc.vec.data += complex(es_sc[k]) * az_basis[k].vec

  # Instantaneous Lorentz force density f_x = Re(J_z) * Re(dA_z/dx) [N/m^2]
  forces_x_n_m: list[float] = []
  assert sigma_cf_final is not None
  for k, dname in enumerate(domain_names):
    jz_re = ngs.CoefficientFunction(sigma_cf_final * (ngs.CoefficientFunction(complex(es_sc[k])) - 1j * omega * az_sc)).real
    daz_dx_re = ngs.grad(az_sc)[0].real
    fx_k = float(ngs.Integrate(jz_re * daz_dx_re, mesh, definedon=mesh.Materials(dname)))
    forces_x_n_m.append(abs(fx_k))

  max_force_n_m = max(forces_x_n_m)
  support_force_kn = (max_force_n_m * support_span_m) / 1000.0
  # Edgewise section modulus W = w * h^2 / 6 (busbars stacked in X with vertical 100mm height)
  w_section_m3 = (bar_width_m * (bar_height_m ** 2)) / 6.0
  bending_moment_nm = (max_force_n_m * (support_span_m ** 2)) / 10.0
  bending_stress_mpa = (bending_moment_nm / max(w_section_m3, 1e-12)) / 1.0e6

  cu_dofs = [float(t_gf.vec[i]) for i in range(fes_th.ndof) if fes_th.FreeDofs()[i] and math.isfinite(float(t_gf.vec[i]))]
  hotspot_c = max(cu_dofs) if cu_dofs else ambient_c
  avg_cu_c = float(ngs.Integrate(t_gf, mesh, definedon=mesh.Materials("cu_a|cu_b|cu_c"))) / (3.0 * area_bar)

  vtk_path: str | None = None
  if output_dir is not None:
    output_dir.mkdir(parents=True, exist_ok=True)
    vtk_file = output_dir / "em_thermal_fields"
    b_mag = ngs.Norm(ngs.grad(az_gf))
    j_cf = ngs.IfPos(
      ngs.CoefficientFunction([1.0 if m in domain_names else -1.0 for m in mesh.GetMaterials()]),
      ngs.Norm(
        sigma_cf_final
        * (
          ngs.CoefficientFunction(
            [
              ngs.CoefficientFunction(complex(es_phasors[domain_names.index(m)])) if m in domain_names else 0.0
              for m in mesh.GetMaterials()
            ]
          )
          - 1j * omega * az_gf
        )
      )
      / 1.0e6,
      0.0,
    )
    t_viz = ngs.GridFunction(ngs.H1(mesh, order=2))
    t_viz.Set(
      ngs.IfPos(
        ngs.CoefficientFunction([1.0 if m in domain_names else -1.0 for m in mesh.GetMaterials()]),
        t_gf,
        ambient_c,
      )
    )
    ngs.VTKOutput(
      mesh,
      coefs=[b_mag, j_cf, t_viz],
      names=["abs_B_tesla", "abs_J_a_mm2", "temp_c"],
      filename=str(vtk_file),
      subdivision=1,
    ).Do()
    vtk_path = (output_dir / "em_thermal_fields.vtu").as_posix()

  return {
    "mesh_elements": int(mesh.ne),
    "em_dofs": int(fes_em.ndof),
    "thermal_dofs": int(fes_th.ndof),
    "picard_iterations": picard_iters,
    "rms_current_a": round(rms_current_a, 2),
    "peak_short_circuit_ka": round(peak_sc_ka, 3),
    "ac_dc_resistance_ratio": round(k_ac_dc, 4),
    "busbar_avg_c": round(avg_cu_c, 2),
    "busbar_hotspot_c": round(hotspot_c, 2),
    "peak_lorentz_force_n_per_m": round(max_force_n_m, 2),
    "insulator_support_force_kn": round(support_force_kn, 3),
    "busbar_bending_stress_mpa": round(bending_stress_mpa, 2),
    "vtk_field_file": vtk_path,
  }


def _solve_transformer_axisymmetric_thermal(
  *,
  p0_kw: float,
  pk_kw: float,
  loading_pct: float,
  ambient_c: float,
) -> dict[str, Any]:
  """Solve 2D axisymmetric (r-z) steady thermal FEM for ONAN transformer core + winding + oil."""
  import netgen.occ as occ
  import ngsolve as ngs

  # Axisymmetric r-z cross section dimensions [m]
  core_box = occ.WorkPlane().MoveTo(0.0, 0.18).Rectangle(0.22, 1.30).Face()
  core_box.name = "core"
  wdg_box = occ.WorkPlane().MoveTo(0.24, 0.22).Rectangle(0.14, 1.22).Face()
  wdg_box.name = "winding"
  tank = occ.WorkPlane().MoveTo(0.0, 0.0).Rectangle(0.70, 1.75).Face()
  tank.name = "oil"
  for edge in tank.edges:
    # Keep symmetry axis r=0 adiabatic (natural Neumann); convect outer tank boundaries
    if edge.center.x > 1e-6:
      edge.name = "tank_wall"

  oil_only = tank - (core_box + wdg_box)
  oil_only.name = "oil"
  geo = occ.Glue([oil_only, core_box, wdg_box])
  mesh = ngs.Mesh(occ.OCCGeometry(geo, dim=2).GenerateMesh(maxh=0.06))

  fes = ngs.H1(mesh, order=2)
  u, v = fes.TnT()
  r_coord = ngs.x
  k_cf = ngs.CoefficientFunction(
    [K_CORE if m == "core" else (18.0 if m == "winding" else K_OIL_EFF) for m in mesh.GetMaterials()]
  )

  # Cylinder volumes = pi * (r2^2 - r1^2) * height
  vol_core = math.pi * (0.22 ** 2) * 1.30
  vol_wdg = math.pi * (0.38 ** 2 - 0.24 ** 2) * 1.22
  q_core = (p0_kw * 1000.0) / vol_core
  load_pu = loading_pct / 100.0
  q_wdg = (pk_kw * 1000.0 * (load_pu ** 2)) / vol_wdg

  # Corrugated radiator finned ONAN tank (equivalent ~4.5x fin area * ~10.7 W/(m2*K))
  h_tank_eff = 48.0
  a_mat = ngs.BilinearForm(fes)
  a_mat += 2.0 * math.pi * r_coord * k_cf * ngs.grad(u) * ngs.grad(v) * ngs.dx
  a_mat += 2.0 * math.pi * r_coord * h_tank_eff * u * v * ngs.ds("tank_wall")
  a_mat.Assemble()

  lf = ngs.LinearForm(fes)
  lf += 2.0 * math.pi * r_coord * q_core * v * ngs.dx("core")
  lf += 2.0 * math.pi * r_coord * q_wdg * v * ngs.dx("winding")
  lf += 2.0 * math.pi * r_coord * h_tank_eff * ambient_c * v * ngs.ds("tank_wall")
  lf.Assemble()

  t_gf = ngs.GridFunction(fes)
  t_gf.vec.data = a_mat.mat.Inverse(fes.FreeDofs()) * lf.vec

  fes_wdg = ngs.H1(mesh, order=2, definedon="winding")
  t_wdg = ngs.GridFunction(fes_wdg)
  t_wdg.Set(t_gf)
  wdg_dofs = [float(t_wdg.vec[i]) for i in range(fes_wdg.ndof) if fes_wdg.FreeDofs()[i] and math.isfinite(float(t_wdg.vec[i]))]
  hotspot_c = max(wdg_dofs) if wdg_dofs else ambient_c
  top_oil_c = float(ngs.Integrate(2.0 * math.pi * r_coord * t_gf, mesh, definedon=mesh.Materials("oil"))) / float(
    ngs.Integrate(2.0 * math.pi * r_coord, mesh, definedon=mesh.Materials("oil"))
  )

  return {
    "mesh_elements": int(mesh.ne),
    "dofs": int(fes.ndof),
    "loading_percent": round(loading_pct, 2),
    "transformer_top_oil_c": round(top_oil_c, 2),
    "transformer_hotspot_c": round(hotspot_c, 2),
  }


def run_l3_em_thermal_fem(
  study: dict[str, Any],
  network_results: dict[str, Any],
  *,
  output_dir: Path | None = None,
) -> dict[str, Any]:
  """Execute L3 NGSolve coupled EM-thermal busbar + Lorentz + ONAN transformer winding FEM."""
  cfg = study.get("l3_em_fem") or {}
  ambient_c = float(study.get("ambient_c", 35.0))
  freq_hz = float(cfg.get("frequency_hz", 50.0))

  # Extract busbar current and sending-bus peak short circuit from pandapower results
  branches_res = network_results.get("branches") or {}
  buses_res = network_results.get("buses") or {}
  busbar_branch = next(
    (b for b in (study.get("branches") or []) if isinstance(b, dict) and b.get("kind") == "busbar"),
    None,
  )
  rms_a = 1200.0
  peak_sc_ka = 75.0
  if busbar_branch is not None:
    bid = str(busbar_branch["id"])
    if bid in branches_res:
      rms_a = float(branches_res[bid].get("current_a", rms_a))
    fbus = str(busbar_branch.get("from_bus", ""))
    if fbus in buses_res:
      peak_sc_ka = float(buses_res[fbus].get("ip_max_ka", peak_sc_ka))
  if cfg.get("rms_current_a") is not None:
    rms_a = float(cfg["rms_current_a"])
  if cfg.get("peak_short_circuit_ka") is not None:
    peak_sc_ka = float(cfg["peak_short_circuit_ka"])

  busbar_res = _solve_busbar_coupled_em_thermal(
    rms_current_a=rms_a,
    peak_sc_ka=peak_sc_ka,
    frequency_hz=freq_hz,
    ambient_c=ambient_c,
    bar_width_m=float(cfg.get("bar_width_mm", 10.0)) / 1000.0,
    bar_height_m=float(cfg.get("bar_height_mm", 100.0)) / 1000.0,
    pitch_m=float(cfg.get("phase_pitch_mm", 80.0)) / 1000.0,
    support_span_m=float(cfg.get("support_span_m", 0.35)),
    h_conv_w_m2k=float(cfg.get("busbar_h_conv_w_m2k", 14.0)),
    output_dir=output_dir,
  )

  # Extract oil transformer operating loading from pandapower results
  trafos_res = network_results.get("transformers") or {}
  oil_tx = next(
    (t for t in (study.get("transformers") or []) if isinstance(t, dict) and "oil" in str(t.get("module_slug", "")).lower()),
    None,
  )
  loading_pct = 50.0
  p0_kw = 2.4
  pk_kw = 22.0
  if oil_tx is not None:
    tid = str(oil_tx["id"])
    p0_kw = float(oil_tx.get("pfe_kw", p0_kw))
    pk_kw = float(oil_tx.get("pk_kw", pk_kw))
    if tid in trafos_res:
      loading_pct = float(trafos_res[tid].get("loading_percent", loading_pct))
  if cfg.get("tx_loading_pct") is not None:
    loading_pct = float(cfg["tx_loading_pct"])

  tx_res = _solve_transformer_axisymmetric_thermal(
    p0_kw=p0_kw,
    pk_kw=pk_kw,
    loading_pct=loading_pct,
    ambient_c=ambient_c,
  )

  max_busbar_c = float(cfg.get("max_busbar_hotspot_c", 105.0))
  max_stress_mpa = float(cfg.get("max_bending_stress_mpa", 160.0))
  max_force_kn = float(cfg.get("max_support_force_kn", 25.0))
  max_tx_c = float(cfg.get("max_tx_hotspot_c", 98.0))

  violations: list[dict[str, Any]] = []
  if busbar_res["busbar_hotspot_c"] > max_busbar_c:
    violations.append(
      {
        "rule": "PWR-L3-THERMAL-001",
        "domain": "POWER-L3-FEM",
        "target": str((busbar_branch or {}).get("id", "BUSBAR")),
        "message": f"NGSolve coupled EM-thermal busbar hotspot {busbar_res['busbar_hotspot_c']:.2f} C > limit {max_busbar_c:.1f} C (k_ac={busbar_res['ac_dc_resistance_ratio']:.3f}).",
      }
    )
  if busbar_res["busbar_bending_stress_mpa"] > max_stress_mpa or busbar_res["insulator_support_force_kn"] > max_force_kn:
    violations.append(
      {
        "rule": "PWR-L3-LORENTZ-001",
        "domain": "POWER-L3-FEM",
        "target": str((busbar_branch or {}).get("id", "BUSBAR")),
        "message": f"NGSolve peak Lorentz force stress {busbar_res['busbar_bending_stress_mpa']:.1f} MPa / support {busbar_res['insulator_support_force_kn']:.2f} kN exceeds {max_stress_mpa:.1f} MPa / {max_force_kn:.1f} kN.",
      }
    )
  if tx_res["transformer_hotspot_c"] > max_tx_c:
    violations.append(
      {
        "rule": "PWR-L3-TX-HOTSPOT-001",
        "domain": "POWER-L3-FEM",
        "target": str((oil_tx or {}).get("id", "TX_OIL")),
        "message": f"NGSolve axisymmetric ONAN winding hotspot {tx_res['transformer_hotspot_c']:.2f} C > limit {max_tx_c:.1f} C.",
      }
    )

  return {
    "status": "fail" if violations else "pass",
    "solver": "NGSolve",
    "solver_version": solver_version(),
    "frequency_hz": freq_hz,
    "busbar_em_thermal": busbar_res,
    "transformer_axisymmetric_thermal": tx_res,
    "limits": {
      "max_busbar_hotspot_c": max_busbar_c,
      "max_bending_stress_mpa": max_stress_mpa,
      "max_support_force_kn": max_force_kn,
      "max_tx_hotspot_c": max_tx_c,
    },
    "violations": violations,
  }
