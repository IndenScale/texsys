from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from texsys.formal import _validate_sdl_schema, sdl_exchange_schema
from texsys.sdl_text import (
  ALLOWED_UNITS,
  SdlSyntaxError,
  format_sdl_text,
  is_valid_unit,
  json_to_sdl_text,
  parse_sdl_text,
  sdl_text_to_json,
)

ROOT = Path(__file__).resolve().parents[1]


def test_minimal_example_lossless_roundtrip_and_format_idempotency() -> None:
  src_path = ROOT / "examples/minimal/src/system.sdl.json"
  original = json.loads(src_path.read_text(encoding="utf-8"))

  sdl_text = json_to_sdl_text(original)
  assert "schema_version 1" in sdl_text
  assert "root TwoPumpLoop" in sdl_text
  assert "connection pump-01.outlet -> pump-02.inlet" in sdl_text

  formatted_once = format_sdl_text(sdl_text)
  formatted_twice = format_sdl_text(formatted_once)
  assert formatted_once == sdl_text
  assert formatted_twice == formatted_once

  roundtrip = json.loads(sdl_text_to_json(formatted_once))
  assert roundtrip == original
  assert _validate_sdl_schema(roundtrip, sdl_exchange_schema()) == []


def test_hvac_dynamic_station_lossless_roundtrip_and_schema_validity() -> None:
  src_path = ROOT / "examples/hvac-dynamic-station/src/system.sdl.json"
  original = json.loads(src_path.read_text(encoding="utf-8"))

  sdl_text = json_to_sdl_text(src_path.read_text(encoding="utf-8"))
  assert "schema_version 2" in sdl_text
  assert "net CHW {" in sdl_text
  assert 'kind = "chilled-water"' in sdl_text

  formatted_once = format_sdl_text(sdl_text)
  formatted_twice = format_sdl_text(formatted_once)
  assert formatted_twice == formatted_once

  roundtrip = json.loads(sdl_text_to_json(formatted_once))
  assert roundtrip == original
  assert _validate_sdl_schema(roundtrip, sdl_exchange_schema()) == []
  # Ensure int vs float scalar fidelity (e.g. 120 stays int, 4.5e-05 stays float)
  chiller_params = roundtrip["components"]["Chiller"]["behavior"]["parameters"]
  assert type(chiller_params["capacity_kw"]["value"]) is int
  assert chiller_params["capacity_kw"]["value"] == 120
  pipe_params = roundtrip["components"]["ChilledPipe"]["behavior"]["parameters"]
  assert type(pipe_params["roughness_m"]["value"]) is float
  assert pipe_params["roughness_m"]["value"] == pytest.approx(4.5e-05)


def test_all_valid_repository_sdl_json_files_roundtrip_losslessly() -> None:
  checked = 0
  for path in sorted(ROOT.rglob("*.sdl.json")):
    if "invalid" in path.parts:
      continue
    original = json.loads(path.read_text(encoding="utf-8"))
    sdl_text = json_to_sdl_text(original)
    roundtrip = parse_sdl_text(sdl_text)
    assert roundtrip == original, f"Roundtrip mismatch for {path}"
    assert format_sdl_text(sdl_text) == sdl_text
    checked += 1
  assert checked >= 10


