"""Private stdio endpoint for workspace-scoped texsys domain operations."""

import base64
import json
import os
from pathlib import Path
import sys
import traceback

from texsys.project import ProjectError, parse_project_manifest
from . import discover_plugins
from .preview import ProjectPreview
from .runtime import Conflict, StudioRuntime

PROTOCOL = 1
MAX_FRAME = 12 * 1024 * 1024
MAX_RESULT = 256 * 1024 * 1024
CHUNK = 256 * 1024


def describe_plugins():
  plugins, diagnostics = discover_plugins()
  return {"plugins": [{"manifest": p.manifest, "frontend": str(p.frontend.resolve())} for p in plugins.values()],
          "diagnostics": diagnostics}


class DomainContext:
  def __init__(self, identity, root, protected):
    self.id = identity
    self.runtime = runtime = StudioRuntime(root)
    self.previews = ProjectPreview(runtime.root, runtime.build, persist_index=True)
    self.scene = None
    self.protected = protected

  def denied(self, path):
    for protected in self.protected:
      if path == protected:
        return True
      try:
        if path.samefile(protected):
          return True
      except FileNotFoundError:
        continue
    return False

  def info(self):
    project = self.runtime.project
    return {"contextId": self.id, "root": str(project.root), "name": project.name,
            "source": project.source, "assets": project.assets, "build": project.build}

  def request(self, method, params):
    runtime = self.runtime
    query, body = params.get("query", {}), params.get("body", {})
    if not isinstance(query, dict) or not isinstance(body, dict):
      raise ProjectError("Expected query and body objects.")
    if method == "workspace.info":
      return self.info()
    if method == "workspace.busy":
      return {"busy": runtime.busy()}
    if method == "domain.state":
      return runtime.state(summary=query.get("summary") == "1", plugin_id=query.get("plugin"),
                           known=query.get("revision", ""), branch=params.get("branch"))
    if method == "domain.edit":
      return runtime.edit(body)
    if method == "domain.submitJob":
      return runtime.submit(body)
    if method == "domain.cancelJob":
      return runtime.cancel(params.get("jobId"))
    if method == "domain.validateCheckout":
      if parse_project_manifest(runtime.root, params["manifest"].encode("utf-8")) != runtime.project:
        raise ProjectError("目标提交改变了项目名称或目录布局，请在终端切换后重新打开项目。")
      return {"ok": True}
    if method == "domain.fileMetadata":
      paths = params.get("paths")
      if paths is None:
        entries = self.previews.file_entries(previews_only=True)
      else:
        if not isinstance(paths, list) or len(paths) > 5000 or not all(isinstance(p, str) for p in paths):
          raise ProjectError("Expected project-relative file paths.")
        entries = [entry for path in dict.fromkeys(paths) for entry in self.previews.file_entries(path)]
      return {"entries": {entry["path"]: entry for entry in entries}}
    if method == "domain.preview":
      return self.previews.read(query.get("root", ""))
    if method == "domain.previewArtifact":
      return self.previews.artifact(query.get("run", ""), query.get("target", ""), query.get("id", ""))
    if method in {"domain.scene", "domain.sceneDraft", "domain.sceneProperties"}:
      if self.scene is None:
        from .scene import ScenePreview
        self.scene = ScenePreview(runtime.root, runtime.build, previews=self.previews, denied=self.denied)
      if method == "domain.sceneProperties":
        return self.scene.read_properties(body.get("path"), body.get("version"), body.get("revision"), body.get("ids"))
      if method == "domain.sceneDraft":
        if not isinstance(body.get("content"), str):
          raise ProjectError("Scene preview requires the current document text.")
        return self.scene.read_file(body.get("path"), version=body.get("version", ""), content=body["content"])
      if "path" in query:
        return self.scene.read_file(query["path"], query.get("revision", ""), version=query.get("version", ""),
                                    geometry_only=query.get("view") == "geometry")
      return self.scene.read(query.get("revision", ""), run=query.get("run", ""), target=query.get("target", ""),
                             artifact=query.get("artifact", ""))
    if method in {"domain.designIndex", "domain.library"}:
      from .library_sources import library_index, reference_library_entry
      if method == "domain.designIndex":
        return library_index(runtime.root, runtime.project.source, [])
      if body.get("action") == "index":
        return library_index(runtime.root, runtime.project.source, body.get("folders"))
      if body.get("action") == "reference":
        with runtime.lock:
          return reference_library_entry(runtime.root, body)
      raise ProjectError("Unknown library operation.")
    if method == "domain.design":
      from texsys.editing import apply_edit, plan_edit, read_design
      if body.get("action") == "inspect":
        return read_design(runtime.root, body.get("source"))
      if body.get("action") == "plan":
        return plan_edit(runtime.root, body.get("request"))
      if body.get("action") == "edit":
        with runtime.lock:
          result = plan_edit(runtime.root, body.get("request"))
          if result["status"] == "pass":
            result = apply_edit(runtime.root, body.get("request"), result["plan"])
          return result
      raise ProjectError("Unknown design operation.")
    raise RpcError(-32601, "METHOD_NOT_FOUND", "Unknown domain method.", 404)


class RpcError(Exception):
  def __init__(self, number, code, message, status):
    super().__init__(message)
    self.number, self.code, self.status = number, code, status


