"""Physical facts on SDL links and change review."""

from copy import deepcopy

import pytest

from texsys.formal import _check_schema, _check_semantics
from texsys.sdl_text import SdlSyntaxError, json_to_sdl_text, parse_sdl_text
from texsys.semantic_diff import _diff_sdl


def circuit():
  length = {"value": 25, "unit": "m", "state": "known", "source": "sheet 4"}
  link = {"id": "F", "from": "A.p", "to": "B.p", "parameters": {"length": length}, "bindings": {"tray": "Tray1"}}
  net = {"kind": "ac", "connections": ["F", "G"], "parameters": {"limit": {**length, "unit": "%", "value": 3}}}
  return {
    "root": "Grid",
    "schema_version": 2,
    "components": {
      "Terminal": {"ports": {"p": {"kind": "ac", "direction": "inout", "max_connections": 2}}},
      "Tray": {},
      "Grid": {
        "instances": {"A": {"component": "Terminal"}, "B": {"component": "Terminal"}, "Tray1": {"component": "Tray"}},
        "connections": [link, {"id": "G", "from": "A.p", "to": "B.p"}],
        "nets": {"Power": net},
      },
    },
  }


def validate(d):
  return _check_schema(d, "file") or _check_semantics(d, "file")


def test_v2_link_facts_and_references():
  data = circuit()
  assert not validate(data)
  assert parse_sdl_text(json_to_sdl_text(data)) == data
  root = data["components"]["Grid"]
  root["connections"][0]["bindings"]["tray"] = "Absent"
  root["nets"]["Power"]["bindings"] = {"device": "Absent"}
  assert [d.rule for d in validate(data)] == ["L016", "L016"]


@pytest.mark.parametrize(
  "mutation",
  [
    lambda c: c.pop("id"),
    lambda c: c.update(tray_id="Tray1"),
    lambda c: c["parameters"]["length"].pop("source"),
    lambda c: c["parameters"]["length"].update(state="unknown"),
    lambda c: c["parameters"]["length"].update(value=False),
  ],
)
def test_invalid_link_facts(mutation):
  data = circuit()
  mutation(data["components"]["Grid"]["connections"][0])
  assert _check_schema(data, "file")


def test_bad_link_unit_rejected_in_text():
  data = circuit()
  data["components"]["Grid"]["connections"][0]["parameters"]["length"]["unit"] = "badUnit"
  with pytest.raises(SdlSyntaxError):
    json_to_sdl_text(data)


def test_diff_catches_equal_count_and_ignores_member_order():
  base = circuit()
  head = deepcopy(base)
  grid = head["components"]["Grid"]
  grid["connections"].reverse()
  grid["nets"]["Power"]["connections"].reverse()
  assert _diff_sdl("file", base, head) is None
  grid["connections"][0].update({"from": "B.p", "to": "A.p"})
  grid["connections"][1]["parameters"]["length"]["value"] = 26
  grid["nets"]["Power"]["connections"].pop()
  delta = _diff_sdl("file", base, head)
  assert delta["connection_delta"] == 0
  assert [c["connection"] for c in delta["connection_changes"]] == ["F", "G"]
  assert delta["net_changes"][0]["net"] == "Power"
  assert delta["connection_changes"][1]["before"]["to"] == "B.p"