def test_comments_v2_nets_and_lossless_extension_attributes() -> None:
  source = """
// Top-level slash comment
# Top-level hash comment
schema "https://indenscale.github.io/texsys/schemas/sdl.schema.json"
schema_version 2
root CoolingPlant
revision = "r2"

imports {
  ExtPump = "library/modules/pump/pump.sdl.json"
}

component LeafChiller {
  // Port with max_connections and extension fields
  port chw_in {
    direction = in
    kind = "chilled-water"
    max_connections = 2
    flange_dn = 80
  }
  port chw_out {
    direction = out
    kind = "chilled-water"
  }

  geometry_budget {
    length_m {
      min = 1.5
      max = 12.0
    }
  }

  behavior {
    reference = "assets/chiller.mo"
    state = known
    source = "Vendor curve sheet A"
    model_family = "centrifugal"

    param capacity_kw = 500 "kW" {
      state = known
      source = "Datasheet table 1"
      tolerance_pct = 2.5
    }

    param part_load_cop {
      unit = "1"
      state = unknown
      source = "Pending vendor curve"
    }
  }
}

component CoolingPlant {
  instance ch-1 : LeafChiller {
    param capacity_kw = 600 "kW" {
      state = assumed
      source = "Project sizing override"
    }
    bay_tag = "B1"
  }
  instance ch-2 : LeafChiller

  # Connection without spaces around ->
  connection c-loop: ch-1.chw_out->ch-2.chw_in {
    insulated = true
  }

  net CHW {
    kind = "chilled-water"
    members = ["c-loop"]
    attributes {
      design_delta_t_k = 5.0
      medium = "water"
    }
    priority = 1
  }

  net SPARE {
    kind = "chilled-water"
    members = []
  }

  attr "port" = "reserved-keyword-attr"
}
"""
  parsed = parse_sdl_text(source)
  assert parsed["$schema"] == "https://indenscale.github.io/texsys/schemas/sdl.schema.json"
  assert parsed["revision"] == "r2"
  assert parsed["imports"] == {"ExtPump": "library/modules/pump/pump.sdl.json"}

  leaf = parsed["components"]["LeafChiller"]
  assert leaf["ports"]["chw_in"]["flange_dn"] == 80
  assert leaf["geometry_budget"] == {"length_m": {"min": 1.5, "max": 12.0}}
  assert leaf["behavior"]["model_family"] == "centrifugal"
  assert leaf["behavior"]["parameters"]["capacity_kw"]["tolerance_pct"] == 2.5
  assert "value" not in leaf["behavior"]["parameters"]["part_load_cop"]

  plant = parsed["components"]["CoolingPlant"]
  assert plant["instances"]["ch-1"]["bay_tag"] == "B1"
  assert plant["instances"]["ch-1"]["parameters"]["capacity_kw"]["value"] == 600
  assert plant["connections"] == [
    {"id": "c-loop", "from": "ch-1.chw_out", "to": "ch-2.chw_in", "insulated": True}
  ]
  assert plant["nets"]["CHW"] == {
    "kind": "chilled-water",
    "connections": ["c-loop"],
    "attributes": {"design_delta_t_k": 5.0, "medium": "water"},
    "priority": 1,
  }
  assert plant["nets"]["SPARE"] == {"kind": "chilled-water", "connections": []}
  assert plant["port"] == "reserved-keyword-attr"

  # Lossless roundtrip with all extensions
  sdl_again = json_to_sdl_text(parsed)
  assert parse_sdl_text(sdl_again) == parsed
  assert format_sdl_text(sdl_again) == sdl_again


def test_syntax_errors_report_exact_line_and_column() -> None:
  bad_char = "schema_version 1\nroot A\ncomponent A {\n  @bad\n}\n"
  with pytest.raises(SdlSyntaxError) as exc_info:
    parse_sdl_text(bad_char)
  err = exc_info.value
  assert err.code == "SDL-LEX-001"
  assert err.line == 4
  assert err.column == 3
  assert "@bad" in err.context

  unterminated_str = 'schema_version 1\nroot A\ncomponent A {\n  note = "unclosed\n}\n'
  with pytest.raises(SdlSyntaxError) as exc_info:
    parse_sdl_text(unterminated_str)
  err = exc_info.value
  assert err.code == "SDL-LEX-002"
  assert err.line == 4
  assert err.column == 10

  missing_arrow = "schema_version 1\nroot A\ncomponent A {\n  connection a.out b.in\n}\n"
  with pytest.raises(SdlSyntaxError) as exc_info:
    parse_sdl_text(missing_arrow)
  err = exc_info.value
  assert err.code == "SDL-SYN-001"
  assert err.line == 4
  assert err.column == 20

  leading_zero = "schema_version 01\nroot A\ncomponent A {}\n"
  with pytest.raises(SdlSyntaxError) as exc_info:
    parse_sdl_text(leading_zero)
  err = exc_info.value
  assert err.code == "SDL-LEX-004"
  assert err.line == 1
  assert err.column == 16


