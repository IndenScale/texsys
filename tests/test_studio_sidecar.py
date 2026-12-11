import base64
import io
import json

import pytest

from texsys.project import initialize_project
from texsys.studio.sidecar import CHUNK, DomainService, _send_result, serve

pytestmark = pytest.mark.studio


def test_stdio_contexts_are_explicit_and_can_be_released(tmp_path):
  root = tmp_path / "model"
  initialize_project(root)
  build = root / "build/studio"
  before = DomainService()
  assert before.dispatch("initialize", {"protocolVersion": 1})["protocolVersion"] == 1
  assert before.dispatch("health", {})["status"] == "ready"
  assert not build.exists()

  cfg = {"contextId": "one", "root": str(root)}
  incoming = [("initialize", {"protocolVersion": 99}), ("health", {}),
              ("initialize", {"protocolVersion": 1}), ("workspace.attach", cfg),
              ("workspace.attach", {**cfg, "contextId": "two"}), ("workspace.info", {"contextId": "one"}),
              ("workspace.release", {"contextId": "one"}), ("domain.state", {"contextId": "one"}),
              ("workspace.attach", {**cfg, "contextId": "two"}), ("shutdown", {})]
  wire = io.BytesIO(b"".join(json.dumps({"id": i, "jsonrpc": "2.0", "method": m, "params": p}).encode() + b"\n"
                             for i, (m, p) in enumerate(incoming)))
  out = io.BytesIO()
  serve(wire, out)
  packets = [json.loads(line) for line in out.getvalue().splitlines()]
  assert [p["id"] for p in packets] == list(range(len(incoming)))
  assert packets[0]["error"]["data"]["code"] == "INCOMPATIBLE_PROTOCOL"
  assert packets[1]["error"]["data"]["code"] == "NOT_INITIALIZED"
  assert packets[3]["result"] == packets[5]["result"]
  assert packets[4]["error"]["data"]["code"] == "CONFLICT"
  assert packets[7]["error"]["data"]["code"] == "STALE_CONTEXT"
  assert packets[8]["result"]["contextId"] == "two"


def test_chunked_domain_results_preserve_utf8_and_response_identity():
  result = {"model": "机组" * CHUNK}
  out = io.BytesIO()
  _send_result(out, 1, result)
  frames = [json.loads(line) for line in out.getvalue().splitlines()]
  assert all(frame["method"] == "rpc.chunk" and frame["params"]["id"] == 1 for frame in frames[:-1])
  data = b"".join(base64.b64decode(frame["params"]["data"]) for frame in frames[:-1])
  assert frames[-1]["result"]["$chunkBytes"] == len(data)
  assert json.loads(data) == result


def test_domain_rpc_reads_declared_artifacts_and_unsaved_scene_buffers(tmp_path):
  from preview_records import preview_record
  from texsys.studio.resources import file_version

  initialize_project(tmp_path)
  source = tmp_path / "build/room.usda"
  text = '#usda 1.0\n\ndef Cube "Room"\n{\n    double size = 3\n}\n'
  source.write_text(text)
  (tmp_path / "build/bom.json").write_text('{"unit": "mm"}')
  preview_record(tmp_path, "one", (
    ("scene", "build/room.usda", {"kind": "scene"}),
    ("bom", "build/bom.json", {"kind": "bom"}),
  ))
  service = DomainService()
  service.dispatch("initialize", {"protocolVersion": 1})
  context = {"contextId": "domain"}
  service.dispatch("workspace.attach", {**context, "root": str(tmp_path)})
  try:
    def call(method, **params):
      return service.dispatch("domain." + method, {**context, **params})
    assert {item["id"] for item in call("preview")["artifacts"]} == {"scene", "bom"}
    inspected = call("previewArtifact", query={"run": "one", "target": "test:preview", "id": "bom"})
    assert inspected["data"] == {"unit": "mm"}
    assert inspected["artifact"]["current"] is True
    metadata = call("fileMetadata", paths=["build/room.usda"])["entries"]["build/room.usda"]
    assert metadata["artifact"]["current"] is False
    assert metadata["artifact"]["freshness"] == "unchecked"

    doc = {"path": "build/room.usda", "version": file_version(source)}
    geom = call("scene", query={**doc, "view": "geometry"})
    assert geom["properties_deferred"]
    identity = geom["objects"][0]["id"]
    properties = call("sceneProperties", body={**doc, "revision": geom["revision"], "ids": [identity]})
    assert properties["revision"] == geom["revision"]
    draft = call("sceneDraft", body={**doc, "content": text.replace("Room", "Draft")})
    assert draft["objects"][0]["id"] == "/Draft" and source.read_text() == text
  finally:
    service.close()


