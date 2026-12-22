"""Datacenter judge input priority and derived-evidence authority tests."""

from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module", autouse=True)
def _domain_paths():
  paths = [ROOT / "packages" / "datacenter" / "src", ROOT / "packages" / "domain-rc" / "src"]
  added = [str(path) for path in paths if str(path) not in sys.path]
  sys.path[:0] = added
  yield
  for path in added:
    sys.path.remove(path)


def _write(root: Path, name: str, document: dict) -> None:
  (root / "src").mkdir(exist_ok=True)
  (root / "src" / name).write_text(json.dumps(document), encoding="utf-8")


def _derived() -> dict:
  return {"schema_version": 1, "kind": "aidc-derived-design", "project_name": "authoritative"}


def _intent() -> dict:
  return {"schema_version": 1, "project_name": "intent", "liquid_rack_count": 2, "rack_power_kw": 100.0}


def test_design_inputs_have_explicit_priority_and_source_metadata(tmp_path: Path) -> None:
  from texsys_datacenter.judge_adapter import DatacenterJudgeProvider

  _write(tmp_path, "aidc.intent.json", _intent())
  _write(tmp_path, "aidc.design.json", _derived())
  _write(tmp_path, "derived-design.json", {**_derived(), "project_name": "selected"})

  found = DatacenterJudgeProvider().find_design_document(tmp_path, "src")
  assert found is not None
  assert found.path.name == "derived-design.json"
  assert found.document["project_name"] == "selected"
  assert found.metadata["priority"] == 1
  assert found.metadata["authority"] == "authoritative-derived-input"
  assert found.metadata["lower_priority_inputs_present"] == ["aidc.design.json", "aidc.intent.json"]
  assert found.metadata["document_digest"].startswith("sha256:")


def test_strict_intent_is_indeterminate_and_never_compiled_as_derived(tmp_path: Path, monkeypatch) -> None:
  from texsys_datacenter import judge_adapter
  from texsys.overlays import OverlayBundle

  _write(tmp_path, "aidc.intent.json", _intent())
  provider = judge_adapter.DatacenterJudgeProvider()
  found = provider.find_design_document(tmp_path, "src")
  assert found is not None

  def must_not_compile():
    raise AssertionError("intent was compiled as derived evidence")

  monkeypatch.setattr(judge_adapter, "_get_compile_and_verify", must_not_compile)
  result = provider.verify(
    tmp_path, found.document, OverlayBundle(), mode="strict-derived", design_source=found.metadata,
  )
  assert result["status"] == "indeterminate"
  assert result["derivation_manifest"] is None
  assert result["unresolved"][0]["reason"] == "MISSING-AUTHORITATIVE-DERIVED-SOURCE"
  assert result["design_source"]["source_kind"] == "design-intent"


def test_non_strict_intent_normalization_is_explicitly_labeled(tmp_path: Path, monkeypatch) -> None:
  from texsys_datacenter import judge_adapter
  from texsys.overlays import OverlayBundle

  _write(tmp_path, "aidc.intent.json", _intent())
  provider = judge_adapter.DatacenterJudgeProvider()
  found = provider.find_design_document(tmp_path, "src")
  assert found is not None
  captured = {}

  def compile_stub(document, **kwargs):
    captured.update(document=document, **kwargs)
    return {"status": "pass", "violations": [], "unresolved": [], "domain_results": {}}

  monkeypatch.setattr(judge_adapter, "_get_compile_and_verify", lambda root: compile_stub)
  result = provider.verify(
    tmp_path, found.document, OverlayBundle(), mode="full", design_source=found.metadata,
  )
  assert captured["document"]["kind"] == "aidc-derived-design"
  assert captured["strict_derived"] is False
  assert result["design_source"]["source_kind"] == "design-intent"
  assert result["design_source"]["compatibility_mode"] == "intent-normalized-legacy"
  assert result["design_source"]["document_digest"] != result["design_source"]["normalized_document_digest"]
  assert any(item["rule"] == "JUDGE-SOURCE-AUTHORITY-001" for item in result["policy_warnings"])


@pytest.mark.parametrize("mode", ["full", "strict-derived"])
@pytest.mark.parametrize("changed", ["file", "metadata", "deleted", "missing", "priority", "intent"])
def test_stale_source_identity_blocks_before_solver(tmp_path, monkeypatch, mode, changed):
  from texsys_datacenter import judge_adapter
  from texsys.overlays import OverlayBundle

  provider = judge_adapter.DatacenterJudgeProvider()
  _write(tmp_path, "aidc.design.json", _derived())
  selected = provider.find_design_document(tmp_path, "src")
  assert selected
  metadata = dict(selected.metadata)
  if changed == "file":
    _write(tmp_path, "aidc.design.json", {**_derived(), "project_name": "changed"})
  elif changed == "metadata":
    metadata["document_digest"] = "sha256:" + "a" * 64
  elif changed == "priority":
    _write(tmp_path, "derived-design.json", _derived())
  elif changed == "intent":
    _write(tmp_path, "aidc.intent.json", _intent())
    selected.path.unlink()
  elif changed == "missing":
    del metadata["source_kind"]
  else:
    selected.path.unlink()
  monkeypatch.setattr(judge_adapter, "_get_compile_and_verify", lambda root: pytest.fail("bad source was compiled"))
  result = provider.verify(tmp_path, selected.document, OverlayBundle(), mode=mode, design_source=metadata)
  assert result["status"] == ("indeterminate" if changed in ("missing", "deleted") else "fail")
  issue, = result["violations"] + result["unresolved"]
  assert issue["rule"] == "JUDGE-SOURCE-AUTHORITY-001"
  assert not result["domain_results"] and result["derivation_manifest"] is None


@pytest.mark.parametrize("raw", ["error", "indeterminate", "fail", "pass"])
def test_empty_diagnostics_do_not_clear_engine_status(tmp_path, monkeypatch, raw):
  from texsys_datacenter import judge_adapter
  from texsys.overlays import OverlayBundle
  from texsys.project import ProjectError

  def compile_trial(doc, **kwargs):
    return {"status": raw, "domain_results": {}, "violations": [], "unresolved": []}
  monkeypatch.setattr(judge_adapter, "_get_compile_and_verify", lambda root: compile_trial)
  provider = judge_adapter.DatacenterJudgeProvider()
  result = provider.verify(tmp_path, _derived(), OverlayBundle(), mode="full")
  assert result["status"] == raw == result["raw_status"]
  with pytest.raises(ProjectError, match="Unsupported"):
    provider.verify(tmp_path, _derived(), OverlayBundle(), mode="strict-dervied")


def test_source_from_another_directory_cannot_be_selected(tmp_path):
  from texsys_datacenter.judge_adapter import DatacenterJudgeProvider
  from texsys.project import ProjectError

  _write(tmp_path, "aidc.intent.json", _intent())
  elsewhere = tmp_path / "elsewhere.json"
  elsewhere.write_text(json.dumps(_derived()))
  (tmp_path / "src" / "derived-design.json").symlink_to(elsewhere)
  with pytest.raises(ProjectError, match="regular project source"):
    DatacenterJudgeProvider().find_design_document(tmp_path, "src")
