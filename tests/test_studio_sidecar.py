import base64
import io
import json

from texsys.project import initialize_project
from texsys.studio.sidecar import CHUNK, DomainService, _send_result, serve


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
