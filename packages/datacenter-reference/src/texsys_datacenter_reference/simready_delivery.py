"""Project-owned SimReady OpenUSD whole-station scene delivery (peer to IFC4 coordination)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from texsys.evidence import canonical_digest, file_digest, write_json
from texsys.project import inspect_project
from texsys.simready_adapter import export_simready_scene_bundle, synthesize_fittings_and_hangers
from texsys.targets import TargetResult

from .checks import load_design
from .pod_layout import _world_space
from .spatial_design import MODELS, artifact, read_versioned, source_path, staged_json


def _problem(context: Any, output: Path, status: str, code: str, message: str) -> TargetResult:
  report = output.with_suffix(".validation.json")
  diagnostic = {"code": code, "message": message}
  write_json(report, {"schema_version": 1, "status": status, "diagnostics": [diagnostic]})
  return TargetResult(
    status,
    (artifact(context, "simready-validation", report, kind="diagnostic"),),
    diagnostics=(diagnostic,) if status != "indeterminate" else (),
    open_items=({"id": code, "impact": message},) if status == "indeterminate" else (),
  )


def build_simready_coordination(context: Any) -> TargetResult:
  """Export compiled AIDC station models into a SimReady-compliant OpenUSD scene package."""
  output = context.build_path / (context.output or "simready/aidc-coordination.usda")
  if output.suffix.lower() not in {".usda", ".usd"}:
    raise ValueError("SimReady coordination output must use a .usda or .usd extension.")
  if context.scope:
    return _problem(
      context,
      output,
      "fail",
      "SIMREADY_CONTRACT",
      "Whole-station SimReady coordination export does not accept partial scope filters.",
    )

  project = inspect_project(context.root)
  ifc_cfg_path = source_path(context, "ifc.json")
  if ifc_cfg_path.is_file():
    ifc_cfg = read_versioned(ifc_cfg_path)
    project_id = str(ifc_cfg.get("project_id") or project.name)
    project_title = str(ifc_cfg.get("name") or project.name)
  else:
    project_id = project.name
    project_title = project.name

  layout = staged_json(context, f"{MODELS}/layout.json")
  levels = staged_json(context, f"{MODELS}/levels.json")
  network = staged_json(context, f"{MODELS}/fws-network.json")
  pods = staged_json(context, f"{MODELS}/pod-layout.json")
  structure = staged_json(context, f"{MODELS}/structure.json")

  sdl_path = source_path(context, "system.sdl.json")
  design = load_design(sdl_path.parent, context.root)
  source_digests: dict[str, str] = {
    "system.sdl.json": file_digest(sdl_path),
  }
  for model_name in ("layout", "levels", "fws-network", "pod-layout", "structure"):
    source_digests[f"{model_name}.json"] = file_digest(context.build_path / MODELS / f"{model_name}.json")

  shell_elements: list[dict[str, Any]] = []
  for zone_id, row in sorted((levels.get("zones") or {}).items()):
    mn, mx = row["minimum_m"], row["maximum_m"]
    shell_elements.append({
      "id": f"zone_{zone_id}",
      "identity": f"zone/{zone_id}",
      "origin_m": mn,
      "size_m": [round(mx[i] - mn[i], 5) for i in range(3)],
      "category": "zone-envelope",
      "zone": zone_id,
      "color": (0.48, 0.52, 0.56),
      "source_file": f"{project.build}/{MODELS}/levels.json",
      "source_digest": source_digests["levels.json"],
    })
  for mem_id, mem in sorted((structure.get("members") or {}).items()):
    for part in mem.get("parts") or []:
      shell_elements.append({
        "id": f"struct_{mem_id}_{part['identity']}",
        "identity": f"structure/{mem_id}/{part['identity']}",
        "origin_m": part["origin"],
        "size_m": part["size"],
        "category": f"structure-{mem.get('kind', 'member')}",
        "color": (0.28, 0.36, 0.44) if mem.get("kind") != "foundation" else (0.56, 0.58, 0.62),
        "source_file": f"{project.build}/{MODELS}/structure.json",
        "source_digest": source_digests["structure.json"],
      })

  equipment: list[dict[str, Any]] = []
  busbars: list[dict[str, Any]] = []
  pod_map = pods.get("pods") or {}
  for key, row in sorted((layout.get("objects") or {}).items()):
    instance = design.instances[key]
    mn, mx = row["minimum_m"], row["maximum_m"]
    sz = [round(mx[i] - mn[i], 5) for i in range(3)]
    base_entry = {
      "id": key,
      "identity": f"asset/{key}",
      "origin_m": mn,
      "size_m": sz,
      "family": instance.family,
      "module": row["module"],
      "zone": row["zone"],
      "discipline": row["discipline"],
      "category": instance.family,
      "model_number": instance.family,
      "weight_kg": float(instance.parameters.get("dry_mass_kg") or 500.0),
      "source_file": f"{project.build}/{MODELS}/layout.json",
      "source_digest": source_digests["layout.json"],
    }
    if instance.family == "busway":
      busbars.append(base_entry)
    elif instance.family == "steel-frame-bay":
      continue  # Detailed steel frame members are emitted from structure.json
    else:
      equipment.append(base_entry)
      if key in pod_map:
        for child, part in sorted((pod_map[key].get("local_equipment") or {}).items()):
          shape = _world_space(part, row)
          cmn, cmx = shape["minimum_m"], shape["maximum_m"]
          equipment.append({
            "id": f"{key}_{child}",
            "identity": f"asset/{key}/{child}",
            "origin_m": cmn,
            "size_m": [round(cmx[i] - cmn[i], 5) for i in range(3)],
            "family": part["family"],
            "module": part.get("document") or "",
            "zone": row["zone"],
            "discipline": "it",
            "category": part["family"],
            "model_number": part["family"],
            "weight_kg": 1200.0 if "rack" in part["family"] else 650.0,
            "source_file": f"{project.build}/{MODELS}/pod-layout.json",
            "source_digest": source_digests["pod-layout.json"],
          })

  pipes: list[dict[str, Any]] = []
  nodes = network.get("nodes") or {}
  for key, seg in sorted((network.get("segments") or {}).items()):
    pts = seg.get("points_m") or [nodes[seg["from"]], nodes[seg["to"]]]
    hyd = seg.get("hydraulic_section") if isinstance(seg.get("hydraulic_section"), dict) else {}
    od = float(hyd.get("outside_m") or seg.get("outside_diameter_m") or 0.168)
    pipes.append({
      "id": f"fws_pipe_{key}",
      "identity": f"fws/pipe/{key}",
      "net_id": f"FWS-{seg.get('leg', 'supply')}",
      "p0_m": pts[0],
      "p1_m": pts[1],
      "outside_diameter_m": od,
      "outside_diameter_mm": round(od * 1000.0, 2),
      "discipline": "fws",
      "leg": seg.get("leg", "supply"),
      "source_file": f"{project.build}/{MODELS}/fws-network.json",
      "source_digest": source_digests["fws-network.json"],
    })
  for key, buf in sorted((network.get("buffers") or {}).items()):
    bmn, bmx = buf["body"]["minimum_m"], buf["body"]["maximum_m"]
    equipment.append({
      "id": f"buffer_{key}",
      "identity": f"fws/buffer/{key}",
      "origin_m": bmn,
      "size_m": [round(bmx[i] - bmn[i], 5) for i in range(3)],
      "family": "buffer-tank",
      "discipline": "mechanical",
      "category": "fws-buffer",
      "weight_kg": float(buf.get("working_volume_m3") or 5.0) * 1000.0,
      "source_file": f"{project.build}/{MODELS}/fws-network.json",
      "source_digest": source_digests["fws-network.json"],
    })

  fittings, hangers = synthesize_fittings_and_hangers(pipes)
  for node_id, fit in sorted((network.get("fittings") or {}).items()):
    fittings.append({
      "id": f"fws_fitting_{node_id}",
      "identity": f"fws/junction/{node_id}",
      "kind": str(fit.get("kind") or "tee"),
      "center_m": list(fit["point_m"]),
      "size_m": [0.22, 0.22, 0.22],
      "discipline": "fws",
      "source_file": f"{project.build}/{MODELS}/fws-network.json",
      "source_digest": source_digests["fws-network.json"],
    })

  connection_points: list[dict[str, Any]] = []
  for role, objects in sorted((network.get("ports") or {}).items()):
    for name, legs in sorted(objects.items()):
      for leg, row in sorted(legs.items()):
        connection_points.append({
          "id": f"{name}_fws_{leg}",
          "identity": f"asset/{name}/fws_{leg}",
          "position_m": list(row["point_m"]),
          "normal": [0.0, 0.0, 1.0],
          "connection_type": f"fws-{leg}-{role}",
        })

  scene_spec = {
    "project_name": project_title,
    "project_id": project_id,
    "source_digests": source_digests,
    "shell_elements": shell_elements,
    "equipment": equipment,
    "pipes": pipes,
    "fittings": fittings,
    "busbars": busbars,
    "hangers": hangers,
    "connection_points": connection_points,
  }
  exported = export_simready_scene_bundle(scene_spec, output)

  validation_path = output.with_suffix(".validation.json")
  validation_report = {
    "schema_version": 1,
    "status": exported["status"],
    "profile": context.profile,
    "project_id": project_id,
    "aif_compliant": exported["aif_compliant"],
    "composition_errors": exported["composition_errors"],
    "input_digest": canonical_digest(context.inputs),
    "usd_digest": exported["usd_digest"],
    "counts": exported["counts"],
    "source_digests": source_digests,
    "engineering_acceptance": "not-assessed",
  }
  write_json(validation_path, validation_report)
  manifest_path = Path(exported["manifest_path"])
  out_dir = output.parent
  arts = exported["artifacts"]

  return TargetResult(
    exported["status"],
    (
      artifact(context, "simready-coordination", output),
      artifact(context, "simready-properties", out_dir / arts["properties_usd"]),
      artifact(context, "simready-connection-points", out_dir / arts["connection_points_usd"]),
      artifact(context, "simready-external-payload", out_dir / arts["external_payload_usd"]),
      artifact(context, "simready-internal-payload", out_dir / arts["internal_payload_usd"]),
      artifact(context, "simready-manifest", manifest_path),
      artifact(context, "simready-validation", validation_path, kind="diagnostic"),
    ),
    diagnostics=tuple({"code": "SIMREADY_EXPORT", "message": msg} for msg in exported.get("issues", [])),
    details={
      **exported["counts"],
      "aif_compliant": exported["aif_compliant"],
      "engineering_acceptance": "not-assessed",
    },
  )