def test_manifest_layout_rebinds_without_losing_original_job_owner(tmp_path, monkeypatch):
  import pytest

  from domain_context import attached_domain
  from texsys.project import ProjectError
  from texsys.studio.runtime import Conflict, StudioRuntime

  initialize_project(tmp_path)
  manifest = tmp_path / "texsys.toml"
  original = manifest.read_text()
  with attached_domain(tmp_path) as request:
    check = request("workspace.info")
    assert check["build"] == "build"
    layout = original.replace('build = "build"', 'build = "out"').replace('source = "src"', 'source = "models"')
    manifest.write_text(layout.replace(f'name = "{check["name"]}"', 'name = "Relocated"'))
    with monkeypatch.context() as active:
      active.setattr(StudioRuntime, "busy", lambda self: True)
      pending = request("workspace.info")
      assert pending["pendingLayout"] and pending["build"] == "build"
      state = request("domain.state", query={"summary": "1"})
      assert state["pendingLayout"] and state["jobs"] == []
      assert request("domain.state", query={"summary": "1", "revision": state["poll_revision"]})["status"] == "unchanged"
      with pytest.raises(Conflict, match="task is still running"):
        request("domain.submitJob", body={})
      assert not (tmp_path / "out/studio").exists()

    current = request("workspace.info")
    assert (current["contextId"], current["build"], current["source"], current["name"]) == (
      check["contextId"], "out", "models", "Relocated")
    assert "pendingLayout" not in current and (tmp_path / "out/studio").is_dir()
    assert request("domain.state", query={"summary": "1"})["project"]["name"] == "Relocated"

    manifest.write_text("malformed")
    with pytest.raises(ProjectError):
      request("domain.preview")
    manifest.write_text(original)
    assert request("workspace.info") == check


def test_attachment_and_metadata_validate_project_paths(tmp_path):
  import pytest

  from domain_context import attached_domain
  from texsys.project import ProjectError

  project = tmp_path / "project"
  initialize_project(project)
  with attached_domain(project) as request:
    assert request("domain.fileMetadata", paths=["missing.file", "src/sample.sdl.json"]) == {"entries": {}}
    for invalid in ("../outside", str(tmp_path), "build/studio/job.json", "src/../build/report"):
      with pytest.raises(ProjectError):
        request("domain.fileMetadata", paths=[invalid])
  alias = tmp_path / "alias"
  alias.mkdir()
  (alias / "texsys.toml").symlink_to(project / "texsys.toml")
  with pytest.raises(ProjectError, match="regular project manifest"):
    with attached_domain(alias):
      pass


def test_oversized_stdio_frame_returns_a_protocol_error(monkeypatch):
  from texsys.studio import sidecar

  monkeypatch.setattr(sidecar, "MAX_FRAME", 64)
  out = io.BytesIO()
  serve(io.BytesIO(b"x" * 65), out)
  assert json.loads(out.getvalue())["error"]["data"] == {"code": "FRAME_TOO_LARGE", "status": 413}


def test_task_storage_must_stay_with_the_project(tmp_path):
  import pytest

  from domain_context import attached_domain
  from texsys.project import ProjectError

  root = tmp_path / "project"
  initialize_project(root)
  other = tmp_path / "other"
  other.mkdir()
  (root / "build/studio").symlink_to(other, target_is_directory=True)
  with pytest.raises(ProjectError, match="Task storage"):
    with attached_domain(root):
      pass
  assert list(other.iterdir()) == []
