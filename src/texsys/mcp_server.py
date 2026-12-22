"""Standard Model Context Protocol (MCP) server over stdio for texsys.

Exposes deterministic System Design Automation capabilities (project metadata,
dual-anchored diagnostics, task catalog & execution, design inspect/plan/apply,
and PEX status) to Antigravity IDE, VS Code, Claude Code, and Tex Studio agents.
"""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import sys
from typing import Any, BinaryIO

from texsys.diagnostics import (
  DIAGNOSTICS_SCHEMA_VERSION,
  collect_project_diagnostics,
  diagnostics_to_agent_feedback,
  diagnostics_to_sarif,
)
from texsys.editing import (
  apply_edit,
  apply_edit_checked,
  design_edit_capabilities,
  plan_edit,
  read_design,
)
from texsys.pex import load_pex_artifacts
from texsys.project import ProjectError, inspect_project
from texsys.runner import RUNNER_SCHEMA_VERSION, discover_project_tasks, run_project_task

MCP_PROTOCOL_VERSION = "2024-11-05"
SERVER_NAME = "texsys-mcp"
SERVER_VERSION = "0.1.1"


def _tool_definitions() -> list[dict[str, Any]]:
  return [
    {
      "name": "texsys_project_info",
      "description": "Inspect texsys project metadata, layout directories, and manifest presence.",
      "inputSchema": {
        "type": "object",
        "properties": {
          "path": {"type": "string", "description": "Optional project path (defaults to server root)."},
        },
        "additionalProperties": False,
      },
    },
    {
      "name": "texsys_project_init",
      "description": "Initialize a new TexSys project directory (texsys.toml, src/, assets/, build/) inside the MCP server root.",
      "inputSchema": {
        "type": "object",
        "properties": {
          "path": {"type": "string", "description": "Relative target project directory inside server root."},
        },
        "required": ["path"],
        "additionalProperties": False,
      },
    },
    {
      "name": "texsys_diagnostics",
      "description": "Collect unified dual-anchored Tier 1/2/3 engineering diagnostics as JSON or SARIF 2.1.0.",
      "inputSchema": {
        "type": "object",
        "properties": {
          "path": {"type": "string", "description": "Optional project path."},
          "tiers": {
            "type": "array",
            "items": {"type": "string", "enum": ["tier1", "tier2", "tier3"]},
            "description": "Diagnostic tiers to collect (default: tier1, tier2, tier3).",
          },
          "format": {
            "type": "string",
            "enum": ["json", "sarif", "agent"],
            "description": "Output schema format (default: json; use 'agent' for actionable fix targets & freedoms).",
          },
        },
        "additionalProperties": False,
      },
    },
    {
      "name": "texsys_list_tasks",
      "description": "List canonical project verification, build, PEX, SysDA, and workspace tasks (tasks.json / launch.json / auto).",
      "inputSchema": {
        "type": "object",
        "properties": {
          "path": {"type": "string", "description": "Optional project path."},
        },
        "additionalProperties": False,
      },
    },
    {
      "name": "texsys_run_task",
      "description": "Execute a discovered texsys task deterministically and return its exit code, status, and output.",
      "inputSchema": {
        "type": "object",
        "properties": {
          "task_id": {"type": "string", "description": "Task id or unique name from texsys_list_tasks."},
          "path": {"type": "string", "description": "Optional project path."},
          "timeout_seconds": {"type": "number", "description": "Optional execution timeout in seconds (default: 120)."},
        },
        "required": ["task_id"],
        "additionalProperties": False,
      },
    },
    {
      "name": "texsys_design_inspect",
      "description": "Read an SDL or layout design source document along with its current input revision digest.",
      "inputSchema": {
        "type": "object",
        "properties": {
          "source": {"type": "string", "description": "Source path relative to src/ (default: system.sdl.json)."},
          "path": {"type": "string", "description": "Optional project path."},
        },
        "additionalProperties": False,
      },
    },
    {
      "name": "texsys_design_plan",
      "description": "Validate and preview a structured SDL/layout design edit without writing files.",
      "inputSchema": {
        "type": "object",
        "properties": {
          "request": {"type": "object", "description": "Structured design edit request payload."},
          "path": {"type": "string", "description": "Optional project path."},
        },
        "required": ["request"],
        "additionalProperties": False,
      },
    },
    {
      "name": "texsys_design_apply",
      "description": "Apply a previously previewed design edit using its exact plan digest.",
      "inputSchema": {
        "type": "object",
        "properties": {
          "request": {"type": "object", "description": "Original structured design edit request payload."},
          "plan": {"type": "string", "description": "Exact plan digest returned by texsys_design_plan."},
          "path": {"type": "string", "description": "Optional project path."},
        },
        "required": ["request", "plan"],
        "additionalProperties": False,
      },
    },
    {
      "name": "texsys_pex_status",
      "description": "Inspect current PEX parasitic extraction artifacts, LVS match summary, and budget checks.",
      "inputSchema": {
        "type": "object",
        "properties": {
          "path": {"type": "string", "description": "Optional project path."},
        },
        "additionalProperties": False,
      },
    },
    {
      "name": "texsys_scene_inspect",
      "description": "Inspect a 3D OpenUSD (.usda) scene headlessly, returning object summary, prim paths, and CAE overlay metadata.",
      "inputSchema": {
        "type": "object",
        "properties": {
          "scene_file": {"type": "string", "description": "Workspace-relative path to the .usda scene file."},
          "path": {"type": "string", "description": "Optional project path."},
        },
        "required": ["scene_file"],
        "additionalProperties": False,
      },
    },
    {
      "name": "texsys_design_index",
      "description": "Inspect project template library definitions, module manifests, instance tree, and layout sources.",
      "inputSchema": {
        "type": "object",
        "properties": {
          "path": {"type": "string", "description": "Optional project path."},
        },
        "additionalProperties": False,
      },
    },
    {
      "name": "texsys_semantic_diff",
      "description": "Compute engineering semantic diff (SDL, IR, layouts, dependencies, diagnostics) against a Git base ref or snapshot directory.",
      "inputSchema": {
        "type": "object",
        "properties": {
          "base": {"type": "string", "description": "Git base ref (default: HEAD)."},
          "base_dir": {"type": "string", "description": "Optional snapshot directory relative to workspace root."},
          "format": {"type": "string", "enum": ["json", "markdown"], "description": "Output format (default: json)."},
          "path": {"type": "string", "description": "Optional project path."},
        },
        "additionalProperties": False,
      },
    },
    {
      "name": "texsys_design_capabilities",
      "description": "List editable SDL/layout sources (with current revision) and the exact semantic edit operation schemas.",
      "inputSchema": {
        "type": "object",
        "properties": {
          "path": {"type": "string", "description": "Optional project path."},
        },
        "additionalProperties": False,
      },
    },
    {
      "name": "texsys_design_apply_and_check",
      "description": "Closed-loop semantic edit: validate operations against SDL/layout rules, optionally apply atomically, and return diagnostic deltas with actionable agent feedback.",
      "inputSchema": {
        "type": "object",
        "properties": {
          "source": {"type": "string", "description": "Source path relative to src/ (e.g. system.sdl.json or layout.placement.json)."},
          "operations": {
            "type": "array",
            "items": {"type": "object"},
            "description": "Ordered list of semantic edit operations (see texsys_design_capabilities).",
          },
          "revision": {"type": "string", "description": "Optional expected input revision digest for optimistic concurrency."},
          "dry_run": {"type": "boolean", "description": "If true, validate and preview diff without writing files (default: false)."},
          "tiers": {
            "type": "array",
            "items": {"type": "string", "enum": ["tier1", "tier2", "tier3"]},
            "description": "Diagnostic tiers to evaluate after edit (default: tier1, tier2, tier3).",
          },
          "path": {"type": "string", "description": "Optional project path."},
        },
        "required": ["source", "operations"],
        "additionalProperties": False,
      },
    },
    {
      "name": "texsys_requirements_verify",
      "description": "Trace or verify declarative requirements and performance budgets across fast/pr/nightly profiles.",
      "inputSchema": {
        "type": "object",
        "properties": {
          "path": {"type": "string", "description": "Optional project path."},
          "profile": {"type": "string", "description": "Requirements profile (fast, pr, nightly, all, or custom)."},
          "tier": {"type": "string", "enum": ["fast", "pr", "nightly"], "description": "Optional single-tier filter."},
          "execute": {"type": "boolean", "description": "Run missing/stale verifiers before tracing (default: false)."},
          "format": {"type": "string", "enum": ["json", "markdown"], "description": "Output format (default: json)."},
        },
        "additionalProperties": False,
      },
    },
    {
      "name": "texsys_signoff_pack",
      "description": "Execute or verify declarative Sign-Off Deck gates and seal an immutable .txdeck attestation bundle.",
      "inputSchema": {
        "type": "object",
        "properties": {
          "path": {"type": "string", "description": "Optional project path."},
          "deck_id": {"type": "string", "description": "Optional Sign-Off Deck ID when multiple .deck.json specs exist."},
          "mode": {"type": "string", "enum": ["full", "manifest-only"], "description": "Packaging mode (default: full)."},
          "archive": {"type": "boolean", "description": "Also emit deterministic .txdeck.tar.gz archive (default: false)."},
          "execute": {"type": "boolean", "description": "Run missing/stale verifiers before sealing (default: true)."},
          "allow_draft": {"type": "boolean", "description": "Allow diagnostic-draft bundle when gate fails (default: false)."},
        },
        "additionalProperties": False,
      },
    },
    {
      "name": "texsys_signoff_verify",
      "description": "Offline verification of a sealed .txdeck directory or .txdeck.tar.gz archive (digests, files, cryptographic signatures, and deliverable provenance).",
      "inputSchema": {
        "type": "object",
        "properties": {
          "deck_path": {"type": "string", "description": "Workspace-relative or absolute path to .txdeck or .txdeck.tar.gz."},
          "require_attestations": {"type": "boolean", "description": "Require valid approvals for all required principal roles."},
          "require_crypto": {"type": "boolean", "description": "Require asymmetric cryptographic signatures on required roles."},
          "artifact": {"type": "string", "description": "Optional external deliverable path to verify against sealed digests."},
        },
        "required": ["deck_path"],
        "additionalProperties": False,
      },
    },
    {
      "name": "texsys_judge",
      "description": "Run incremental constraint-grounded verification, anti-self-report audit, 5D valuation, and diagnostic gradient reporting.",
      "inputSchema": {
        "type": "object",
        "properties": {
          "path": {"type": "string", "description": "Optional project path."},
          "mode": {"type": "string", "enum": ["fast", "full", "strict-derived"], "description": "Verification mode (default: strict-derived)."},
          "pdk_overlay": {"type": "string", "description": "Optional private PDK overlay directory path."},
          "rule_profile": {"type": "string", "description": "Optional enterprise monotonic rule profile JSON path."},
          "cost_quota": {"type": "string", "description": "Optional private cost quota JSON path."},
          "weights": {"type": "string", "description": "Optional preset weight profile name or JSON path."},
          "weather_epw": {"type": "string", "description": "Optional EnergyPlus .epw weather file path."},
          "climate_profile": {"type": "string", "description": "Synthetic TMY climate profile (cold-dry|temperate|hot-humid|high-altitude)."},
        },
        "additionalProperties": False,
      },
    },
    {
      "name": "texsys_pdk_catalog",
      "description": "Discover and search standard Registry, locked dependency, and project-overlay multi-view PDK equipment families.",
      "inputSchema": {
        "type": "object",
        "properties": {
          "path": {"type": "string", "description": "Optional project path."},
          "query": {"type": "string", "description": "Optional keyword filter matching slug, name, vendor, or package."},
          "include_builtin_registry": {"type": "boolean", "description": "Include built-in TexSys registry packages (default: true)."},
        },
        "additionalProperties": False,
      },
    },
    {
      "name": "texsys_pdk_scaffold",
      "description": "Create and validate a complete multi-view Novel PDK equipment module (module.toml, SDL, specification, Liberty .lib, behavior, geometry, symbol).",
      "inputSchema": {
        "type": "object",
        "properties": {
          "path": {"type": "string", "description": "Optional project path."},
          "spec": {
            "type": "object",
            "description": "Structured PDK specification (slug, name, category, vendor, dimensions_mm, mass_kg, rated_capacity_kw, properties, optional liberty).",
          },
          "target_parent": {"type": "string", "description": "Relative parent directory inside project (default: pdk-overlays)."},
          "overwrite": {"type": "boolean", "description": "Overwrite existing module directory (default: false)."},
        },
        "required": ["spec"],
        "additionalProperties": False,
      },
    },
    {
      "name": "texsys_pdk_inspect",
      "description": "Inspect a multi-view PDK module by path or @package/slug ref, optionally evaluating a Liberty (.lib) operating point.",
      "inputSchema": {
        "type": "object",
        "properties": {
          "path": {"type": "string", "description": "Optional project path."},
          "module_ref": {"type": "string", "description": "Relative/absolute module path or portable @package/slug ref."},
          "evaluate_inputs": {
            "type": "object",
            "description": "Optional axis values for Liberty table interpolation (e.g. {load_fraction: 0.8, fws_supply_c: 26.0}).",
          },
        },
        "required": ["module_ref"],
        "additionalProperties": False,
      },
    },
    {
      "name": "texsys_package_add",
      "description": "Add a capability/PDK package dependency to texsys.toml and deterministically update texsys.lock.",
      "inputSchema": {
        "type": "object",
        "properties": {
          "path": {"type": "string", "description": "Optional project path."},
          "package_path": {"type": "string", "description": "Filesystem path to a local capability/PDK package directory."},
          "name": {"type": "string", "description": "Optional package name (for registry packages)."},
          "version": {"type": "string", "description": "Optional package version (for registry packages)."},
          "registry": {"type": "string", "description": "Optional registry directory or HTTP origin."},
        },
        "additionalProperties": False,
      },
    },
    {
      "name": "texsys_spec_read",
      "description": "Read a project JSON specification file (derived-design, cost-quota, rule-profile, requirements, signoff-deck) with its sha256 digest.",
      "inputSchema": {
        "type": "object",
        "properties": {
          "path": {"type": "string", "description": "Optional project path."},
          "file": {"type": "string", "description": "Project-relative JSON file path (e.g. src/derived-design.json)."},
        },
        "required": ["file"],
        "additionalProperties": False,
      },
    },
    {
      "name": "texsys_spec_write",
      "description": "Schema-validated, digest-guarded atomic write for project JSON specs (derived-design, cost-quota, rule-profile, requirements, signoff-deck).",
      "inputSchema": {
        "type": "object",
        "properties": {
          "path": {"type": "string", "description": "Optional project path."},
          "file": {"type": "string", "description": "Project-relative JSON file path."},
          "kind": {
            "type": "string",
            "enum": ["derived-design", "cost-quota", "rule-profile", "requirements", "signoff-deck"],
            "description": "Canonical specification schema kind to validate against before writing.",
          },
          "content": {"type": "object", "description": "JSON object payload to validate and write."},
          "expected_digest": {"type": "string", "description": "Optional expected sha256 file digest for optimistic concurrency."},
          "dry_run": {"type": "boolean", "description": "Validate and preview digest without writing to disk (default: false)."},
        },
        "required": ["file", "kind", "content"],
        "additionalProperties": False,
      },
    },
    {
      "name": "texsys_render_diagnostic_view",
      "description": "Render a headless 3D diagnostic scene with translucent architectural shell, discipline color-coding, clash/violation highlights, and engineering audit HUD to PNG or SVG; returns diagnostic JSON plus inline image attachment for multimodal inspection.",
      "inputSchema": {
        "type": "object",
        "properties": {
          "path": {"type": "string", "description": "Optional project path."},
          "view": {
            "type": "string",
            "enum": ["iso", "top", "front", "closeup", "composite"],
            "description": "Camera/viewport layout (default: composite).",
          },
          "theme": {
            "type": "string",
            "enum": ["light", "dark"],
            "description": "Visual theme (default: light).",
          },
          "format": {
            "type": "string",
            "enum": ["png", "svg"],
            "description": "Output format (default: png).",
          },
          "include_image": {
            "type": "boolean",
            "description": "Attach base64 PNG image content block in MCP response when format=png (default: true).",
          },
          "scene_file": {
            "type": "string",
            "description": "Optional relative .usda/.usd scene path inside workspace.",
          },
          "output_path": {
            "type": "string",
            "description": "Optional project-relative output path inside the authorized workspace.",
          },
        },
        "additionalProperties": False,
      },
    },
    {
      "name": "texsys_sysda_evaluate_candidate",
      "description": "Evaluate a single open-topology AIDC candidate (fast-loop DRC/PEX/PPA + optional slow-loop dynamic co-simulation) and return strict 4-state status, top bottlenecks, UNSAT core, and sensitivity gradients.",
      "inputSchema": {
        "type": "object",
        "properties": {
          "path": {"type": "string", "description": "Optional project path."},
          "topology_spec": {
            "type": "object",
            "description": "Candidate topology specification (7-knob parameters and/or open-topology rack_groups, cdu_redundancy, power_topology, liquid_cooling_fraction).",
          },
          "intent": {
            "type": "object",
            "description": "Optional inline aidc.intent.json document (defaults to reading intent_file or project src/aidc.intent.json).",
          },
          "intent_file": {
            "type": "string",
            "description": "Optional project-relative path to aidc.intent.json (default: src/aidc.intent.json).",
          },
          "run_slow_loop": {
            "type": "boolean",
            "description": "Execute coupled slow-loop dynamic co-simulation sign-off matrix (default: true).",
          },
          "pdk_root": {
            "type": "string",
            "description": "Optional PDK root directory inside workspace containing packages/hvac-equipment and packages/electrical.",
          },
        },
        "required": ["topology_spec"],
        "additionalProperties": False,
      },
    },
    {
      "name": "texsys_shell_evaluate",
      "description": "Evaluate or build a data center Shell project (10 structural/envelope/ancillary classes, tolerances, ISO 834 fire, 3D B-rep clearance, and IFC4/OCCT export).",
      "inputSchema": {
        "type": "object",
        "properties": {
          "path": {"type": "string", "description": "Optional project path inside workspace."},
          "study_file": {"type": "string", "description": "Project-relative shell study path (default: src/shell.study.json)."},
          "write_artifacts": {"type": "boolean", "description": "When true, also write report, BOM, IFC4, USDs, and FEM handoff (default: false)."},
          "output_dir": {"type": "string", "description": "Project-relative output directory when write_artifacts=true (default: build/shell)."},
        },
        "additionalProperties": False,
      },
    },
    {
      "name": "texsys_power_evaluate",
      "description": "Evaluate or build an AIDC Power Domain & electrical ancillary study (pandapower load flow/short-circuit, TCC, arc flash, GPU pulse, oil/pebble containment, OCCT IFC4X3, SimReady export).",
      "inputSchema": {
        "type": "object",
        "properties": {
          "path": {"type": "string", "description": "Optional project path inside workspace."},
          "study_file": {"type": "string", "description": "Project-relative power study path (default: src/power.study.json)."},
          "write_artifacts": {"type": "boolean", "description": "When true, also write report, BOM, IFC4X3, SimReady USD, and L3 EM-FEM artifacts (default: false)."},
          "output_dir": {"type": "string", "description": "Project-relative output directory when write_artifacts=true (default: build/power)."},
          "run_l3_fem": {"type": "boolean", "description": "When true, execute native NGSolve L3 coupled EM-thermal FEM (default: true)."},
        },
        "additionalProperties": False,
      },
    },
    {
      "name": "texsys_thermal_evaluate",
      "description": "Evaluate or build an AIDC Thermal (Air & Liquid Cooling) study across CoolProp, pandapipes, MOC water-hammer, OCCT IFC4X3, NGSolve coldplate FEM, and OpenFOAM 3D CFD.",
      "inputSchema": {
        "type": "object",
        "properties": {
          "path": {"type": "string", "description": "Optional project path inside workspace."},
          "study_file": {"type": "string", "description": "Project-relative thermal study path (default: src/thermal.study.json)."},
          "write_artifacts": {"type": "boolean", "description": "When true, also write report, BOM, IFC4X3, SimReady USD, VTU, and CFD artifacts (default: false)."},
          "output_dir": {"type": "string", "description": "Project-relative output directory when write_artifacts=true (default: build/thermal)."},
          "run_l3_fem": {"type": "boolean", "description": "Run NGSolve L3 coldplate CHT/thermal-stress FEM (default: true)."},
          "run_l3_cfd": {"type": "boolean", "description": "Run OpenFOAM L3 3D data-hall airflow CFD via Podman (default: false on check, true on build)."},
        },
        "additionalProperties": False,
      },
    },
    {
      "name": "texsys_container_evaluate",
      "description": "Evaluate or build a modular ISO 40ft or wide-body prefab container Shell + pluggable fit-out profile (liquid_cooling_it, air_cooling_it, power_distribution, panama_power, bess_battery, empty_shell) with Pynite 3D, ISO 834 fire, OCCT B-rep STEP/IFC4X3, and multi-layer SimReady OpenUSD.",
      "inputSchema": {
        "type": "object",
        "properties": {
          "path": {"type": "string", "description": "Optional project path inside workspace."},
          "spec_file": {"type": "string", "description": "Project-relative container spec path (default: src/container.spec.json)."},
          "write_artifacts": {"type": "boolean", "description": "When true, emit STEP B-rep, SimReady OpenUSD (external/internal payloads), IFC4X3, BOM, and report (default: false)."},
          "output_dir": {"type": "string", "description": "Project-relative output directory when write_artifacts=true (default: build/container-simready)."},
        },
        "additionalProperties": False,
      },
    },
    {
      "name": "texsys_fire_lightning_evaluate",
      "description": "Evaluate AIDC gas fire suppression (HFC-227ea/FK-5-1-12 concentration, mass, relief vent), SPD Type 1/2/3 surge coordination, and IEEE 80 / GB/T 50065 grounding grid touch/step voltage.",
      "inputSchema": {
        "type": "object",
        "properties": {
          "path": {"type": "string", "description": "Optional project path inside workspace (e.g. examples/aidc-fire-lightning)."},
          "study_file": {"type": "string", "description": "Optional project-relative JSON study path (default: src/fire_lightning.json)."},
        },
        "additionalProperties": False,
      },
    },
    {
      "name": "texsys_seismic_nvh_evaluate",
      "description": "Evaluate 3g road/sea transport shock, GB 50011/ASCE 7 seismic response spectrum, vibration isolation/resonance & site-boundary acoustic NVH, and optional NGSolve 3D solid ISO 1161 corner-casting L3 FEM (.vtu).",
      "inputSchema": {
        "type": "object",
        "properties": {
          "study": {"type": "object", "description": "Inline seismic/NVH/L3-FEM study payload dict."},
          "vtu_output_dir": {"type": "string", "description": "Optional workspace-relative directory for NGSolve corner-casting .vtu export."},
        },
        "required": ["study"],
        "additionalProperties": False,
      },
    },
    {
      "name": "texsys_simready_inspect",
      "description": "Inspect a SimReady / AIF OpenUSD asset (.usd/.usda/.usdc) for aif:core/aif:spec metadata, payloads, and guide ConnectionPoints.",
      "inputSchema": {
        "type": "object",
        "properties": {
          "usd_path": {"type": "string", "description": "Workspace-relative or absolute path inside workspace to the OpenUSD file."},
        },
        "required": ["usd_path"],
        "additionalProperties": False,
      },
    },
    {
      "name": "texsys_simready_project_pdk",
      "description": "Unidirectionally project (or check for drift) a PDK module's SSOT into SimReady OpenUSD files (Properties, ConnectionPoints, external payload, visual.usda).",
      "inputSchema": {
        "type": "object",
        "properties": {
          "module_dir": {"type": "string", "description": "Workspace-relative or absolute path to the PDK module directory."},
          "check_only": {"type": "boolean", "description": "Check for drift without modifying files (default: false)."},
          "include_visual": {"type": "boolean", "description": "Include assets/visual.usda in projection/check (default: true)."},
          "update_manifest": {"type": "boolean", "description": "Register missing derived SimReady asset blocks in module.toml (default: false)."},
        },
        "required": ["module_dir"],
        "additionalProperties": False,
      },
    },
    {
      "name": "texsys_simready_import",
      "description": "Import an external SimReady OpenUSD asset as an uncalibrated PDK scaffold (external shell locked promo_mesh; blocked from strict-derived until calibrated).",
      "inputSchema": {
        "type": "object",
        "properties": {
          "usd_path": {"type": "string", "description": "Workspace-relative or absolute path to source SimReady USD."},
          "path": {"type": "string", "description": "Optional target project root inside workspace."},
          "slug": {"type": "string", "description": "Optional lowercase kebab-case PDK module slug."},
          "target_parent": {"type": "string", "description": "Project-relative PDK overlay parent directory (default: pdk-overlays)."},
          "category": {"type": "string", "description": "Optional equipment category."},
          "overwrite": {"type": "boolean", "description": "Overwrite existing scaffold if present (default: false)."},
        },
        "required": ["usd_path"],
        "additionalProperties": False,
      },
    },
    {
      "name": "texsys_simready_export",
      "description": "Export a compiled SysDA routing output, Shell study, or datacenter-reference build into a SimReady-compliant OpenUSD scene package.",
      "inputSchema": {
        "type": "object",
        "properties": {
          "source_path": {"type": "string", "description": "Workspace-relative or absolute path to compiled SysDA dir/json, Shell project, or build root."},
          "output_dir": {"type": "string", "description": "Workspace-relative or absolute directory for exported USD bundle."},
          "shell_project": {"type": "string", "description": "Optional companion Shell project root inside workspace."},
          "scene_name": {"type": "string", "description": "Root USD file stem (default: station)."},
        },
        "required": ["source_path", "output_dir"],
        "additionalProperties": False,
      },
    },
    {
      "name": "texsys_trace_resolve_identity",
      "description": "Resolve any L1-L5 handle (USD prim path, IFC GUID, SVG element ID, VTU region ID, diagnostic ID, or SDL identity) back to its canonical 5-layer SSOT identity record.",
      "inputSchema": {
        "type": "object",
        "properties": {
          "query": {"type": "string", "description": "Any L1-L5 handle to resolve (e.g. /World/..., svg-..., IFC GUID, VTU region ID, or SDL identity)."},
          "path": {"type": "string", "description": "Optional project root inside workspace."},
        },
        "required": ["query"],
        "additionalProperties": False,
      },
    },
  ]