def test_unit_validation_rejects_illegal_or_missing_units() -> None:
  assert is_valid_unit("kW")
  assert is_valid_unit("1")
  assert "m3/s" in ALLOWED_UNITS
  assert not is_valid_unit("bogus_unit")
  assert not is_valid_unit("")

  unknown_unit_sdl = """schema_version 1
root A
component A {
  behavior {
    reference = "assets/a.mo"
    state = known
    source = "spec"
    param power = 100 "megawatts_invalid" {
      state = known
      source = "spec"
    }
  }
}
"""
  with pytest.raises(SdlSyntaxError) as exc_info:
    parse_sdl_text(unknown_unit_sdl)
  err = exc_info.value
  assert err.code == "SDL-UNIT-002"
  assert err.line == 8
  assert err.column == 23

  missing_unit_sdl = """schema_version 1
root A
component A {
  behavior {
    reference = "assets/a.mo"
    state = known
    source = "spec"
    param power = 100 {
      state = known
      source = "spec"
    }
  }
}
"""
  with pytest.raises(SdlSyntaxError) as exc_info:
    parse_sdl_text(missing_unit_sdl)
  assert exc_info.value.code == "SDL-UNIT-001"
  assert exc_info.value.line == 8

  bad_json_doc = {
    "schema_version": 1,
    "root": "A",
    "components": {
      "A": {
        "behavior": {
          "reference": "assets/a.mo",
          "state": "known",
          "source": "spec",
          "parameters": {
            "p": {"value": 10, "unit": "kw_wrong_case", "state": "known", "source": "spec"}
          },
        }
      }
    },
  }
  with pytest.raises(SdlSyntaxError) as exc_info:
    json_to_sdl_text(bad_json_doc)
  assert exc_info.value.code == "SDL-UNIT-002"


@pytest.mark.parametrize(
  ("sdl_source", "expected_code"),
  [
    # Missing required top-level blocks
    ("root A\ncomponent A {}\n", "SDL-SEM-001"),
    ("schema_version 1\ncomponent A {}\n", "SDL-SEM-001"),
    ("schema_version 1\nroot A\n", "SDL-SEM-001"),
    ("schema_version 1\nroot MissingComp\ncomponent A {}\n", "SDL-SEM-003"),
    # Missing required port / net / behavior / param fields
    ("schema_version 1\nroot A\ncomponent A {\n  port p { direction = in }\n}\n", "SDL-SEM-001"),
    ("schema_version 1\nroot A\ncomponent A {\n  port p { kind = \"water\" }\n}\n", "SDL-SEM-001"),
    ("schema_version 2\nroot A\ncomponent A {\n  net N { kind = \"water\" }\n}\n", "SDL-SEM-001"),
    ("schema_version 1\nroot A\ncomponent A {\n  behavior { reference = \"a.mo\"\n state = known }\n}\n", "SDL-SEM-001"),
    (
      'schema_version 1\nroot A\ncomponent A {\n  behavior {\n    reference = "a.mo"\n    state = known\n    source = "s"\n    param p "kW" {\n      state = known\n      source = "s"\n    }\n  }\n}\n',
      "SDL-SEM-001",
    ),
    # Duplicate definitions
    ("schema_version 1\nschema_version 1\nroot A\ncomponent A {}\n", "SDL-SEM-002"),
    ("schema_version 1\nroot A\ncomponent A {}\ncomponent A {}\n", "SDL-SEM-002"),
    (
      'schema_version 1\nroot A\ncomponent A {\n  port p { direction = in\n kind = "w" }\n  port p { direction = out\n kind = "w" }\n}\n',
      "SDL-SEM-002",
    ),
    ("schema_version 1\nroot A\ncomponent A {\n  instance i1 : A\n  instance i1 : A\n}\n", "SDL-SEM-002"),
    (
      "schema_version 2\nroot A\ncomponent A {\n  connection c1: a.x -> b.y\n  connection c1: a.x -> b.z\n}\n",
      "SDL-SEM-002",
    ),
    (
      'schema_version 2\nroot A\ncomponent A {\n  net N { kind = "w"\n members = ["c1", "c1"] }\n}\n',
      "SDL-SEM-002",
    ),
  ],
)
def test_missing_required_and_duplicate_definitions_are_rejected(sdl_source: str, expected_code: str) -> None:
  with pytest.raises(SdlSyntaxError) as exc_info:
    parse_sdl_text(sdl_source)
  assert exc_info.value.code == expected_code


