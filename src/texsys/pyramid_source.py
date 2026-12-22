"""Locked source inputs and necessary load bounds for the two-row teaching case."""

from __future__ import annotations

import hashlib
import math
from pathlib import Path
import re
from typing import Any

from texsys.evidence import canonical_digest, finite_scalar
from texsys.formal import _load_json
from texsys.locked_assets import locked_module, locked_package_roots
from texsys.project import inspect_project

INTENT = "src/aidc_pyramid.intent.json"
LAYOUT = "src/pyramid-layout.json"
SHELL = "src/steel-hall.spec.json"


class PyramidTraceValidationError(ValueError):
  def __init__(self, message: str, *, code: str = "PYRTRACE-INVALID") -> None:
    super().__init__(message)
    self.code = code


class BoundTrace(dict):
  """The caller supplies the trusted root. Never deserialize a filesystem authority."""

  def __init__(self, data, workspace: Path):
    super().__init__(data)
    self.workspace = workspace


def require(condition, detail, code="PYRTRACE-INVALID"):
  if not condition:
    raise PyramidTraceValidationError(detail, code=code)


def _positive(doc, keys):
  for key in keys.split():
    require(finite_scalar(doc.get(key)) and doc[key] > 0, f"Missing or invalid {key}", "PYRTRACE-INPUT")