class TexsysMcpServer:
  """Minimal, deterministic JSON-RPC 2.0 MCP server bound to a texsys workspace."""

  def __init__(self, root: Path) -> None:
    self.root = root.expanduser().resolve()

  def _resolve_root(self, arguments: dict[str, Any]) -> Path:
    raw = arguments.get("path")
    if not raw:
      return self.root
    candidate = Path(str(raw)).expanduser()
    if not candidate.is_absolute():
      candidate = self.root / candidate
    resolved = candidate.resolve()
    if not resolved.is_relative_to(self.root):
      raise ProjectError("Requested path must stay inside the MCP server workspace root.")
    return resolved

  def _call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    target_root = self._resolve_root(arguments)

    if name == "texsys_project_init":
      from texsys.project import initialize_project

      target_root.mkdir(parents=True, exist_ok=True)
      result = initialize_project(target_root)
      return {
        "status": "initialized",
        "name": result.project.name,
        "root": str(result.project.root),
        "created": list(result.created),
      }

    if name == "texsys_project_info":
      project = inspect_project(target_root)
      if project is None:
        return {"initialized": False, "root": str(target_root)}
      return {
        "initialized": True,
        "name": project.name,
        "root": str(project.root),
        "source": project.source,
        "assets": project.assets,
        "build": project.build,
        "has_lock": (project.root / "texsys.lock").is_file(),
      }

    if name == "texsys_diagnostics":
      raw_tiers = arguments.get("tiers") or ["tier1", "tier2", "tier3"]
      tiers = tuple(str(t) for t in raw_tiers if str(t) in {"tier1", "tier2", "tier3"}) or ("tier1", "tier2", "tier3")
      fmt = str(arguments.get("format") or "json")
      diags = collect_project_diagnostics(target_root, tiers=tiers)
      if fmt == "sarif":
        return diagnostics_to_sarif(diags)
      if fmt == "agent":
        return diagnostics_to_agent_feedback(target_root, diags)
      return {
        "schema_version": DIAGNOSTICS_SCHEMA_VERSION,
        "tiers": list(tiers),
        "count": len(diags),
        "diagnostics": [d.as_dict() for d in diags],
      }

    if name == "texsys_list_tasks":
      tasks = discover_project_tasks(target_root)
      return {
        "schema_version": RUNNER_SCHEMA_VERSION,
        "root": str(target_root),
        "count": len(tasks),
        "tasks": [t.as_dict() for t in tasks],
      }

    if name == "texsys_run_task":
      task_id = str(arguments.get("task_id") or "").strip()
      if not task_id:
        raise ProjectError("task_id is required.")
      timeout = arguments.get("timeout_seconds", 120)
      timeout_val = float(timeout) if timeout is not None else 120.0
      return run_project_task(target_root, task_id, capture_output=True, timeout=timeout_val)

    if name == "texsys_design_inspect":
      source = str(arguments.get("source") or "system.sdl.json")
      return read_design(target_root, source)

    if name == "texsys_design_plan":
      req = arguments.get("request")
      if not isinstance(req, dict):
        raise ProjectError("request must be a JSON object.")
      return plan_edit(target_root, req)

    if name == "texsys_design_apply":
      req = arguments.get("request")
      plan = arguments.get("plan")
      if not isinstance(req, dict) or not isinstance(plan, str) or not plan:
        raise ProjectError("request object and non-empty plan digest are required.")
      return apply_edit(target_root, req, plan)

    if name == "texsys_pex_status":
      artifacts = load_pex_artifacts(target_root)
      return {
        "count": len(artifacts),
        "artifacts": [
          {
            "path": p.relative_to(target_root).as_posix(),
            "discipline": d.get("discipline"),
            "status": d.get("status"),
            "lvs": d.get("lvs"),
            "nets": len(d.get("nets") or {}),
          }
          for p, d in artifacts
        ],
      }

    if name == "texsys_scene_inspect":
      from texsys.studio.scene import ScenePreview

      scene_file = str(arguments.get("scene_file") or "").strip()
      if not scene_file:
        raise ProjectError("scene_file is required.")
      project = inspect_project(target_root)
      build_dir = project.build if project is not None else "build"
      data = ScenePreview(target_root, build_dir).read_file(scene_file, geometry_only=False)
      objs = data.get("objects") or []
      return {
        "status": data.get("status"),
        "path": data.get("path"),
        "revision": data.get("revision"),
        "object_count": len(objs),
        "has_cae_overlay": bool(data.get("cae_overlay")),
        "objects": [
          {
            "id": o.get("id"),
            "name": o.get("name"),
            "prim_path": o.get("prim_path"),
            "semantic_ref": o.get("semantic_ref"),
            "type": o.get("type"),
            "facets": o.get("facets"),
          }
          for o in objs[:200]
        ],
      }

    if name == "texsys_design_index":
      from texsys.studio.library_sources import library_index

      project = inspect_project(target_root)
      if project is None:
        raise ProjectError(f"Project is not initialized: {target_root}")
      return library_index(target_root, project.source, [])

    if name == "texsys_semantic_diff":
      from texsys.semantic_diff import compute_semantic_diff, format_semantic_diff_markdown

      base_ref = str(arguments.get("base") or "HEAD")
      raw_base_dir = arguments.get("base_dir")
      resolved_base_dir = self._resolve_root({"path": raw_base_dir}) if raw_base_dir else None
      diff = compute_semantic_diff(target_root, base_ref=base_ref, base_dir=resolved_base_dir)
      if str(arguments.get("format") or "json") == "markdown":
        return {"markdown": format_semantic_diff_markdown(diff), "has_changes": diff["has_changes"]}
      return diff

    if name == "texsys_design_capabilities":
      return design_edit_capabilities(target_root)

    if name == "texsys_design_apply_and_check":
      source = str(arguments.get("source") or "").strip()
      operations = arguments.get("operations")
      if not source or not isinstance(operations, list) or not operations:
        raise ProjectError("source and non-empty operations array are required.")
      raw_tiers = arguments.get("tiers") or ["tier1", "tier2", "tier3"]
      tiers = tuple(str(t) for t in raw_tiers if str(t) in {"tier1", "tier2", "tier3"}) or ("tier1", "tier2", "tier3")
      rev = arguments.get("revision")
      return apply_edit_checked(
        target_root,
        source,
        operations,
        revision=str(rev) if isinstance(rev, str) and rev else None,
        dry_run=bool(arguments.get("dry_run", False)),
        tiers=tiers,
      )

    if name == "texsys_requirements_verify":
      from texsys.requirements import format_requirements_markdown, verify_requirements

      profile = arguments.get("profile")
      tier = arguments.get("tier")
      execute = bool(arguments.get("execute", False))
      report = verify_requirements(
        target_root,
        profile=str(profile) if isinstance(profile, str) and profile else None,
        tier=str(tier) if isinstance(tier, str) and tier else None,
        execute=execute,
      )
      if str(arguments.get("format") or "json").lower() == "markdown":
        return {"status": report["status"], "markdown": format_requirements_markdown(report), "summary": report["summary"]}
      return report

    if name == "texsys_signoff_pack":
      from texsys.signoff import pack_signoff_deck

      deck_id = arguments.get("deck_id")
      mode = str(arguments.get("mode") or "full").strip().lower()
      result = pack_signoff_deck(
        target_root,
        deck_id=str(deck_id) if isinstance(deck_id, str) and deck_id else None,
        archive=bool(arguments.get("archive", False)),
        mode=mode,
        execute=bool(arguments.get("execute", True)),
        allow_draft=bool(arguments.get("allow_draft", False)),
      )
      return {k: v for k, v in result.items() if k != "deck"}

    if name == "texsys_signoff_verify":
      from texsys.signoff import verify_signoff_deck

      raw_deck = str(arguments.get("deck_path") or "").strip()
      if not raw_deck:
        raise ProjectError("deck_path is required.")
      resolved_deck = self._resolve_root({"path": raw_deck})
      raw_art = arguments.get("artifact")
      resolved_art = self._resolve_root({"path": str(raw_art)}) if isinstance(raw_art, str) and raw_art.strip() else None
      return verify_signoff_deck(
        resolved_deck,
        require_attestations=bool(arguments.get("require_attestations", False)),
        require_crypto=bool(arguments.get("require_crypto", False)),
        artifact_path=resolved_art,
      )

    if name == "texsys_judge":
      from texsys.judge_engine import run_judge

      def _opt_path(key: str) -> Path | None:
        raw = arguments.get(key)
        if not isinstance(raw, str) or not raw.strip():
          return None
        cand = Path(raw).expanduser()
        return cand if cand.is_absolute() else (target_root / cand).resolve()

      return run_judge(
        target_root,
        mode=str(arguments.get("mode") or "strict-derived"),
        pdk_overlay=_opt_path("pdk_overlay"),
        rule_profile=_opt_path("rule_profile"),
        cost_quota=_opt_path("cost_quota"),
        weights=arguments.get("weights"),
        weather_epw=_opt_path("weather_epw"),
        climate_profile=str(arguments.get("climate_profile") or "temperate"),
        write_outputs=True,
      )

    if name == "texsys_pdk_catalog":
      from texsys.pdk_authoring import discover_pdk_catalog

      return discover_pdk_catalog(
        target_root,
        query=str(arguments["query"]) if arguments.get("query") else None,
        include_builtin_registry=bool(arguments.get("include_builtin_registry", True)),
      )

    if name == "texsys_pdk_scaffold":
      from texsys.pdk_authoring import scaffold_pdk_module

      spec = arguments.get("spec")
      if not isinstance(spec, dict):
        raise ProjectError("spec must be a JSON object.")
      return scaffold_pdk_module(
        target_root,
        spec,
        target_parent=str(arguments.get("target_parent") or "pdk-overlays"),
        overwrite=bool(arguments.get("overwrite", False)),
      )

    if name == "texsys_pdk_inspect":
      from texsys.pdk_authoring import inspect_pdk_module

      module_ref = str(arguments.get("module_ref") or "").strip()
      if not module_ref:
        raise ProjectError("module_ref is required.")
      eval_inputs = arguments.get("evaluate_inputs")
      if eval_inputs is not None and not isinstance(eval_inputs, dict):
        raise ProjectError("evaluate_inputs must be an object of axis values.")
      return inspect_pdk_module(target_root, module_ref, evaluate_inputs=eval_inputs)

    if name == "texsys_package_add":
      from texsys.dependencies import add_dependency, add_registry_dependency

      raw_pkg_path = arguments.get("package_path")
      if isinstance(raw_pkg_path, str) and raw_pkg_path.strip():
        result = add_dependency(target_root, Path(raw_pkg_path).expanduser().resolve())
      else:
        pkg_name = str(arguments.get("name") or "").strip()
        pkg_ver = str(arguments.get("version") or "").strip()
        reg = str(arguments.get("registry") or "").strip()
        if not pkg_name or not pkg_ver or not reg:
          raise ProjectError("Provide package_path or (name, version, registry).")
        result = add_registry_dependency(target_root, pkg_name, pkg_ver, reg)
      return {
        "status": "locked",
        "project": str(target_root),
        "locked_count": len(result.packages),
        "packages": [
          {"name": p.name, "version": p.version, "digest": p.digest}
          for p in result.packages
        ],
      }

    if name == "texsys_spec_read":
      from texsys.pdk_authoring import read_project_spec

      rel_file = str(arguments.get("file") or "").strip()
      if not rel_file:
        raise ProjectError("file is required.")
      return read_project_spec(target_root, rel_file)

    if name == "texsys_spec_write":
      from texsys.pdk_authoring import write_project_spec

      rel_file = str(arguments.get("file") or "").strip()
      kind = str(arguments.get("kind") or "").strip()
      content = arguments.get("content")
      if not rel_file or not kind or not isinstance(content, dict):
        raise ProjectError("file, kind, and content object are required.")
      exp_digest = arguments.get("expected_digest")
      return write_project_spec(
        target_root,
        rel_file,
        content,
        kind=kind,
        expected_digest=str(exp_digest) if isinstance(exp_digest, str) and exp_digest.strip() else None,
        dry_run=bool(arguments.get("dry_run", False)),
      )

    if name == "texsys_render_diagnostic_view":
      from texsys.visual_diagnostics import render_diagnostic_view

      view = str(arguments.get("view") or "composite").strip().lower()
      theme = str(arguments.get("theme") or "light").strip().lower()
      fmt = str(arguments.get("format") or "png").strip().lower()
      include_image = bool(arguments.get("include_image", True))
      scene_file = arguments.get("scene_file")
      raw_out = arguments.get("output_path")
      resolved_out: Path | None = None
      if isinstance(raw_out, str) and raw_out.strip():
        cand = Path(raw_out.strip())
        if cand.is_absolute():
          cand = cand.resolve()
        else:
          cand = (target_root / cand).resolve()
        if not cand.is_relative_to(target_root):
          raise ProjectError("output_path must reside inside the authorized project root.")
        resolved_out = cand

      summary = render_diagnostic_view(
        target_root,
        output_path=resolved_out,
        view=view,
        theme=theme,
        fmt=fmt,
        scene_file=str(scene_file) if isinstance(scene_file, str) and scene_file.strip() else None,
      )
      if include_image and fmt == "png":
        img_path = Path(summary["output_path"])
        if img_path.is_file():
          b64 = base64.b64encode(img_path.read_bytes()).decode("ascii")
          return {
            "_mcp_content": [
              {"type": "text", "text": json.dumps(summary, ensure_ascii=False, indent=2)},
              {"type": "image", "data": b64, "mimeType": "image/png"},
            ]
          }
      return summary

    if name == "texsys_sysda_evaluate_candidate":
      from texsys.providers import load_synthesis_provider

      synthesis_provider = load_synthesis_provider()

      topology_spec = arguments.get("topology_spec")
      if not isinstance(topology_spec, dict):
        raise ProjectError("topology_spec must be a JSON object.")

      raw_intent = arguments.get("intent")
      if raw_intent is not None:
        if not isinstance(raw_intent, dict):
          raise ProjectError("intent must be a JSON object.")
        intent_payload = raw_intent
      else:
        raw_intent_file = arguments.get("intent_file")
        if isinstance(raw_intent_file, str) and raw_intent_file.strip():
          cand_file = Path(raw_intent_file.strip())
          resolved_file = cand_file.resolve() if cand_file.is_absolute() else (target_root / cand_file).resolve()
          if not resolved_file.is_relative_to(target_root):
            raise ProjectError("intent_file must reside inside the authorized project root.")
          if not resolved_file.is_file():
            raise ProjectError(f"Intent file not found: {raw_intent_file}")
          intent_payload = json.loads(resolved_file.read_text(encoding="utf-8"))
        else:
          default_candidates = [target_root / "src" / "aidc.intent.json", target_root / "aidc.intent.json"]
          found_file = next((p for p in default_candidates if p.is_file()), None)
          if found_file is None:
            raise ProjectError("No inline intent provided and src/aidc.intent.json not found in project.")
          intent_payload = json.loads(found_file.read_text(encoding="utf-8"))

      raw_pdk_root = arguments.get("pdk_root")
      resolved_pdk_root: Path | None = None
      if isinstance(raw_pdk_root, str) and raw_pdk_root.strip():
        cand_pdk = Path(raw_pdk_root.strip())
        resolved_pdk_root = cand_pdk.resolve() if cand_pdk.is_absolute() else (target_root / cand_pdk).resolve()
        if not resolved_pdk_root.is_relative_to(self.root):
          raise ProjectError("pdk_root must reside inside the MCP server workspace root.")
      elif (target_root / "packages" / "hvac-equipment").is_dir():
        resolved_pdk_root = target_root
      else:
        builtin_repo = Path(__file__).resolve().parents[2]
        if (builtin_repo / "packages" / "hvac-equipment").is_dir():
          resolved_pdk_root = builtin_repo

      return synthesis_provider.evaluate_candidate(
        topology_spec,
        intent_payload,
        run_slow_loop=bool(arguments.get("run_slow_loop", True)),
        repo_root=resolved_pdk_root,
      )

    if name == "texsys_shell_evaluate":
      from texsys.providers import load_shell_provider

      shell_provider = load_shell_provider()
      study_file = str(arguments.get("study_file") or "src/shell.study.json")
      if bool(arguments.get("write_artifacts", False)):
        out_dir = str(arguments.get("output_dir") or "build/shell")
        return shell_provider.build_shell_project(target_root, study_file=study_file, output_dir=out_dir)
      return shell_provider.evaluate_shell_project(target_root, study_file=study_file)

    if name == "texsys_power_evaluate":
      from texsys.providers import load_power_provider

      power_provider = load_power_provider()
      study_file = str(arguments.get("study_file") or "src/power.study.json")
      run_l3 = bool(arguments.get("run_l3_fem", True))
      if bool(arguments.get("write_artifacts", False)):
        out_dir = str(arguments.get("output_dir") or "build/power")
        return power_provider.build_power_project(target_root, study_file=study_file, output_dir=out_dir, run_l3_em_fem=run_l3)
      return power_provider.evaluate_power_project(target_root, study_file=study_file, run_l3_em_fem=run_l3)

    if name == "texsys_thermal_evaluate":
      from texsys.providers import load_thermal_provider

      thermal_provider = load_thermal_provider()
      study_file = str(arguments.get("study_file") or "src/thermal.study.json")
      run_l3_fem = bool(arguments.get("run_l3_fem", True))
      if bool(arguments.get("write_artifacts", False)):
        out_dir = str(arguments.get("output_dir") or "build/thermal")
        run_l3_cfd = bool(arguments.get("run_l3_cfd", True))
        return thermal_provider.build_thermal_project(
          target_root, study_file=study_file, output_dir=out_dir, run_l3_fem=run_l3_fem, run_l3_cfd=run_l3_cfd
        )
      run_l3_cfd = bool(arguments.get("run_l3_cfd", False))
      return thermal_provider.evaluate_thermal_project(
        target_root, study_file=study_file, run_l3_fem=run_l3_fem, run_l3_cfd=run_l3_cfd
      )

    if name == "texsys_container_evaluate":
      from texsys.providers import load_shell_provider

      shell_provider = load_shell_provider()
      spec_file = str(arguments.get("spec_file") or "src/container.spec.json")
      if bool(arguments.get("write_artifacts", False)):
        out_dir = str(arguments.get("output_dir") or "build/container-simready")
        return shell_provider.build_container_shell_simready(target_root, spec_file=spec_file, output_dir=out_dir)
      return shell_provider.evaluate_container_shell(target_root, spec_file=spec_file)

    if name == "texsys_fire_lightning_evaluate":
      from texsys.providers import load_fire_lightning_provider

      fl_provider = load_fire_lightning_provider()
      study_file = arguments.get("study_file")
      if study_file:
        return fl_provider.evaluate_fire_lightning_project(target_root, study_file=str(study_file))
      return fl_provider.evaluate_fire_lightning_project(target_root)

    if name == "texsys_seismic_nvh_evaluate":
      from texsys.providers import load_seismic_nvh_provider

      study = arguments.get("study")
      if not isinstance(study, dict):
        raise ProjectError("study must be a JSON object.")
      vtu_dir_arg = arguments.get("vtu_output_dir")
      vtu_dir: Path | None = None
      if vtu_dir_arg:
        cand_dir = Path(str(vtu_dir_arg)).expanduser()
        resolved_dir = cand_dir.resolve() if cand_dir.is_absolute() else (target_root / cand_dir).resolve()
        if not resolved_dir.is_relative_to(self.root):
          raise ProjectError("vtu_output_dir must reside inside the MCP server workspace root.")
        vtu_dir = resolved_dir
      return load_seismic_nvh_provider().evaluate_seismic_nvh_suite(study, output_dir=vtu_dir)

    if name == "texsys_simready_inspect":
      from texsys.simready_adapter import inspect_simready_usd

      raw_usd = str(arguments.get("usd_path") or "").strip()
      if not raw_usd:
        raise ProjectError("usd_path is required.")
      cand_usd = Path(raw_usd).expanduser()
      resolved_usd = cand_usd.resolve() if cand_usd.is_absolute() else (target_root / cand_usd).resolve()
      if not resolved_usd.is_relative_to(self.root):
        raise ProjectError("usd_path must reside inside the MCP server workspace root.")
      return inspect_simready_usd(resolved_usd)

    if name == "texsys_simready_project_pdk":
      from texsys.simready_adapter import check_pdk_simready_projection, project_pdk_simready_surface

      raw_mod = str(arguments.get("module_dir") or "").strip()
      if not raw_mod:
        raise ProjectError("module_dir is required.")
      cand_mod = Path(raw_mod).expanduser()
      resolved_mod = cand_mod.resolve() if cand_mod.is_absolute() else (target_root / cand_mod).resolve()
      if not resolved_mod.is_relative_to(self.root):
        raise ProjectError("module_dir must reside inside the MCP server workspace root.")
      if bool(arguments.get("check_only", False)):
        return check_pdk_simready_projection(
          resolved_mod,
          check_visual=arguments.get("include_visual"),
        )
      return project_pdk_simready_surface(
        resolved_mod,
        write=True,
        include_visual=bool(arguments.get("include_visual", True)),
        update_manifest=bool(arguments.get("update_manifest", False)),
      )

    if name == "texsys_simready_import":
      from texsys.simready_adapter import import_simready_to_pdk_scaffold

      raw_usd = str(arguments.get("usd_path") or "").strip()
      if not raw_usd:
        raise ProjectError("usd_path is required.")
      cand_usd = Path(raw_usd).expanduser()
      resolved_usd = cand_usd.resolve() if cand_usd.is_absolute() else (target_root / cand_usd).resolve()
      if not resolved_usd.is_relative_to(self.root):
        raise ProjectError("usd_path must reside inside the MCP server workspace root.")
      try:
        return import_simready_to_pdk_scaffold(
          resolved_usd,
          target_root,
          slug=str(arguments["slug"]).strip() if arguments.get("slug") else None,
          target_parent=str(arguments.get("target_parent") or "pdk-overlays"),
          category=str(arguments["category"]).strip() if arguments.get("category") else None,
          overwrite=bool(arguments.get("overwrite", False)),
        )
      except ValueError as exc:
        raise ProjectError(str(exc)) from exc

    if name == "texsys_simready_export":
      from texsys.simready_adapter import export_project_to_simready

      raw_src = str(arguments.get("source_path") or "").strip()
      raw_out = str(arguments.get("output_dir") or "").strip()
      if not raw_src or not raw_out:
        raise ProjectError("source_path and output_dir are required.")
      cand_src = Path(raw_src).expanduser()
      cand_out = Path(raw_out).expanduser()
      resolved_src = cand_src.resolve() if cand_src.is_absolute() else (target_root / cand_src).resolve()
      resolved_out = cand_out.resolve() if cand_out.is_absolute() else (target_root / cand_out).resolve()
      if not resolved_src.is_relative_to(self.root) or not resolved_out.is_relative_to(self.root):
        raise ProjectError("source_path and output_dir must reside inside the MCP server workspace root.")
      resolved_shell: Path | None = None
      if arguments.get("shell_project"):
        cand_shell = Path(str(arguments["shell_project"])).expanduser()
        resolved_shell = cand_shell.resolve() if cand_shell.is_absolute() else (target_root / cand_shell).resolve()
        if not resolved_shell.is_relative_to(self.root):
          raise ProjectError("shell_project must reside inside the MCP server workspace root.")
      return export_project_to_simready(
        resolved_src,
        resolved_out,
        shell_project=resolved_shell,
        scene_name=str(arguments.get("scene_name") or "station"),
      )

    if name == "texsys_trace_resolve_identity":
      from texsys.cross_layer_identity import IdentityDriftError, resolve_project_identity

      query = str(arguments.get("query") or "").strip()
      if not query:
        raise ProjectError("query is required.")
      try:
        return resolve_project_identity(target_root, query)
      except (KeyError, IdentityDriftError, FileNotFoundError) as exc:
        raise ProjectError(str(exc)) from exc

    raise KeyError(f"Unknown MCP tool: {name}")

  def _list_resources(self) -> list[dict[str, Any]]:
    resources: list[dict[str, Any]] = [
      {
        "uri": "texsys://project/diagnostics",
        "name": "Dual-Anchored Diagnostics",
        "description": "Current Tier 1/2/3 dual-anchored engineering diagnostics (JSON).",
        "mimeType": "application/json",
      },
      {
        "uri": "texsys://project/tasks",
        "name": "Project Task Catalog",
        "description": "Canonical list of discovered verification, build, PEX, and SysDA tasks.",
        "mimeType": "application/json",
      },
      {
        "uri": "texsys://project/design-index",
        "name": "Template Library & Instance Tree",
        "description": "Indexed SDL component definitions, library modules, instances, and layouts.",
        "mimeType": "application/json",
      },
      {
        "uri": "texsys://project/edit-capabilities",
        "name": "Semantic Edit Capabilities",
        "description": "Editable SDL/layout sources (with revision) and exact semantic edit operation schemas.",
        "mimeType": "application/json",
      },
      {
        "uri": "texsys://project/requirements",
        "name": "Requirements & Budget Traceability",
        "description": "Current requirements traceability matrix and performance budget margins (JSON).",
        "mimeType": "application/json",
      },
    ]
    if (self.root / "texsys.toml").is_file():
      resources.insert(
        0,
        {
          "uri": "texsys://project/manifest",
          "name": "Project Manifest (texsys.toml)",
          "description": "Authoritative project configuration and dependency manifest.",
          "mimeType": "application/toml",
        },
      )
    return resources

  def _read_resource(self, uri: str) -> dict[str, Any]:
    if uri == "texsys://project/manifest":
      manifest = self.root / "texsys.toml"
      if not manifest.is_file():
        raise ProjectError("texsys.toml not found in workspace.")
      return {
        "contents": [
          {
            "uri": uri,
            "mimeType": "application/toml",
            "text": manifest.read_text(encoding="utf-8"),
          }
        ]
      }
    if uri == "texsys://project/diagnostics":
      diags = collect_project_diagnostics(self.root)
      payload = {
        "schema_version": DIAGNOSTICS_SCHEMA_VERSION,
        "count": len(diags),
        "diagnostics": [d.as_dict() for d in diags],
      }
      return {
        "contents": [
          {
            "uri": uri,
            "mimeType": "application/json",
            "text": json.dumps(payload, ensure_ascii=False, indent=2),
          }
        ]
      }
    if uri == "texsys://project/tasks":
      tasks = discover_project_tasks(self.root)
      payload = {
        "schema_version": RUNNER_SCHEMA_VERSION,
        "count": len(tasks),
        "tasks": [t.as_dict() for t in tasks],
      }
      return {
        "contents": [
          {
            "uri": uri,
            "mimeType": "application/json",
            "text": json.dumps(payload, ensure_ascii=False, indent=2),
          }
        ]
      }
    if uri == "texsys://project/design-index":
      from texsys.studio.library_sources import library_index

      project = inspect_project(self.root)
      if project is None:
        raise ProjectError("Project is not initialized.")
      payload = library_index(self.root, project.source, [])
      return {
        "contents": [
          {
            "uri": uri,
            "mimeType": "application/json",
            "text": json.dumps(payload, ensure_ascii=False, indent=2),
          }
        ]
      }
    if uri == "texsys://project/edit-capabilities":
      payload = design_edit_capabilities(self.root)
      return {
        "contents": [
          {
            "uri": uri,
            "mimeType": "application/json",
            "text": json.dumps(payload, ensure_ascii=False, indent=2),
          }
        ]
      }
    if uri == "texsys://project/requirements":
      from texsys.requirements import discover_requirements_files, trace_requirements

      project = inspect_project(self.root)
      if project is None:
        raise ProjectError("Project is not initialized.")
      trace_path = self.root / project.build / "reports" / "requirements-trace.json"
      if discover_requirements_files(self.root, project.source):
        payload = trace_requirements(self.root, write_reports=False)
      elif trace_path.is_file():
        payload = json.loads(trace_path.read_text(encoding="utf-8"))
      else:
        raise ProjectError("No requirements files or requirements-trace.json found in workspace.")
      return {
        "contents": [
          {
            "uri": uri,
            "mimeType": "application/json",
            "text": json.dumps(payload, ensure_ascii=False, indent=2),
          }
        ]
      }
    raise ProjectError(f"Unknown MCP resource URI: {uri}")

  def handle_message(self, message: dict[str, Any]) -> dict[str, Any] | None:
    """Process one JSON-RPC 2.0 MCP message and return a response dict or None for notifications."""
    method = str(message.get("method") or "")
    request_id = message.get("id")
    params = message.get("params") if isinstance(message.get("params"), dict) else {}

    # Notifications have no id and expect no response
    if request_id is None:
      return None

    try:
      if method == "initialize":
        requested_version = params.get("protocolVersion")
        negotiated = str(requested_version) if isinstance(requested_version, str) and requested_version else MCP_PROTOCOL_VERSION
        result: Any = {
          "protocolVersion": negotiated,
          "capabilities": {"tools": {}, "resources": {}},
          "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
        }
      elif method == "ping":
        result = {}
      elif method == "tools/list":
        result = {"tools": _tool_definitions()}
      elif method == "tools/call":
        tool_name = str(params.get("name") or "")
        arguments = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        try:
          payload = self._call_tool(tool_name, arguments)
          if isinstance(payload, dict) and isinstance(payload.get("_mcp_content"), list):
            content_blocks = payload["_mcp_content"]
          else:
            content_blocks = [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=2)}]
          result = {
            "content": content_blocks,
            "isError": False,
          }
        except (ProjectError, ValueError, OSError) as tool_error:
          result = {
            "content": [{"type": "text", "text": json.dumps({"error": str(tool_error)}, ensure_ascii=False)}],
            "isError": True,
          }
      elif method == "resources/list":
        result = {"resources": self._list_resources()}
      elif method == "resources/read":
        uri = str(params.get("uri") or "")
        result = self._read_resource(uri)
      elif method == "shutdown":
        result = {}
      else:
        return {
          "jsonrpc": "2.0",
          "id": request_id,
          "error": {"code": -32601, "message": f"Method not found: {method}"},
        }
      return {"jsonrpc": "2.0", "id": request_id, "result": result}
    except KeyError as error:
      return {
        "jsonrpc": "2.0",
        "id": request_id,
        "error": {"code": -32602, "message": str(error)},
      }
    except Exception as error:
      return {
        "jsonrpc": "2.0",
        "id": request_id,
        "error": {"code": -32603, "message": str(error)},
      }


def serve_stdio(root: Path, source: BinaryIO, pipe: BinaryIO) -> int:
  server = TexsysMcpServer(root)
  for raw_line in source:
    line = raw_line.strip()
    if not line:
      continue
    try:
      message = json.loads(line.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
      err = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
      pipe.write((json.dumps(err, ensure_ascii=False) + "\n").encode("utf-8"))
      pipe.flush()
      continue
    if not isinstance(message, dict):
      continue
    response = server.handle_message(message)
    if response is not None:
      pipe.write((json.dumps(response, ensure_ascii=False) + "\n").encode("utf-8"))
      pipe.flush()
    if message.get("method") == "shutdown":
      break
  return 0


def run_stdio_mcp_server(root: Path | None = None) -> int:
  target = (root or Path(".")).expanduser().resolve()
  with os.fdopen(os.dup(sys.stdout.fileno()), "wb") as pipe:
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    return serve_stdio(target, sys.stdin.buffer, pipe)