class DomainService:
  def __init__(self):
    self.initialized = False
    self.contexts = {}
    self.stopping = False

  def dispatch(self, method, params):
    if method == "initialize":
      if type(params.get("protocolVersion")) is not int or params["protocolVersion"] != PROTOCOL:
        raise RpcError(-32001, "INCOMPATIBLE_PROTOCOL", "Incompatible Studio domain protocol.", 503)
      self.initialized = True
      return {"protocolVersion": PROTOCOL, "maxFrameBytes": MAX_FRAME, "maxResultBytes": MAX_RESULT,
              "capabilities": ["workspaceContexts", "jobs", "preview", "chunkedResults"]}
    if not self.initialized:
      raise RpcError(-32002, "NOT_INITIALIZED", "Initialize the Studio domain service first.", 503)
    if method == "health":
      return {"status": "ready", "protocolVersion": PROTOCOL}
    if method == "plugins.describe":
      return describe_plugins()
    if method == "shutdown":
      self.close()
      self.stopping = True
      return {}
    identity = params.get("contextId")
    if not isinstance(identity, str) or not identity or len(identity) > 256:
      raise ProjectError("A workspace context is required.")
    context = self.contexts.get(identity)
    if method == "workspace.attach":
      if not isinstance(params.get("root"), str) or not Path(params["root"]).is_absolute():
        raise ProjectError("An absolute workspace path is required.")
      root = Path(params["root"]).resolve(strict=True)
      if context:
        if root != context.runtime.root:
          raise Conflict("Workspace context already exists.")
        return context.info()
      if any(owner.runtime.root == root for owner in self.contexts.values()):
        raise Conflict("Workspace already has a domain owner.")
      protected = params.get("protectedFiles", [])
      if not isinstance(protected, list) or not all(isinstance(p, str) and Path(p).is_absolute() for p in protected):
        raise ProjectError("Expected absolute protected file paths.")
      context = self.contexts[identity] = DomainContext(identity, root, tuple(Path(p).resolve() for p in protected))
      return context.info()
    if context is None:
      raise RpcError(-32004, "STALE_CONTEXT", "Unknown or released workspace context.", 409)
    if method == "workspace.release":
      if context.runtime.busy():
        raise Conflict("A domain task is still running.")
      context.runtime.close()
      del self.contexts[identity]
      return {}
    return context.request(method, params)

  def close(self):
    for context in self.contexts.values():
      context.runtime.close()
    self.contexts.clear()


def _json(value):
  return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _send_result(pipe, identity, result):
  payload = _json(result)
  if len(payload) > MAX_RESULT:
    raise RpcError(-32005, "RESULT_TOO_LARGE", "Domain result exceeds the negotiated size limit.", 413)
  if len(payload) > CHUNK:
    for start in range(0, len(payload), CHUNK):
      data = base64.b64encode(payload[start:start + CHUNK]).decode("ascii")
      packet = {"jsonrpc": "2.0", "method": "rpc.chunk", "params": {"id": identity, "data": data}}
      pipe.write(_json(packet) + b"\n")
    payload = _json({"$chunkBytes": len(payload)})
  pipe.write(b'{"jsonrpc":"2.0","id":' + _json(identity) + b',"result":' + payload + b"}\n")


def serve(source, pipe):
  service = DomainService()
  try:
    while not service.stopping:
      frame = source.readline(MAX_FRAME + 1)
      if not frame:
        break
      if len(frame) > MAX_FRAME:
        raise ProjectError("Domain RPC frame exceeds maximum size.")
      identity = None
      try:
        try:
          request = json.loads(frame)
        except (UnicodeError, ValueError):
          raise RpcError(-32700, "PARSE_ERROR", "Invalid JSON.", 400) from None
        if (not isinstance(request, dict) or request.get("jsonrpc") != "2.0" or
            type(request.get("id")) not in (str, int) or not isinstance(request.get("method"), str) or
            not isinstance(request.get("params", {}), dict)):
          raise RpcError(-32600, "INVALID_REQUEST", "Invalid JSON-RPC request.", 400)
        identity = request["id"]
        result = service.dispatch(request["method"], request.get("params", {}))
        _send_result(pipe, identity, result)
      except Exception as error:
        if isinstance(error, RpcError):
          number, code, status = error.number, error.code, error.status
        elif isinstance(error, Conflict):
          number, code, status = -32009, "CONFLICT", 409
        elif isinstance(error, (ProjectError, ValueError, TypeError, OSError, KeyError)):
          number, code, status = -32602, "INVALID_INPUT", 400
        else:
          traceback.print_exc(file=sys.stderr)
          number, code, status = -32603, "DOMAIN_ERROR", 500
        pipe.write(_json({"jsonrpc": "2.0", "id": identity, "error": {"code": number, "message": str(error),
                         "data": {"code": code, "status": status}}}) + b"\n")
      pipe.flush()
  finally:
    service.close()


def main():
  # Isolate protocol frames from native libraries and third-party plugins writing to stdout.
  with os.fdopen(os.dup(sys.stdout.fileno()), "wb") as pipe:
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    if sys.argv[1:] == ["--plugins"]:
      pipe.write(_json(describe_plugins()) + b"\n")
    elif len(sys.argv) == 1:
      serve(sys.stdin.buffer, pipe)
    else:
      raise SystemExit("Usage: python -m texsys.studio.sidecar [--plugins]")


if __name__ == "__main__":
  main()
