"""L3 Coupled Electromagnetic-Thermal FEM solver powered by NGSolve + Netgen-OCCT."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from texsys.evidence import finite_scalar, invalid_mesh_field
from texsys.field_evidence import inspect_plane_vtu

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
  scale: float,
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
  maxh_cu = min(bar_width_m / 2, 0.004) * scale
  for b in bars:
    b.maxh = maxh_cu
  geo = occ.Glue([air_only, *bars])
  mesh = ngs.Mesh(occ.OCCGeometry(geo, dim=2).GenerateMesh(maxh=0.05 * scale))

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
  picard_iters = 0
  k_ac_dc = 1.0
  es_phasors = np.zeros(3, dtype=np.complex128)
  sigma_cf_final: Any = None
  az_basis = [ngs.GridFunction(fes_em) for _ in range(3)]

  residual_history = []
  for it in range(16):
    picard_iters = it + 1
    sigma_cf = SIGMA_CU_20 / (1.0 + ALPHA_CU * (t_gf - 20.0))
    sigma_cf_final = sigma_cf

    a_em = ngs.BilinearForm(fes_em)
    a_em += (1.0 / MU_0) * ngs.grad(u_em) * ngs.grad(v_em) * ngs.dx
    a_em += 1j * omega * sigma_cf * u_em * v_em * ngs.dx("cu_a|cu_b|cu_c")
    a_em.Assemble()
    inv_em = a_em.mat.Inverse(fes_em.FreeDofs())

    em_residuals = []
    for k, dname in enumerate(domain_names):
      lf = ngs.LinearForm(fes_em)
      lf += sigma_cf * v_em * ngs.dx(dname)
      lf.Assemble()
      az_basis[k].vec.data = inv_em * lf.vec
      residual = lf.vec.CreateVector()
      residual.data = lf.vec - a_em.mat * az_basis[k].vec
      residual.data = ngs.Projector(fes_em.FreeDofs(), True) * residual
      em_residuals.append(ngs.Norm(residual) / ngs.Norm(lf.vec))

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
    k_ac_dc = p_ac / p_dc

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
    thermal_residual = ngs.Norm(lf_th.vec - a_th.mat * t_next.vec) / ngs.Norm(lf_th.vec)
    diff = max(abs(float(a) - float(b)) for a, b in zip(t_next.vec, t_gf.vec))
    residual_history.append(diff)
    t_gf.vec.data = t_next.vec
    if diff < 1e-3:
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
  # Force along X, bar axis Z: bending about Y. Simply supported span under uniform load.
  w_section_m3 = bar_height_m * bar_width_m**2 / 6.0
  bending_moment_nm = max_force_n_m * support_span_m**2 / 8.0
  bending_stress_mpa = bending_moment_nm / w_section_m3 / 1.0e6

  hotspot_c = max(
    float(t_gf(mesh(cx + bar_width_m * (i / 8 - 0.5), bar_height_m * (j / 64 - 0.5))))
    for cx in centers_x for i in range(9) for j in range(65)
  )
  avg_cu_c = float(ngs.Integrate(t_gf, mesh, definedon=mesh.Materials("cu_a|cu_b|cu_c"))) / (3.0 * area_bar)
  loss_out = float(ngs.Integrate(
    h_conv_w_m2k * (t_gf - ambient_c), mesh, ngs.BND, definedon=mesh.Boundaries("cu_bnd")
  ))
  phasor_power = sum((e * i.conjugate()).real for e, i in zip(es_phasors, phases))
  line_force = MU_0 * i_peak_a**2 / (2 * math.pi * pitch_m)

  field_check = None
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
    # Keep the undefined air-region temperature separate from the copper solution at interfaces.
    copper = ngs.CoefficientFunction([1.0 if m in domain_names else 0.0 for m in mesh.GetMaterials()])
    t_viz = ngs.IfPos(copper - 0.5, t_gf, ambient_c)
    ngs.VTKOutput(
      mesh,
      coefs=[b_mag, j_cf, t_viz, copper],
      names=["abs_B_tesla", "abs_J_a_mm2", "temp_c", "copper_mask"],
      filename=str(vtk_file),
      subdivision=1,
    ).Do()
    vtk_path = (output_dir / "em_thermal_fields.vtu").as_posix()
    field_check = inspect_plane_vtu(Path(vtk_path), magnitudes=("abs_B_tesla", "abs_J_a_mm2", "copper_mask"),
                                   peak_c=hotspot_c, background_c=ambient_c)
    if (not math.isclose(field_check["area_m2"], outer_w * outer_h, rel_tol=1e-8)
        or not math.isclose(field_check["copper_area_m2"], 3 * area_bar, rel_tol=1e-8)):
      raise ValueError("busbar field does not cover the model section")

  return {
    "mesh_elements": int(mesh.ne),
    "copper_maxh_m": maxh_cu,
    "picard_delta_history": residual_history,
    "relative_residuals": {
      "em_free_dofs": max(em_residuals), "thermal": thermal_residual,
      "current": float(np.max(np.abs(y_mat @ es_phasors - phases))) / rms_current_a,
      "heat_balance": abs(loss_out - p_ac) / p_ac,
      "phasor_power": abs(float(phasor_power) - p_ac) / p_ac,
    },
    "three_phase_joule_w_m": p_ac,
    "three_phase_dc_w_m": p_dc,
    "three_phase_convection_w_m": loss_out,
    "line_current_force_reference_n_m": line_force,
    "line_current_force_relative_difference": (max_force_n_m - line_force) / line_force,
    "section_modulus_y_m3": w_section_m3,
    "em_dofs": int(fes_em.ndof),
    "thermal_dofs": int(fes_th.ndof),
    "picard_iterations": picard_iters,
    "rms_current_a": round(rms_current_a, 2),
    "peak_short_circuit_ka": round(peak_sc_ka, 3),
    "ac_dc_resistance_ratio": round(k_ac_dc, 4),
    "busbar_avg_c": round(avg_cu_c, 2),
    "busbar_hotspot_c": hotspot_c,
    "peak_lorentz_force_n_per_m": max_force_n_m,
    "insulator_support_force_kn": support_force_kn,
    "busbar_bending_stress_mpa": bending_stress_mpa,
    "vtk_field_file": vtk_path, "field_check": field_check,
  }


def _solve_transformer_axisymmetric_thermal(
  *,
  p0_kw: float,
  pk_kw: float,
  loading_pct: float,
  ambient_c: float,
  scale: float,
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
  mesh = ngs.Mesh(occ.OCCGeometry(geo, dim=2).GenerateMesh(maxh=0.06 * scale))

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

  hotspot_c = max(
    float(t_gf(mesh(0.24 + 0.14 * i / 16, 0.22 + 1.22 * j / 64)))
    for i in range(17) for j in range(65)
  )
  q_in = vol_core * q_core + vol_wdg * q_wdg
  q_out = float(ngs.Integrate(
    2.0 * math.pi * r_coord * h_tank_eff * (t_gf - ambient_c), mesh, ngs.BND,
    definedon=mesh.Boundaries("tank_wall"),
  ))
  top_oil_c = float(ngs.Integrate(2.0 * math.pi * r_coord * t_gf, mesh, definedon=mesh.Materials("oil"))) / float(
    ngs.Integrate(2.0 * math.pi * r_coord, mesh, definedon=mesh.Materials("oil"))
  )

  return {
    "mesh_elements": int(mesh.ne),
    "dofs": int(fes.ndof),
    "relative_residuals": {
      "heat_balance": abs(q_out - q_in) / q_in,
      "thermal": ngs.Norm(lf.vec - a_mat.mat * t_gf.vec) / ngs.Norm(lf.vec),
    },
    "heat_in_w": q_in, "heat_out_w": q_out,
    "loading_percent": round(loading_pct, 2),
    "transformer_mean_oil_c": round(top_oil_c, 2),
    "transformer_hotspot_c": hotspot_c,
  }


def run_l3_em_thermal_fem(
  study: dict[str, Any],
  network_results: dict[str, Any],
  *,
  output_dir: Path | None = None,
) -> dict[str, Any]:
  """Execute L3 NGSolve coupled EM-thermal busbar + Lorentz + ONAN transformer winding FEM."""
  cfg = study.get("l3_em_fem") or {}
  for key in (
    "bar_width_mm", "bar_height_mm", "phase_pitch_mm", "support_span_m", "frequency_hz", "busbar_h_conv_w_m2k",
    "max_busbar_hotspot_c", "max_bending_stress_mpa", "max_support_force_kn", "max_tx_hotspot_c",
  ):
    value = cfg.get(key)
    if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
      return {"status": "indeterminate", "reason": f"missing-or-invalid-{key}"}
  if cfg["phase_pitch_mm"] <= cfg["bar_width_mm"]:
    return {"status": "indeterminate", "reason": "overlapping-conductors"}
  if not finite_scalar(study.get("ambient_c")) or study["ambient_c"] <= -273.15:
    return {"status":"indeterminate","reason":"missing-or-invalid-ambient"}
  ambient_c = float(study["ambient_c"])
  freq_hz = cfg["frequency_hz"]
  bars = [b for b in study["branches"] if b.get("kind") == "busbar"]
  oils = [t for t in study["transformers"] if "oil" in t["module_slug"].lower()]
  if len(bars) != 1 or len(oils) != 1 or bars[0]["parallel_runs"] != 1:
    return {"status": "indeterminate", "reason": "unsupported-fem-topology"}
  busbar_branch, oil_tx = bars[0], oils[0]
  bid, tid = busbar_branch["id"], oil_tx["id"]
  rms_a = network_results["branches"][bid]["current_a"]
  peak_sc_ka = network_results["buses"][busbar_branch["from_bus"]]["ip_max_ka"]
  loading_pct = network_results["transformers"][tid]["loading_percent"]
  # A sensitivity run may only increase a load. Keep the native flow for comparison.
  operating = {"rms_current_a": rms_a, "peak_short_circuit_ka": peak_sc_ka, "tx_loading_pct": loading_pct}
  for name, val in operating.items():
    if not finite_scalar(val) or val <= 0 or not finite_scalar(cfg.get(name, val)) or cfg.get(name, val) < val:
      return {"status": "indeterminate", "reason": f"invalid-or-reduced-{name}"}
  rms_a = cfg.get("rms_current_a", rms_a)
  peak_sc_ka = cfg.get("peak_short_circuit_ka", peak_sc_ka)
  loading_pct = cfg.get("tx_loading_pct", loading_pct)

  runs = []
  tx_runs = []
  for scale in (1.0, 0.75, 0.5):
    runs.append(_solve_busbar_coupled_em_thermal(
      rms_current_a=rms_a, peak_sc_ka=peak_sc_ka, frequency_hz=freq_hz, ambient_c=ambient_c,
      bar_width_m=cfg["bar_width_mm"] / 1000.0, bar_height_m=cfg["bar_height_mm"] / 1000.0,
      pitch_m=cfg["phase_pitch_mm"] / 1000.0, support_span_m=cfg["support_span_m"],
      h_conv_w_m2k=cfg["busbar_h_conv_w_m2k"], scale=scale, output_dir=output_dir if scale == 0.5 else None,
    ))
    tx_runs.append(_solve_transformer_axisymmetric_thermal(
      p0_kw=oil_tx["pfe_kw"], pk_kw=oil_tx["pk_kw"], loading_pct=loading_pct, ambient_c=ambient_c, scale=scale,
    ))
    bar, tx = runs[-1], tx_runs[-1]
    invalid = invalid_mesh_field(
      bar, residuals=("em_free_dofs", "thermal", "current", "heat_balance", "phasor_power"),
      quantities=("busbar_hotspot_c", "peak_lorentz_force_n_per_m", "busbar_bending_stress_mpa",
                  "insulator_support_force_kn", "three_phase_joule_w_m", "three_phase_convection_w_m",
                  "line_current_force_reference_n_m", "section_modulus_y_m3"),
    )
    history = bar.get("picard_delta_history")
    if not invalid and (not isinstance(history, list) or not history or len(history) != bar.get("picard_iterations")
                        or any(not finite_scalar(x) or x < 0 for x in history)):
      invalid = "picard_delta_history"
    if not invalid:
      loss = bar["three_phase_joule_w_m"]
      if min(loss, bar["peak_lorentz_force_n_per_m"], bar["section_modulus_y_m3"]) <= 0:
        invalid = "nonpositive-loss-force-or-section"
      elif not math.isclose(abs(loss-bar["three_phase_convection_w_m"])/loss,
                            bar["relative_residuals"]["heat_balance"], abs_tol=1e-12):
        invalid = "three_phase_convection_w_m"
    target = bid
    if not invalid:
      target = tid
      invalid = invalid_mesh_field(
        tx, residuals=("heat_balance", "thermal"),
        quantities=("transformer_hotspot_c", "transformer_mean_oil_c", "heat_in_w", "heat_out_w"),
      )
      expected = 1000 * (oil_tx["pfe_kw"] + oil_tx["pk_kw"] * (loading_pct / 100)**2)
      if not invalid and (expected <= 0 or not math.isclose(expected, tx["heat_in_w"], rel_tol=1e-10)
                          or not math.isclose(abs(tx["heat_out_w"]-expected)/expected,
                                              tx["relative_residuals"]["heat_balance"], abs_tol=1e-12)):
        invalid = "transformer-heat-balance"
    if invalid:
      return {"status":"indeterminate", "mesh_converged":False, "reason":"invalid-power-mesh-evidence",
              "target":target, "field":invalid, "mesh_scale":scale, "mesh_study":runs[:-1],
              "transformer_mesh_study":tx_runs[:-1]}
  busbar_res, tx_res = runs[-1], tx_runs[-1]
  delta_t = abs(busbar_res["busbar_hotspot_c"] - runs[-2]["busbar_hotspot_c"])
  delta_tx = abs(tx_res["transformer_hotspot_c"] - tx_runs[-2]["transformer_hotspot_c"])
  delta_force = abs(busbar_res["peak_lorentz_force_n_per_m"] / runs[-2]["peak_lorentz_force_n_per_m"] - 1)
  converged = (
    all(a["mesh_elements"] < b["mesh_elements"] for seq in (runs, tx_runs) for a, b in zip(seq, seq[1:]))
    and all(max(r["relative_residuals"].values()) < 1e-7 for r in runs + tx_runs)
    and all(r["picard_delta_history"][-1] < 1e-3 for r in runs)
    and delta_t < 0.25 and delta_tx < 0.25 and delta_force < 0.01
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

  line_force = busbar_res["line_current_force_reference_n_m"]
  span = cfg["support_span_m"]
  line_stress = line_force * span**2 / 8.0 / busbar_res["section_modulus_y_m3"] / 1e6
  margin_uncertain = (
    busbar_res["busbar_hotspot_c"] + delta_t >= max_busbar_c
    or tx_res["transformer_hotspot_c"] + delta_tx >= max_tx_c
    or max(line_stress, (1 + delta_force) * busbar_res["busbar_bending_stress_mpa"]) >= max_stress_mpa
    or max(line_force * span / 1000.0, (1 + delta_force) * busbar_res["insulator_support_force_kn"]) >= max_force_kn
  )
  reason = "mesh-or-residual-not-converged" if not converged else "model-margin-uncertain" if margin_uncertain else None
  return {
    "status": "fail" if violations else "indeterminate" if reason else "pass",
    "reason": reason,
    "mesh_study": runs,
    "transformer_mesh_study": tx_runs,
    "mesh_converged": converged,
    "last_delta_k": delta_t,
    "last_tx_delta_k": delta_tx,
    "last_force_relative_delta": delta_force,
    "line_current_bending_reference_mpa": line_stress,
    "model": {
      "scope": "2D straight copper bars, balanced RMS current, +Ip/-Ip/0 fault, simply supported uniform lateral load",
      "excluded": ["lap contact hotspot", "3D bends", "dynamic short-circuit amplification"],
      "materials": {"copper_sigma_20_s_m": SIGMA_CU_20, "copper_alpha_per_k": ALPHA_CU, "copper_k_w_mk": K_CU},
      "boundary": cfg, "ambient_c": ambient_c, "network_inputs": operating,
      "busbar": bid, "transformer": tid,
    },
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
