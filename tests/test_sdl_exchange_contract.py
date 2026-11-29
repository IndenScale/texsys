"""The exported SDL JSON Schema and formal checker share one exchange contract."""

from __future__ import annotations

import pytest

from texsys.formal import _check_schema, _check_semantics
from texsys.schemas import sdl_schema

jsonschema = pytest.importorskip("jsonschema")


def _document(version: int) -> dict:
  behavior = {"reference": "behavior.json", "state": "known", "source": "project:behavior", "parameters": {}}
  connection = {"from": "pump.outlet", "to": "load.inlet"}
  if version == 2:
    connection["id"] = "feed"
  return {
    "schema_version": version,
    "root": "Loop",
    "components": {
      "Pump": {"ports": {"outlet": {"kind": "water", "direction": "out"}}},
      "Load": {"ports": {"inlet": {"kind": "water", "direction": "in"}}},
      "Loop": {
        "behavior": behavior,
        "instances": {"pump": {"component": "Pump"}, "load": {"component": "Load"}},
        "connections": [connection],
      },
    },
  }


def _assert_same_verdict(document: dict) -> None:
  schema_errors = list(jsonschema.Draft202012Validator(sdl_schema()).iter_errors(document))
  formal_errors = _check_schema(document, "src/system.sdl.json")
  assert (not schema_errors) == (not formal_errors), (schema_errors, formal_errors)


@pytest.mark.parametrize("version", [1, 2])
@pytest.mark.parametrize("mutation", [
  lambda doc: doc.update(schema_version=float(doc["schema_version"])),
  lambda doc: doc["components"]["Pump"]["ports"]["outlet"].update(max_connections=1.0),
])
def test_json_schema_numeric_semantics_are_shared(version: int, mutation) -> None:
  document = _document(version)
  mutation(document)
  _assert_same_verdict(document)
  assert not _check_schema(document, "x")


@pytest.mark.parametrize("version", [1, 2])
def test_valid_v1_and_v2_documents_pass_both_validators(version: int) -> None:
  _assert_same_verdict(_document(version))


@pytest.mark.parametrize("version", [1, 2])
@pytest.mark.parametrize("mutation", [
  lambda doc: doc.update(schema_version=3),
  lambda doc: doc.update(unexpected=True),
  lambda doc: doc["components"]["Pump"]["ports"]["outlet"].update(media="water"),
  lambda doc: doc["components"]["Loop"]["connections"][0].update(net="N1"),
  lambda doc: doc["components"]["Loop"]["connections"][0].update(kind="water"),
  lambda doc: doc["components"]["Loop"]["connections"][0].update(**{"from": "pump"}),
  lambda doc: doc["components"]["Loop"]["behavior"].update(reference=""),
  lambda doc: doc["components"]["Loop"]["behavior"].update(state="invented"),
])
def test_invalid_common_shapes_fail_both_validators(version: int, mutation) -> None:
  document = _document(version)
  mutation(document)
  _assert_same_verdict(document)


@pytest.mark.parametrize("version", [1, 2])
@pytest.mark.parametrize("target", ["/absolute.sdl.json", "../escape.sdl.json", "bad.json"])
def test_import_path_contract_is_shared(version: int, target: str) -> None:
  document = _document(version)
  document["imports"] = {"Lib": target}
  _assert_same_verdict(document)
  assert _check_schema(document, "x")


def test_v1_connection_id_is_rejected_but_v2_identifier_is_optional() -> None:
  v1 = _document(1)
  v1["components"]["Loop"]["connections"][0]["id"] = "feed"
  _assert_same_verdict(v1)
  assert _check_schema(v1, "x")

  v2 = _document(2)
  del v2["components"]["Loop"]["connections"][0]["id"]
  _assert_same_verdict(v2)
  assert not _check_schema(v2, "x")


def test_behavior_provenance_is_required_in_both_versions() -> None:
  for version in (1, 2):
    document = _document(version)
    del document["components"]["Loop"]["behavior"]["source"]
    _assert_same_verdict(document)
    assert _check_schema(document, "x")


def test_import_alias_collision_and_non_root_nets_are_semantic_errors() -> None:
  document = _document(2)
  document["imports"] = {"Pump": "library/pump.sdl.json"}
  assert any(item.rule == "S002" and item.object == "imports.Pump"
             for item in _check_semantics(document, "x"))

  document = _document(2)
  document["components"]["Pump"]["nets"] = {}
  assert any(item.rule == "S002" and item.object == "components.Pump.nets"
             for item in _check_semantics(document, "x"))


def test_v2_named_nets_are_part_of_the_same_contract() -> None:
  document = _document(2)
  document["components"]["Loop"]["nets"] = {"CHW": {"kind": "water", "connections": ["feed"]}}
  _assert_same_verdict(document)
  assert not _check_schema(document, "x")

  document["components"]["Loop"]["nets"]["CHW"]["connections"] = ["missing"]
  _assert_same_verdict(document)  # structural schema passes; formal semantics reports L011
