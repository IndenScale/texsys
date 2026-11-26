"""Standard JSON Schema (Draft 2020-12) definitions for texsys source artifacts.

Enables zero-extension validation and autocomplete in VS Code, Antigravity IDE,
Cursor, Neovim, and CI validators.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from texsys.formal import VALUE_STATES

SCHEMA_DRAFT = "https://json-schema.org/draft/2020-12/schema"


def sdl_schema() -> dict[str, Any]:
  return {
    "$schema": SCHEMA_DRAFT,
    "$id": "https://indenscale.github.io/texsys/schemas/sdl.schema.json",
    "title": "Texsys SDL JSON Exchange Document",
    "type": "object",
    "required": ["schema_version", "root", "components"],
    "properties": {
      "$schema": {"type": "string"},
      "schema_version": {"type": "integer", "const": 1},
      "root": {"type": "string", "minLength": 1, "description": "Root component name."},
      "imports": {
        "type": "object",
        "additionalProperties": {"type": "string"},
        "description": "Map from alias to relative .sdl.json or @package/module path.",
      },
      "components": {
        "type": "object",
        "minProperties": 1,
        "additionalProperties": {
          "type": "object",
          "properties": {
            "ports": {
              "type": "object",
              "additionalProperties": {
                "type": "object",
                "required": ["kind", "direction"],
                "properties": {
                  "kind": {"type": "string"},
                  "direction": {"type": "string", "enum": ["in", "out", "inout"]},
                  "media": {"type": "string"},
                  "description": {"type": "string"},
                },
              },
            },
            "instances": {
              "type": "object",
              "additionalProperties": {
                "type": "object",
                "required": ["component"],
                "properties": {
                  "component": {"type": "string"},
                  "parameters": {"type": "object"},
                },
              },
            },
            "connections": {
              "type": "array",
              "items": {
                "type": "object",
                "properties": {
                  "from": {"type": "string"},
                  "to": {"type": "string"},
                  "net": {"type": "string"},
                  "kind": {"type": "string"},
                },
              },
            },
            "nets": {"type": "object"},
            "behavior": {
              "type": "object",
              "properties": {
                "reference": {"type": "string"},
                "state": {"type": "string", "enum": sorted(VALUE_STATES)},
              },
            },
          },
        },
      },
    },
  }


def placement_schema() -> dict[str, Any]:
  ownership_schema = {
    "type": "object",
    "required": ["generator", "files", "inputs"],
    "properties": {
      "generator": {"type": "string"},
      "files": {"type": "array", "items": {"type": "string"}},
      "inputs": {"type": "string"},
    },
  }
  return {
    "$schema": SCHEMA_DRAFT,
    "$id": "https://indenscale.github.io/texsys/schemas/placement.schema.json",
    "title": "Texsys Authoritative Layout Source (.placement.json)",
    "type": "object",
    "required": ["schema_version", "component", "frame", "placements"],
    "properties": {
      "$schema": {"type": "string"},
      "schema_version": {"type": "integer", "const": 1},
      "component": {"type": "string", "minLength": 1},
      "frame": {
        "type": "object",
        "required": ["reference", "units", "up_axis"],
        "properties": {
          "reference": {"type": "string"},
          "units": {"type": "string", "const": "m"},
          "up_axis": {"type": "string", "const": "Z"},
        },
      },
      "placements": {
        "type": "object",
        "additionalProperties": {
          "type": "object",
          "required": ["state"],
          "properties": {
            "state": {"type": "string", "enum": ["fixed", "partial", "unplaced"]},
            "position": {
              "type": "array",
              "minItems": 3,
              "maxItems": 3,
              "items": {"type": "number"},
            },
            "rotation_deg": {"type": "number"},
            "relative_to": {"type": "string"},
            "free": {
              "type": "array",
              "items": {"type": "string", "enum": ["x", "y", "z", "rotation"]},
            },
            "origin": ownership_schema,
            "detached_from": ownership_schema,
          },
        },
      },
    },
  }


def routing_schema() -> dict[str, Any]:
  return {
    "$schema": SCHEMA_DRAFT,
    "$id": "https://indenscale.github.io/texsys/schemas/routing.schema.json",
    "title": "Texsys 3D Spatial Routing Source (.routing.json)",
    "type": "object",
    "required": ["schema_version", "routes"],
    "properties": {
      "$schema": {"type": "string"},
      "schema_version": {"type": "integer", "const": 1},
      "discipline": {"type": "string", "enum": ["hvac", "electrical", "optical", "plumbing"]},
      "routes": {
        "type": "array",
        "items": {
          "type": "object",
          "required": ["id", "entity_id", "waypoints"],
          "properties": {
            "id": {"type": "string"},
            "entity_id": {"type": "string"},
            "discipline": {"type": "string"},
            "prim_path": {"type": "string"},
            "waypoints": {
              "type": "array",
              "minItems": 2,
              "items": {
                "type": "array",
                "minItems": 3,
                "maxItems": 3,
                "items": {"type": "number"},
              },
            },
          },
        },
      },
    },
  }


def intent_schema() -> dict[str, Any]:
  return {
    "$schema": SCHEMA_DRAFT,
    "$id": "https://indenscale.github.io/texsys/schemas/intent.schema.json",
    "title": "Texsys SysDA Dual-Loop Synthesis Intent (.intent.json)",
    "type": "object",
    "required": ["project_name"],
    "properties": {
      "$schema": {"type": "string"},
      "schema_version": {"type": "integer"},
      "project_name": {"type": "string"},
      "it_load_mw": {"type": "number", "exclusiveMinimum": 0},
      "constraints": {"type": "object"},
      "objectives": {"type": "array", "items": {"type": "string"}},
      "search_space": {"type": "object"},
      "fault_scenarios": {"type": "array", "items": {"type": "object"}},
    },
  }


def ir_schema() -> dict[str, Any]:
  return {
    "$schema": SCHEMA_DRAFT,
    "$id": "https://indenscale.github.io/texsys/schemas/ir.schema.json",
    "title": "Texsys Facility Scene IR (.ir.json)",
    "type": "object",
    "properties": {
      "$schema": {"type": "string"},
      "schema_version": {"type": "integer"},
      "project": {"type": "object"},
      "room": {"type": "object"},
      "racks": {"type": "array", "items": {"type": "object"}},
      "aisles": {"type": "array", "items": {"type": "object"}},
      "columns": {"type": "array", "items": {"type": "object"}},
      "ac_units": {"type": "array", "items": {"type": "object"}},
      "cdus": {"type": "array", "items": {"type": "object"}},
    },
  }


def requirements_schema() -> dict[str, Any]:
  budget_item = {
    "type": "object",
    "required": ["operator", "limit"],
    "properties": {
      "id": {"type": "string", "minLength": 1},
      "metric": {"type": "string"},
      "operator": {"type": "string", "enum": ["<=", "<", ">=", ">", "=="]},
      "limit": {"type": "number"},
      "unit": {"type": "string"},
      "warn_margin_pct": {"type": "number", "minimum": 0},
      "description": {"type": "string"},
    },
  }
  return {
    "$schema": SCHEMA_DRAFT,
    "$id": "https://indenscale.github.io/texsys/schemas/requirements.schema.json",
    "title": "Texsys Requirements & Performance Budgets (.requirements.json)",
    "type": "object",
    "required": ["schema_version", "requirements"],
    "properties": {
      "$schema": {"type": "string"},
      "schema_version": {"type": "integer", "const": 1},
      "suite": {"type": "string", "minLength": 1},
      "profiles": {
        "type": "object",
        "additionalProperties": {
          "type": "array",
          "minItems": 1,
          "items": {"type": "string", "enum": ["fast", "pr", "nightly"]},
        },
      },
      "budgets": {
        "type": "array",
        "items": {
          **budget_item,
          "required": ["id", "operator", "limit"],
        },
      },
      "requirements": {
        "type": "array",
        "minItems": 1,
        "items": {
          "type": "object",
          "required": ["id", "title", "verification"],
          "properties": {
            "id": {"type": "string", "minLength": 1},
            "title": {"type": "string", "minLength": 1},
            "description": {"type": "string"},
            "source_ref": {"type": "string"},
            "tier": {"type": "string", "enum": ["fast", "pr", "nightly"]},
            "priority": {"type": "string", "enum": ["mandatory", "advisory"]},
            "objects": {"type": "array", "items": {"type": "string", "minLength": 1}},
            "budget_id": {"type": "string", "minLength": 1},
            "budget": budget_item,
            "verification": {
              "type": "object",
              "required": ["kind"],
              "properties": {
                "kind": {
                  "type": "string",
                  "enum": [
                    "formal-check",
                    "build-target",
                    "engineering-check",
                    "scenario",
                    "pex-budget",
                    "package-test",
                    "manual-signoff",
                  ],
                },
                "rule_id": {"type": "string"},
                "file": {"type": "string"},
                "target": {"type": "string"},
                "adapter": {"type": "string"},
                "check_id": {"type": "string"},
                "scenario": {"type": "string"},
                "backend": {"type": "string", "enum": ["scipy", "openmodelica"]},
                "variable": {"type": "string"},
                "operator": {"type": "string"},
                "assertion_index": {"type": "integer", "minimum": 0},
                "discipline": {"type": "string"},
                "entity_id": {"type": "string"},
                "parameter": {"type": "string"},
                "check": {"type": "string", "enum": ["budget", "lvs"]},
                "test_name": {"type": "string"},
                "metric": {"type": "string"},
                "artifact": {"type": "string"},
                "reviewer": {"type": "string"},
                "evidence_digest": {"type": "string"},
              },
            },
            "waiver": {
              "type": "object",
              "required": ["id", "reason", "approved_by"],
              "properties": {
                "id": {"type": "string", "minLength": 1},
                "reason": {"type": "string", "minLength": 1},
                "approved_by": {"type": "string", "minLength": 1},
                "expires_at": {"type": "string"},
                "alternative_evidence": {"type": "string"},
              },
            },
          },
        },
      },
    },
  }


def fsm_schema() -> dict[str, Any]:
  return {
    "$schema": SCHEMA_DRAFT,
    "$id": "https://indenscale.github.io/texsys/schemas/fsm.schema.json",
    "title": "Texsys Declarative Hybrid FSM (.fsm.json)",
    "type": "object",
    "required": ["schema_version", "kind", "model", "state", "source", "initial_state", "states", "transitions"],
    "properties": {
      "$schema": {"type": "string"},
      "schema_version": {"type": "integer", "const": 1},
      "kind": {"type": "string", "const": "fsm"},
      "model": {"type": "string", "minLength": 1},
      "state": {"type": "string", "enum": ["known", "calibrated-reference", "assumed"]},
      "source": {"type": "string", "minLength": 1},
      "safety_critical": {"type": "boolean"},
      "initial_state": {"type": "string", "minLength": 1},
      "fail_safe_state": {"type": "string", "minLength": 1},
      "inputs": {"type": "array"},
      "outputs": {"type": "array"},
      "parameters": {"type": "object"},
      "states": {"type": "object", "minProperties": 1},
      "transitions": {"type": "array"},
      "safety_invariants": {"type": "array"},
    },
  }


def control_graph_schema() -> dict[str, Any]:
  return {
    "$schema": SCHEMA_DRAFT,
    "$id": "https://indenscale.github.io/texsys/schemas/control-graph.schema.json",
    "title": "Texsys Hybrid Control Graph Experiment (.control.json)",
    "type": "object",
    "required": ["schema_version", "kind", "duration_s", "step_size_s"],
    "properties": {
      "$schema": {"type": "string"},
      "schema_version": {"type": "integer", "const": 1},
      "kind": {"type": "string", "const": "control-graph"},
      "duration_s": {"type": "number", "exclusiveMinimum": 0},
      "step_size_s": {"type": "number", "exclusiveMinimum": 0},
      "step_mode": {"type": "string", "enum": ["jacobi", "gauss-seidel"]},
      "sample_periods_s": {"type": "object"},
      "delays": {"type": "object"},
      "parameters": {"type": "object"},
      "signals": {"type": "object"},
      "assertions": {"type": "array"},
    },
  }


def mpc_schema() -> dict[str, Any]:
  return {
    "$schema": SCHEMA_DRAFT,
    "$id": "https://indenscale.github.io/texsys/schemas/mpc.schema.json",
    "title": "Texsys Declarative Model Predictive Control Contract (.mpc.json)",
    "type": "object",
    "required": [
      "schema_version", "kind", "model", "state", "source",
      "sample_time_s", "prediction_horizon", "control_horizon",
      "states", "controls", "prediction_model", "fallback",
    ],
    "properties": {
      "$schema": {"type": "string"},
      "schema_version": {"type": "integer", "const": 1},
      "kind": {"type": "string", "const": "mpc-spec"},
      "model": {"type": "string", "minLength": 1},
      "state": {"type": "string", "enum": ["known", "calibrated-reference", "assumed"]},
      "source": {"type": "string", "minLength": 1},
      "sample_time_s": {"type": "number", "exclusiveMinimum": 0},
      "prediction_horizon": {"type": "integer", "minimum": 1},
      "control_horizon": {"type": "integer", "minimum": 1},
      "states": {"type": "array", "minItems": 1},
      "controls": {"type": "array", "minItems": 1},
      "disturbances": {"type": "array"},
      "prediction_model": {"type": "object"},
      "solver": {"type": "object"},
      "fallback": {
        "type": "object",
        "required": ["mode", "safe_outputs"],
        "properties": {
          "mode": {"type": "string", "enum": ["safe-nominal", "hold-last"]},
          "safe_outputs": {"type": "object"},
        },
      },
    },
  }


def signoff_deck_schema() -> dict[str, Any]:
  discipline_item = {
    "type": "object",
    "required": ["name"],
    "properties": {
      "id": {"type": "string", "minLength": 1},
      "name": {"type": "string", "minLength": 1},
      "current_stage": {"type": "string"},
      "lead_role": {"type": "string"},
      "required_artifacts": {"type": "array", "items": {"type": "string", "minLength": 1}},
      "open_items": {"type": "array", "items": {"type": "string"}},
    },
  }
  return {
    "$schema": SCHEMA_DRAFT,
    "$id": "https://indenscale.github.io/texsys/schemas/signoff-deck.schema.json",
    "title": "Texsys Declarative Sign-Off Deck Specification (.deck.json)",
    "type": "object",
    "required": ["schema_version", "deck_id", "title", "milestone", "scope", "verification_plan"],
    "properties": {
      "$schema": {"type": "string"},
      "schema_version": {"type": "integer", "const": 1},
      "deck_id": {"type": "string", "pattern": "^[A-Za-z0-9][A-Za-z0-9_-]*$"},
      "title": {"type": "string", "minLength": 1},
      "milestone": {"type": "string", "minLength": 1},
      "commitment_level": {"type": "string"},
      "previous_deck_digest": {"type": "string", "pattern": "^sha256:[0-9a-f]{64}$"},
      "scope": {
        "type": "object",
        "required": ["summary"],
        "properties": {
          "summary": {"type": "string", "minLength": 1},
          "boundaries": {"type": "object"},
          "operating_corners": {"type": "array", "items": {"type": "string", "minLength": 1}},
          "exclusions": {"type": "array", "items": {"type": "string"}},
          "approved_open_items": {"type": "array", "items": {"type": "string"}},
        },
      },
      "disciplines": {
        "oneOf": [
          {"type": "object", "additionalProperties": discipline_item},
          {"type": "array", "items": {**discipline_item, "required": ["id", "name"]}},
        ],
      },
      "principals": {
        "type": "array",
        "items": {
          "type": "object",
          "required": ["role", "title"],
          "properties": {
            "role": {"type": "string", "pattern": "^[A-Za-z0-9][A-Za-z0-9_-]*$"},
            "title": {"type": "string", "minLength": 1},
            "organization": {"type": "string"},
            "discipline": {"type": "string"},
            "required": {"type": "boolean"},
            "expected_principal": {"type": "string"},
            "expected_key_fingerprint": {"type": "string", "pattern": "^sha256:[0-9a-f]{64}$"},
          },
        },
      },
      "verification_plan": {
        "type": "object",
        "properties": {
          "formal_check": {"type": "boolean"},
          "build_targets": {"type": "array", "items": {"type": "string", "minLength": 1}},
          "engineering_adapters": {"type": "array", "items": {"type": "string", "minLength": 1}},
          "requirements_profile": {"type": "string", "minLength": 1},
          "scenarios": {
            "type": "array",
            "items": {
              "type": "object",
              "required": ["scenario"],
              "properties": {
                "scenario": {"type": "string", "minLength": 1},
                "backend": {"type": "string", "enum": ["scipy", "openmodelica"]},
              },
            },
          },
          "rule_reports": {"type": "array", "items": {"type": "string", "minLength": 1}},
        },
      },
      "interface_bindings": {
        "type": "array",
        "items": {
          "type": "object",
          "required": ["contract", "provider_discipline", "consumer_discipline", "artifact"],
          "properties": {
            "contract": {"type": "string", "minLength": 1},
            "provider_discipline": {"type": "string", "minLength": 1},
            "consumer_discipline": {"type": "string", "minLength": 1},
            "artifact": {"type": "string", "minLength": 1},
            "description": {"type": "string"},
          },
        },
      },
      "deliverables": {"type": "array", "items": {"type": "string", "minLength": 1}},
      "policy": {
        "type": "object",
        "properties": {
          "require_clean_git": {"type": "boolean"},
          "allow_assumed_parameters": {"type": "boolean"},
        },
      },
    },
  }


def all_schemas() -> dict[str, dict[str, Any]]:
  return {
    "sdl.schema.json": sdl_schema(),
    "placement.schema.json": placement_schema(),
    "routing.schema.json": routing_schema(),
    "intent.schema.json": intent_schema(),
    "ir.schema.json": ir_schema(),
    "requirements.schema.json": requirements_schema(),
    "signoff-deck.schema.json": signoff_deck_schema(),
    "fsm.schema.json": fsm_schema(),
    "control-graph.schema.json": control_graph_schema(),
    "mpc.schema.json": mpc_schema(),
  }


def export_schemas(output_dir: Path) -> list[Path]:
  """Export all standard texsys JSON Schemas to output_dir."""
  target = output_dir.expanduser().resolve()
  target.mkdir(parents=True, exist_ok=True)
  written: list[Path] = []
  for filename, payload in all_schemas().items():
    dest = target / filename
    dest.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    written.append(dest)
  return written