def _digest(path: Path) -> str:
  return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def load_source(workspace: Path, supplied, overrides: dict, assets):
  root = workspace.expanduser().resolve()
  project = inspect_project(root)
  require(project and project.source == "src", "Expected a project with src/")
  paths = [root / "texsys.toml", root / "texsys.lock", *(root / "src").rglob("*")]
  for p in paths:
    require(p.resolve() == p and (p.is_file() or p.is_dir()), f"Missing or linked source {p}")
  for name in (INTENT, LAYOUT, SHELL):
    require((root / name).is_file(), f"Missing {name}", "PYRTRACE-MISSING-SOURCE")
  intent, layout, shell = [_load_json((root / p).read_text(encoding="utf-8")) for p in (INTENT, LAYOUT, SHELL)]
  require(all(isinstance(d, dict) and d.get("schema_version") == 1 for d in (intent, layout, shell)), "Invalid source schema.")
  require(intent["project_name"] == project.name, "Intent belongs to another project.")
  require(supplied is None or canonical_digest(supplied) == canonical_digest(intent), "Intent differs from project source.")
  require(set(overrides) <= {"outage_duration_s", "primary_beam_depth_m"}, "Unknown override.")
  _positive(overrides, " ".join(overrides))
  hall, thermal, electrical, hydro = (intent[k] for k in ("hall", "thermal", "electrical", "hydraulics"))
  _positive(hall, "length_m width_m primary_beam_depth_m secondary_beam_depth_m slab_soffit_z_m")
  _positive(thermal, "it_load_mw rack_kw liquid_fraction outage_duration_s max_coldplate_tj_c min_chf_margin")
  _positive(electrical, "busbar_rated_current_a line_voltage_v max_busbar_hotspot_c min_tcc_selectivity_s")
  _positive(hydro, "valve_slam_time_s max_moc_pressure_kpa_g")
  geo = shell["geometry"]
  require(hall["shell_spec"] == SHELL and shell["hall_id"] == "aidc-steel-hall-36x24x9"
          and geo["span_m"] == hall["width_m"] == 24 and geo["bay_spacing_m"] == 6
          and geo["bay_count"] == 6 and hall["length_m"] == 36 and geo["eave_height_m"] == 9,
          "Routing template requires the declared 36 x 24 x 9 m hall.")
  require(electrical["line_voltage_v"] == 415, "Only the 415 V reference is supported.")
  require(thermal["liquid_fraction"] <= 1, "Invalid heat split.")
  require(overrides.get("primary_beam_depth_m", hall["primary_beam_depth_m"]) < hall["slab_soffit_z_m"]
          and hall["secondary_beam_depth_m"] < hall["slab_soffit_z_m"], "Invalid beam depth.")
  equipment = layout["equipment"]
  seen = set()
  for item in equipment:
    key = item["id"]
    require(isinstance(key, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", key) and key not in seen, f"Equipment ID {key}")
    seen.add(key)
    _positive(item, "w d h")
    require(all(finite_scalar(item.get(k)) for k in ("x", "y", "z", "rot_z_deg")), f"Invalid transform {key}")
    item["visual_usd"] = assets[item["kind"]]
    if item["kind"] == "liquid-rack":
      require(item["row"] in ("A", "B") and key.startswith("RACK-" + item["row"]), f"Unmapped rack {key}")
      item["load_kw"] = thermal["rack_kw"]
    elif item["kind"] != "buffer-tank":
      _positive(item, "rated_kw")
  racks = [e for e in equipment if e["kind"] == "liquid-rack"]
  require({e["id"] for e in racks} == {f"RACK-{r}{i:02}" for r in "AB" for i in range(1, 13)}
          and thermal["rack_count"] == len(racks) and math.isclose(1000 * thermal["it_load_mw"], len(racks) * thermal["rack_kw"]),
          "Rack inventory and IT demand disagree.")
  for kind, ids in (("cdu", {"CDU-01", "CDU-02"}), ("chiller", {"CHILLER-01", "CHILLER-02"}),
                    ("switchgear", {"SWG-01", "SWG-02"}), ("buffer-tank", {"BUF-01"})):
    require({e["id"] for e in equipment if e["kind"] == kind} == ids, f"Incomplete {kind} inventory.")
  require(len({e["rated_kw"] for e in equipment if e["kind"] == "chiller"}) == 1, "Chillers must match the unit model.")
  specs = layout["candidates"]
  require(isinstance(specs, list) and specs, "No candidate inputs.")
  parents = {}
  for cand in specs:
    cid, parent, p = cand["candidate_id"], cand["parent_candidate_id"], cand["params"]
    require(isinstance(cid, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", cid) and cid not in parents
            and (parent is None or parent in parents), f"Invalid candidate lineage {cid}")
    if parent is None:
      p.setdefault("valve_closure_s", hydro["valve_slam_time_s"])
    _positive(p, "tcs_header_dn_mm buffer_tank_m3 phase_spacing_mm busbar_cross_section_mm2 valve_closure_s "
              "upstream_pickup_a upstream_delay_s branch_pickup_a branch_delay_s capex_musd pue wue")
    require(type(p["tcs_header_dn_mm"]) is int and p["tcs_header_dn_mm"] in {100, 150}
            and type(p["allow_web_sleeve"]) is bool and p["pue"] >= 1
            and finite_scalar(p.get("surge_arrestor_compliance")) and p["surge_arrestor_compliance"] >= 0,
            f"Unsupported parameters for {cid}")
    cand["edit_diff"] = {"changed_keys": sorted(k for k in p if parents.get(parent, {}).get(k) != p[k])}
    parents[cid] = p
  folder = Path(__file__).parent
  snapshot = {
    "files": {p.relative_to(root).as_posix(): _digest(p) for p in paths if p.is_file()},
    "kernel": canonical_digest({p.name: _digest(p) for p in sorted(folder.glob("*.py"))}),
    "overrides": overrides,
  }
  return intent, layout, snapshot


def materialize_visual_assets(root: Path, refs: dict, destination: Path):
  """Copy only locked view trees and build the shell from this project's source."""
  import shutil
  from tempfile import TemporaryDirectory
  from texsys.providers import load_shell_provider

  roots = locked_package_roots(root)
  destination.mkdir(parents=True, exist_ok=True)
  results = {}
  for key, ref in refs.items():
    module = locked_module(roots, ref.removesuffix("/assets/visual.usda"))
    source = module / "assets"
    require((source / "visual.usda").is_file(), f"Missing visual for {key}.")
    target = destination / key
    shutil.copytree(source, target)
    results[key] = target / "visual.usda"
  shell = load_shell_provider(workspace=root)
  with TemporaryDirectory() as tmp:
    staged = Path(tmp).resolve()
    (staged / "src").mkdir()
    shutil.copyfile(root / SHELL, staged / SHELL)
    report = shell.build_steel_hall_simready(staged, spec_file=SHELL)
    require(report["status"] == "pass", f"Shell build {report['status']}.")
    entry = staged / report["artifacts"]["root_usd"]
    shutil.copytree(entry.parent, destination / "shell")
    results["steel_hall"] = destination / "shell" / entry.name
  return results


def load_bounds(equipment: list[dict], intent: dict, *, failed: str | None = None) -> dict[str, Any]:
  """Even unity power factor and zero losses cannot deliver more than sqrt(3) U I."""
  electric = intent["electrical"]
  rows, diags = {}, []
  capacity = math.sqrt(3) * electric["line_voltage_v"] * electric["busbar_rated_current_a"] / 1000
  for row in "AB":
    racks = [e for e in equipment if e.get("row") == row and e["kind"] == "liquid-rack"]
    demand = math.fsum(e["load_kw"] for e in racks)
    rows[row] = {"racks": [e["id"] for e in racks], "it_kw": demand,
                 "unity_pf_upper_bound_kw": capacity, "margin_kw": capacity - demand}
    if demand > capacity:
      diags.append({"code": "EEO-BUS-IT-CAPACITY", "domain": "EEO", "target": "BUS-" + row, "severity": "error",
                    "message": f"{demand:g} kW IT exceeds even the lossless unity-PF upper bound of {capacity:.3f} kW."})
  cdus = {e["id"]: e["rated_kw"] for e in equipment if e["kind"] == "cdu" and e["id"] != failed}
  it = math.fsum(r["it_kw"] for r in rows.values())
  liquid = it * intent["thermal"]["liquid_fraction"]
  margin = math.fsum(cdus.values()) - liquid
  if margin < 0:
    for name in cdus:
      diags.append({"code": "TRC-CDU-AGGREGATE-CAPACITY", "domain": "TRC", "target": name, "severity": "error",
                    "message": f"Active CDU group short by {-margin:.3f} kW at {liquid:.3f} kW liquid duty."})
  return {"status": "fail" if diags else "pass", "rows": rows, "it_kw": it, "liquid_kw": liquid, "air_kw": it-liquid,
          "active_cdu_kw": cdus, "outage": failed, "liquid_margin_kw": margin, "diagnostics": diags}