@pytest.mark.parametrize(
  ("bad_input", "expected_code"),
  [
    ("", "SDL-SYN-002"),
    ("   \n// only comment\n# another\n", "SDL-SYN-002"),
    (None, "SDL-SYN-002"),
    (123, "SDL-SYN-002"),
    ("schema_version 3\nroot A\ncomponent A {}\n", "SDL-SEM-003"),
    ("schema_version 0\nroot A\ncomponent A {}\n", "SDL-SEM-003"),
    ("schema_version true\nroot A\ncomponent A {}\n", "SDL-SEM-003"),
    ('schema_version 1\nroot A\ncomponent A {\n  port p { direction = side\n kind = "w" }\n}\n', "SDL-SEM-004"),
    (
      'schema_version 1\nroot A\ncomponent A {\n  port p { direction = in\n kind = "w"\n max_connections = 0 }\n}\n',
      "SDL-SEM-005",
    ),
    ("schema_version 1\nroot A\ncomponent A {\n  connection c1: a.x -> b.y\n}\n", "SDL-SEM-006"),
    ('schema_version 1\nroot A\ncomponent A {\n  net N { kind = "w"\n members = [] }\n}\n', "SDL-SEM-006"),
    (
      'schema_version 1\nroot A\ncomponent A {\n  behavior {\n    reference = "a.mo"\n    state = known\n    source = "s"\n    param p = true "1" {\n      state = known\n      source = "s"\n    }\n  }\n}\n',
      "SDL-SEM-005",
    ),
    (
      'schema_version 1\nroot A\ncomponent A {\n  behavior {\n    reference = "a.mo"\n    state = known\n    source = "s"\n    param p = 10 "kW" {\n      state = unknown\n      source = "s"\n    }\n  }\n}\n',
      "SDL-SEM-007",
    ),
    (
      "schema_version 1\nroot A\ncomponent A {\n  geometry_budget {\n    len_m {\n      min = 10\n      max = 5\n    }\n  }\n}\n",
      "SDL-SEM-005",
    ),
    (
      "schema_version 1\nroot A\ncomponent A {\n  x = NaN\n}\n",
      "SDL-LEX-004",
    ),
  ],
)
def test_out_of_bounds_and_invalid_inputs_are_rejected(bad_input: object, expected_code: str) -> None:
  with pytest.raises(SdlSyntaxError) as exc_info:
    parse_sdl_text(bad_input)  # type: ignore[arg-type]
  assert exc_info.value.code == expected_code


def test_json_to_sdl_text_rejects_missing_or_out_of_bounds_json_inputs() -> None:
  for bad in ("", "   ", "{bad json", "[]", None):
    with pytest.raises(SdlSyntaxError):
      json_to_sdl_text(bad)  # type: ignore[arg-type]

  nan_doc = {
    "schema_version": 1,
    "root": "A",
    "components": {
      "A": {
        "behavior": {
          "reference": "a.mo",
          "state": "known",
          "source": "s",
          "parameters": {
            "p": {"value": math.nan, "unit": "1", "state": "known", "source": "s"}
          },
        }
      }
    },
  }
  with pytest.raises(SdlSyntaxError) as exc_info:
    json_to_sdl_text(nan_doc)
  assert exc_info.value.code == "SDL-SEM-001"
