"""Texsys Language Server (LSP 3.17): unified language front-end + tiered diagnostics."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re
import sys
import threading
import tomllib
from typing import Any
from urllib.parse import quote, unquote, urlparse

from texsys.diagnostics import (
  EngineeringDiagnostic,
  JsonSourceIndex,
  SourceSpan,
  collect_tier1_diagnostics,
  collect_tier2_diagnostics,
  collect_tier3_diagnostics,
  deduplicate_diagnostics,
)
from texsys.formal import VALUE_STATES, _canonical_json, _load_json
from texsys.lsp.transport import JsonRpcTransport
from texsys.project import ProjectError, inspect_project

_DIRECTIONS = ("in", "out", "inout")
_SDL_TOP_KEYS = ("schema_version", "root", "imports", "components")
_SDL_COMPONENT_KEYS = ("ports", "instances", "connections", "behavior", "nets")


@dataclass
class OpenDocument:
  uri: str
  rel_path: str
  language_id: str
  version: int
  text: str


def uri_to_path(uri: str) -> Path | None:
  if not uri:
    return None
  parsed = urlparse(uri)
  if parsed.scheme != "file":
    return None
  raw_path = unquote(parsed.path)
  if sys.platform == "win32" and raw_path.startswith("/") and len(raw_path) > 2 and raw_path[2] == ":":
    raw_path = raw_path[1:]
  return Path(raw_path).resolve()


def path_to_uri(path: Path) -> str:
  resolved = path.expanduser().resolve().as_posix()
  if not resolved.startswith("/"):
    resolved = "/" + resolved
  return "file://" + quote(resolved, safe="/:")


def _apply_content_changes(text: str, changes: list[dict[str, Any]]) -> str:
  for change in changes:
    if not isinstance(change, dict):
      continue
    new_text = str(change.get("text", ""))
    rng = change.get("range")
    if not isinstance(rng, dict):
      text = new_text
      continue
    start = rng.get("start") or {}
    end = rng.get("end") or {}
    lines = text.splitlines(keepends=True)
    sl, sc = int(start.get("line", 0)), int(start.get("character", 0))
    el, ec = int(end.get("line", 0)), int(end.get("character", 0))

    def _offset(line: int, col: int) -> int:
      if line <= 0:
        return min(max(0, col), len(lines[0]) if lines else 0)
      if line >= len(lines):
        return len(text)
      return sum(len(lines[i]) for i in range(line)) + min(max(0, col), len(lines[line]))

    s_off = _offset(sl, sc)
    e_off = _offset(el, ec)
    text = text[:s_off] + new_text + text[e_off:]
  return text


def _is_texsys_file(rel_path: str) -> bool:
  lowered = rel_path.lower()
  if lowered in {"texsys.toml", "texsys.lock"}:
    return True
  return lowered.endswith((".sdl.json", ".placement.json", ".routing.json", ".ir.json", ".intent.json", "/hvac.json")) or lowered == "src/hvac.json"


def _token_at_position(text: str, line: int, character: int) -> tuple[str, tuple[int, int, int, int]] | None:
  """Extract the quoted string or identifier token under (0-based line, character)."""
  lines = text.splitlines()
  if line < 0 or line >= len(lines):
    return None
  row = lines[line]
  if not row:
    return None
  col = min(max(0, character), len(row) - 1)

  # Try quoted JSON string first
  left_quote = row.rfind('"', 0, col + 1)
  if left_quote >= 0:
    right_quote = row.find('"', left_quote + 1)
    if right_quote > left_quote and left_quote <= col <= right_quote:
      return row[left_quote + 1 : right_quote], (line, left_quote + 1, line, right_quote)

  # Fall back to identifier/path token
  ident_chars = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-/@#")
  if row[col] not in ident_chars and col > 0 and row[col - 1] in ident_chars:
    col -= 1
  if row[col] not in ident_chars:
    return None
  s = col
  while s > 0 and row[s - 1] in ident_chars:
    s -= 1
  e = col + 1
  while e < len(row) and row[e] in ident_chars:
    e += 1
  return row[s:e], (line, s, line, e)


def _line_prefix(text: str, line: int, character: int) -> str:
  lines = text.splitlines()
  if line < 0 or line >= len(lines):
    return ""
  return lines[line][: max(0, character)]


class TexsysLanguageServer:
  """LSP 3.17 server providing tiered diagnostics and language intelligence for Texsys projects."""

  def __init__(
    self,
    transport: JsonRpcTransport,
    *,
    root: Path | None = None,
    debounce_seconds: float = 0.12,
    watch_interval_seconds: float = 0.8,
  ) -> None:
    self.transport = transport
    self.root: Path | None = root.expanduser().resolve() if root is not None else None
    self.root_uri: str | None = path_to_uri(self.root).rstrip("/") if self.root is not None else None
    self.debounce_seconds = debounce_seconds
    self.watch_interval_seconds = watch_interval_seconds
    self.open_docs: dict[str, OpenDocument] = {}
    self._tier1: list[EngineeringDiagnostic] = []
    self._tier2: list[EngineeringDiagnostic] = []
    self._tier3: list[EngineeringDiagnostic] = []
    self._published_uris: set[str] = set()
    self._lock = threading.RLock()
    self._debounce_timer: threading.Timer | None = None
    self._stop_event = threading.Event()
    self._watcher_thread: threading.Thread | None = None
    self._last_tier3_sig: tuple[tuple[str, int, int], ...] = ()
    self._shutdown_requested = False

  def _rel_path(self, uri: str) -> str:
    if self.root_uri and uri.startswith(self.root_uri + "/"):
      return unquote(uri[len(self.root_uri) + 1 :])
    path = uri_to_path(uri)
    if path is None:
      return uri
    if self.root is not None:
      try:
        return path.relative_to(self.root).as_posix()
      except ValueError:
        pass
    return path.as_posix()

  def _uri_for_rel(self, rel_path: str) -> str:
    clean = rel_path.replace("\\", "/").lstrip("/")
    if self.root_uri:
      return f"{self.root_uri}/{quote(clean, safe='/')}"
    if self.root is None:
      return clean
    return path_to_uri(self.root / clean)

  def _is_texsys_workspace(self) -> bool:
    return self.root is not None and (self.root / "texsys.toml").is_file()

  def _overrides(self) -> dict[str, str]:
    with self._lock:
      return {doc.rel_path: doc.text for doc in self.open_docs.values()}

  def _tier3_signature(self) -> tuple[tuple[str, int, int], ...]:
    if not self._is_texsys_workspace() or self.root is None:
      return ()
    try:
      project = inspect_project(self.root)
    except ProjectError:
      return ()
    if project is None:
      return ()
    build_root = self.root / project.build
    if not build_root.is_dir():
      return ()
    watched: list[Path] = []
    for name in ("diagnostics.json", "build.json"):
      candidate = build_root / name
      if candidate.is_file():
        watched.append(candidate)
    checks_dir = build_root / "checks"
    if checks_dir.is_dir():
      watched.extend(sorted(p for p in checks_dir.glob("*.json") if p.is_file()))
    eng_dir = build_root / "engineering"
    if eng_dir.is_dir():
      watched.extend(sorted(p for p in eng_dir.rglob("*.json") if p.is_file()))
    pex_dir = build_root / "pex"
    if pex_dir.is_dir():
      watched.extend(sorted(p for p in pex_dir.glob("*.json") if p.is_file()))
    scenarios_dir = build_root / "tests" / "scenarios"
    if scenarios_dir.is_dir():
      watched.extend(sorted(p for p in scenarios_dir.rglob("results.json") if p.is_file()))
    sig: list[tuple[str, int, int]] = []
    for p in watched:
      try:
        st = p.stat()
        sig.append((p.relative_to(self.root).as_posix(), st.st_size, st.st_mtime_ns))
      except OSError:
        continue
    return tuple(sig)

  def _start_tier3_watcher(self) -> None:
    if self.watch_interval_seconds <= 0 or self._watcher_thread is not None:
      return

    def _loop() -> None:
      while not self._stop_event.wait(self.watch_interval_seconds):
        try:
          sig = self._tier3_signature()
          if sig != self._last_tier3_sig:
            self._last_tier3_sig = sig
            self.refresh_tier3()
        except Exception:
          continue

    self._watcher_thread = threading.Thread(target=_loop, name="texsys-lsp-tier3-watch", daemon=True)
    self._watcher_thread.start()

  def stop(self) -> None:
    self._stop_event.set()
    with self._lock:
      if self._debounce_timer is not None:
        self._debounce_timer.cancel()
        self._debounce_timer = None

  def _publish_all_diagnostics(self) -> None:
    if self.root is None:
      return
    with self._lock:
      combined = deduplicate_diagnostics([*self._tier1, *self._tier2, *self._tier3])
      by_uri: dict[str, list[dict[str, Any]]] = {}
      for diag in combined:
        uri = self._uri_for_rel(diag.file)
        by_uri.setdefault(uri, []).append(diag.to_lsp_diagnostic(uri_resolver=self._uri_for_rel))
      all_uris = set(by_uri.keys()) | set(self._published_uris)
      # Keep open texsys documents explicitly refreshed (clearing fixed ones)
      for uri, doc in self.open_docs.items():
        if _is_texsys_file(doc.rel_path):
          all_uris.add(uri)
      self._published_uris = set(by_uri.keys())

    for uri in sorted(all_uris):
      self.transport.send_notification(
        "textDocument/publishDiagnostics",
        {"uri": uri, "diagnostics": by_uri.get(uri, [])},
      )

  def refresh_tier1(self) -> None:
    if not self._is_texsys_workspace() or self.root is None:
      return
    diags = collect_tier1_diagnostics(self.root, overrides=self._overrides())
    with self._lock:
      self._tier1 = diags
    self._publish_all_diagnostics()

  def refresh_tier2(self) -> None:
    if not self._is_texsys_workspace() or self.root is None:
      return
    diags = collect_tier2_diagnostics(self.root)
    with self._lock:
      self._tier2 = diags
    self._publish_all_diagnostics()

  def refresh_tier3(self) -> None:
    if not self._is_texsys_workspace() or self.root is None:
      return
    diags = collect_tier3_diagnostics(self.root)
    with self._lock:
      self._tier3 = diags
      self._last_tier3_sig = self._tier3_signature()
    self._publish_all_diagnostics()

  def refresh_all(self) -> None:
    if not self._is_texsys_workspace() or self.root is None:
      return
    t1 = collect_tier1_diagnostics(self.root, overrides=self._overrides())
    t2 = collect_tier2_diagnostics(self.root)
    t3 = collect_tier3_diagnostics(self.root)
    with self._lock:
      self._tier1 = t1
      self._tier2 = t2
      self._tier3 = t3
      self._last_tier3_sig = self._tier3_signature()
    self._publish_all_diagnostics()

  def _schedule_tier1(self) -> None:
    with self._lock:
      if self._debounce_timer is not None:
        self._debounce_timer.cancel()
      if self.debounce_seconds <= 0:
        self._debounce_timer = None
        run_now = True
      else:
        run_now = False
        timer = threading.Timer(self.debounce_seconds, self.refresh_tier1)
        timer.daemon = True
        self._debounce_timer = timer
        timer.start()
    if run_now:
      self.refresh_tier1()

  # --- LSP Request & Notification Handlers ---

  def handle_message(self, message: dict[str, Any]) -> bool:
    """Process one JSON-RPC message. Returns False when the server should exit."""
    method = message.get("method")
    request_id = message.get("id")
    params = message.get("params") or {}

    if method == "exit":
      self.stop()
      return False

    if request_id is not None:
      try:
        result = self._handle_request(str(method), params)
        self.transport.send_response(request_id, result)
      except Exception as error:
        self.transport.send_error(request_id, -32603, str(error))
      return True

    if method:
      self._handle_notification(str(method), params)
    return True

  def _handle_request(self, method: str, params: dict[str, Any]) -> Any:
    if method == "initialize":
      return self._on_initialize(params)
    if method == "shutdown":
      self._shutdown_requested = True
      self.stop()
      return None
    if method == "textDocument/hover":
      return self._on_hover(params)
    if method == "textDocument/definition":
      return self._on_definition(params)
    if method == "textDocument/completion":
      return self._on_completion(params)
    if method == "textDocument/documentSymbol":
      return self._on_document_symbol(params)
    if method == "textDocument/codeAction":
      return self._on_code_action(params)
    if method == "textDocument/codeLens":
      return self._on_code_lens(params)
    if method == "textDocument/inlayHint":
      return self._on_inlay_hint(params)
    if method == "textDocument/formatting":
      return self._on_formatting(params)
    if method == "workspace/executeCommand":
      return self._on_execute_command(params)
    return None

  def _handle_notification(self, method: str, params: dict[str, Any]) -> None:
    if method == "initialized":
      if self._is_texsys_workspace():
        self.refresh_all()
        self._start_tier3_watcher()
      return
    if method == "textDocument/didOpen":
      td = params.get("textDocument") or {}
      uri = str(td.get("uri", ""))
      if not uri:
        return
      rel = self._rel_path(uri)
      doc = OpenDocument(
        uri=uri,
        rel_path=rel,
        language_id=str(td.get("languageId", "")),
        version=int(td.get("version", 1)),
        text=str(td.get("text", "")),
      )
      with self._lock:
        self.open_docs[uri] = doc
      if _is_texsys_file(rel):
        self.refresh_tier1()
      return
    if method == "textDocument/didChange":
      td = params.get("textDocument") or {}
      uri = str(td.get("uri", ""))
      with self._lock:
        doc = self.open_docs.get(uri)
        if doc is None:
          return
        doc.version = int(td.get("version", doc.version + 1))
        changes = params.get("contentChanges") or []
        doc.text = _apply_content_changes(doc.text, changes)
        is_texsys = _is_texsys_file(doc.rel_path)
      if is_texsys:
        self._schedule_tier1()
      return
    if method == "textDocument/didSave":
      td = params.get("textDocument") or {}
      uri = str(td.get("uri", ""))
      text = params.get("text")
      with self._lock:
        doc = self.open_docs.get(uri)
        if doc is not None and isinstance(text, str):
          doc.text = text
        rel = doc.rel_path if doc is not None else self._rel_path(uri)
      if _is_texsys_file(rel):
        # Cancel any pending debounced Tier 1 and run Tier 1 + Tier 2 immediately on save.
        with self._lock:
          if self._debounce_timer is not None:
            self._debounce_timer.cancel()
            self._debounce_timer = None
        self.refresh_tier1()
        self.refresh_tier2()
        self.refresh_tier3()
      return
    if method == "textDocument/didClose":
      td = params.get("textDocument") or {}
      uri = str(td.get("uri", ""))
      with self._lock:
        doc = self.open_docs.pop(uri, None)
      if doc is not None and _is_texsys_file(doc.rel_path):
        self.refresh_tier1()
      return

  def _on_initialize(self, params: dict[str, Any]) -> dict[str, Any]:
    root_uri = params.get("rootUri")
    if isinstance(root_uri, str) and root_uri:
      self.root_uri = root_uri.rstrip("/")
      if self.root is None:
        self.root = uri_to_path(root_uri)
    elif self.root is None:
      if isinstance(params.get("rootPath"), str) and params["rootPath"]:
        self.root = Path(params["rootPath"]).expanduser().resolve()
        self.root_uri = path_to_uri(self.root).rstrip("/")
      else:
        folders = params.get("workspaceFolders")
        if isinstance(folders, list) and folders and isinstance(folders[0], dict):
          folder_uri = str(folders[0].get("uri", ""))
          if folder_uri:
            self.root_uri = folder_uri.rstrip("/")
            self.root = uri_to_path(folder_uri)
    return {
      "capabilities": {
        "textDocumentSync": {
          "openClose": True,
          "change": 2,  # Incremental
          "save": {"includeText": True},
        },
        "hoverProvider": True,
        "definitionProvider": True,
        "completionProvider": {
          "triggerCharacters": ['"', ".", ":", "/"],
          "resolveProvider": False,
        },
        "documentSymbolProvider": True,
        "codeActionProvider": {
          "codeActionKinds": ["quickfix", "source"],
        },
        "codeLensProvider": {
          "resolveProvider": False,
        },
        "inlayHintProvider": True,
        "documentFormattingProvider": True,
        "executeCommandProvider": {
          "commands": ["texsys.refreshDiagnostics", "texsys.formatDocument", "texsys.listTasks"],
        },
      },
      "serverInfo": {"name": "texsys-lsp", "version": "0.1.1"},
    }

  def _doc_text(self, uri: str) -> tuple[str, str] | None:
    with self._lock:
      doc = self.open_docs.get(uri)
      if doc is not None:
        return doc.rel_path, doc.text
    path = uri_to_path(uri)
    if path is None or not path.is_file():
      return None
    try:
      return self._rel_path(uri), path.read_text(encoding="utf-8")
    except OSError:
      return None

  def _active_diagnostics_for_entity(self, rel_path: str, entity_id: str) -> list[EngineeringDiagnostic]:
    with self._lock:
      all_diags = [*self._tier1, *self._tier2, *self._tier3]
    matched: list[EngineeringDiagnostic] = []
    for diag in all_diags:
      if diag.file != rel_path:
        continue
      if diag.anchor and (
        diag.anchor.entity_id == entity_id
        or (diag.anchor.object_path and entity_id in diag.anchor.object_path)
      ):
        matched.append(diag)
    return matched

  # --- Hover ---

  def _on_hover(self, params: dict[str, Any]) -> dict[str, Any] | None:
    td = params.get("textDocument") or {}
    pos = params.get("position") or {}
    uri = str(td.get("uri", ""))
    loaded = self._doc_text(uri)
    if loaded is None:
      return None
    rel_path, text = loaded
    if not _is_texsys_file(rel_path):
      return None
    hit = _token_at_position(text, int(pos.get("line", 0)), int(pos.get("character", 0)))
    if hit is None:
      return None
    token, (sl, sc, el, ec) = hit
    rng = {"start": {"line": sl, "character": sc}, "end": {"line": el, "character": ec}}

    if rel_path.endswith(".sdl.json"):
      md = self._hover_sdl(rel_path, text, token)
    elif rel_path.endswith(".ir.json"):
      md = self._hover_ir(rel_path, text, token)
    elif rel_path == "texsys.toml":
      md = self._hover_toml(text, token)
    else:
      md = None

    if not md:
      return None
    return {"contents": {"kind": "markdown", "value": md}, "range": rng}

  def _hover_sdl(self, rel_path: str, text: str, token: str) -> str | None:
    try:
      data = json.loads(text)
    except ValueError:
      return None
    if not isinstance(data, dict):
      return None
    components = data.get("components")
    if isinstance(components, dict) and token in components and isinstance(components[token], dict):
      comp = components[token]
      ports = comp.get("ports") or {}
      instances = comp.get("instances") or {}
      connections = comp.get("connections") or []
      lines = [f"### SDL Component `{token}`"]
      if ports:
        port_desc = ", ".join(
          f"`{name}` ({p.get('kind', '?')}/{p.get('direction', '?')})"
          for name, p in ports.items()
          if isinstance(p, dict)
        )
        lines.append(f"- **Ports ({len(ports)})**: {port_desc}")
      if instances:
        lines.append(f"- **Instances ({len(instances)})**: {', '.join(f'`{k}`' for k in instances)}")
      if connections:
        lines.append(f"- **Connections**: {len(connections)}")
      behavior = comp.get("behavior")
      if isinstance(behavior, dict):
        lines.append(f"- **Behavior**: `{behavior.get('reference', '')}` (`{behavior.get('state', '')}`)")
      pex_md = self._pex_hover_summary(comp_type=token, sdl=data)
      if pex_md:
        lines.append("")
        lines.append(pex_md)
      return "\n".join(lines)

    # Check if token is an instance name or endpoint "inst.port"
    inst_name = token.split(".", 1)[0]
    if isinstance(components, dict):
      for comp_name, comp in components.items():
        if not isinstance(comp, dict):
          continue
        instances = comp.get("instances")
        if isinstance(instances, dict) and inst_name in instances and isinstance(instances[inst_name], dict):
          inst = instances[inst_name]
          ctype = inst.get("component", "?")
          md = f"### SDL Instance `{inst_name}` (in `{comp_name}`)\n- **Component**: `{ctype}`"
          pex_md = self._pex_hover_summary(entity_id=f"{comp_name}.{inst_name}", sdl=data)
          if pex_md:
            md += "\n\n" + pex_md
          return md
        ports = comp.get("ports")
        if isinstance(ports, dict) and token in ports and isinstance(ports[token], dict):
          p = ports[token]
          return f"### SDL Port `{token}` (on `{comp_name}`)\n- **Kind**: `{p.get('kind', '?')}`\n- **Direction**: `{p.get('direction', '?')}`"

    if token in VALUE_STATES:
      return f"**SDL Value State**: `{token}`\n\nAllowed states: {', '.join(f'`{s}`' for s in sorted(VALUE_STATES))}"
    return None

  def _pex_hover_summary(
    self,
    *,
    entity_id: str | None = None,
    comp_type: str | None = None,
    sdl: dict[str, Any] | None = None,
  ) -> str | None:
    if self.root is None:
      return None
    from texsys.pex import load_pex_artifacts

    artifacts = load_pex_artifacts(self.root)
    if not artifacts:
      return None

    target_entities: set[str] = set()
    if entity_id:
      target_entities.add(entity_id)
    elif comp_type and isinstance(sdl, dict):
      root_name = str(sdl.get("root", ""))
      root_comp = (sdl.get("components") or {}).get(root_name) or {}
      for iname, idata in (root_comp.get("instances") or {}).items():
        if isinstance(idata, dict) and idata.get("component") == comp_type:
          target_entities.add(f"{root_name}.{iname}")

    if not target_entities:
      return None

    # Load optional latest CAE overlay for simulation peak metrics
    overlay_sch: dict[str, Any] = {}
    try:
      project = inspect_project(self.root)
      if project is not None:
        ov_path = self.root / project.build / "overlay" / "latest.overlay.json"
        if ov_path.is_file():
          ov_data = json.loads(ov_path.read_text(encoding="utf-8"))
          if isinstance(ov_data, dict):
            overlay_sch = ov_data.get("schematic_bindings") or {}
    except (OSError, ValueError, ProjectError):
      pass

    lines: list[str] = []
    for _, payload in artifacts:
      fidelity = payload.get("provenance", {}).get("fidelity", "concept")
      for net in (payload.get("nets") or {}).values():
        if not isinstance(net, dict):
          continue
        eid = str(net.get("entity_id", ""))
        if eid not in target_entities:
          continue
        lines.append(f"**PEX 寄生反注** (`{eid}`, fidelity=`{fidelity}`, LVS=`{net.get('lvs_status')}`):")
        lumped = net.get("lumped") or {}
        budget_by_param = {
          c["parameter"]: c for c in (net.get("budget_checks") or []) if isinstance(c, dict) and c.get("parameter")
        }
        for pname, qty in lumped.items():
          if not isinstance(qty, dict):
            continue
          val = qty.get("value")
          unit = qty.get("unit", "")
          bchk = budget_by_param.get(pname)
          if bchk:
            status_badge = "超限" if bchk.get("status") == "fail" else "满足预算"
            lines.append(
              f"- `{pname}`: **{val} {unit}**（预算上限 {bchk.get('budget_max')} {unit}，{status_badge}）"
            )
          else:
            lines.append(f"- `{pname}`: `{val} {unit}`")
        if eid in overlay_sch and isinstance(overlay_sch[eid], dict):
          vals = overlay_sch[eid].get("values") or {}
          if isinstance(vals.get("temperature_c"), list) and vals["temperature_c"]:
            t_max = max(vals["temperature_c"])
            lines.append(f"- 后仿最高温度: `{t_max:.2f} °C`")
          if isinstance(vals.get("pressure_drop_kpa"), list) and vals["pressure_drop_kpa"]:
            dp_max = max(vals["pressure_drop_kpa"])
            lines.append(f"- 后仿最大压降: `{dp_max:.2f} kPa`")
    return "\n".join(lines) if lines else None

  def _on_inlay_hint(self, params: dict[str, Any]) -> list[dict[str, Any]]:
    """Return inline PEX back-annotation hints next to budgeted parameters in system.sdl.json."""
    if self.root is None:
      return []
    td = params.get("textDocument") or {}
    uri = str(td.get("uri", ""))
    loaded = self._doc_text(uri)
    if loaded is None:
      return []
    rel_path, text = loaded
    if not rel_path.endswith(".sdl.json"):
      return []
    from texsys.pex import load_pex_artifacts

    artifacts = load_pex_artifacts(self.root)
    if not artifacts:
      return []

    try:
      index = JsonSourceIndex(text)
    except Exception:
      return []

    rng = params.get("range") or {}
    start_line = int((rng.get("start") or {}).get("line", 0))
    end_line = int((rng.get("end") or {}).get("line", 10**6))

    hints: list[dict[str, Any]] = []
    seen_positions: set[tuple[int, int]] = set()

    for _, payload in artifacts:
      for net in (payload.get("nets") or {}).values():
        if not isinstance(net, dict):
          continue
        for check in net.get("budget_checks", []):
          if not isinstance(check, dict):
            continue
          ptr = check.get("source_pointer")
          if not isinstance(ptr, str) or not ptr.startswith("/"):
            continue
          span = index.resolve(json_pointer=ptr + "/value") or index.resolve(json_pointer=ptr)
          if span is None:
            continue
          lsp_line = max(0, span.end_line - 1)
          lsp_char = max(0, span.end_column - 1)
          if lsp_line < start_line or lsp_line > end_line:
            continue
          if (lsp_line, lsp_char) in seen_positions:
            continue
          seen_positions.add((lsp_line, lsp_char))
          actual = check.get("actual")
          unit = check.get("unit", "")
          ratio = check.get("budget_ratio_pct")
          failed = check.get("status") == "fail"
          status_txt = " 超限" if failed else ""
          ratio_txt = f", {ratio:.0f}%" if isinstance(ratio, (int, float)) else ""
          label = f" /* PEX: {actual} {unit}{ratio_txt}{status_txt} */"
          hints.append(
            {
              "position": {"line": lsp_line, "character": lsp_char},
              "label": label,
              "kind": 2,  # Parameter hint
              "paddingLeft": True,
              "tooltip": (
                f"PEX 提取自 `{net.get('route_ref', '')}`（{net.get('entity_id', '')}）: "
                f"实测 {actual} {unit} vs 预算上限 {check.get('budget_max')} {unit}"
              ),
            }
          )
    return hints

  def _hover_ir(self, rel_path: str, text: str, token: str) -> str | None:
    try:
      data = json.loads(text)
    except ValueError:
      return None
    if not isinstance(data, dict):
      return None
    lines: list[str] = []
    for section in ("racks", "aisles", "ac_units", "columns"):
      items = data.get(section)
      if not isinstance(items, list):
        continue
      for item in items:
        if isinstance(item, dict) and item.get("id") == token:
          lines.append(f"### IR Entity `{token}` (`{section}`)")
          for key in ("kind", "row", "power_kw", "cooling_mode", "width_m", "u_height", "rated_power_kw"):
            if key in item:
              lines.append(f"- **{key}**: `{item[key]}`")
          break
    diags = self._active_diagnostics_for_entity(rel_path, token)
    if diags:
      lines.append("\n**Active DRC / Engineering Diagnostics**:")
      for diag in diags[:5]:
        lines.append(f"- `{diag.rule_id}` ({diag.tier}): {diag.message}")
    return "\n".join(lines) if lines else None

  def _hover_toml(self, text: str, token: str) -> str | None:
    try:
      data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
      return None
    deps = data.get("dependencies")
    if isinstance(deps, dict) and token in deps:
      dep = deps[token]
      return f"### Texsys Capability Package `{token}`\n```json\n{json.dumps(dep, ensure_ascii=False, indent=2)}\n```"
    if token in {"source", "assets", "build", "default_targets"}:
      return f"### `texsys.toml` Key `{token}`\nProject configuration field consumed by `texsys check`, `texsys build` and `texsys lsp`."
    return None

  # --- Go to Definition ---

  def _on_definition(self, params: dict[str, Any]) -> dict[str, Any] | None:
    td = params.get("textDocument") or {}
    pos = params.get("position") or {}
    uri = str(td.get("uri", ""))
    loaded = self._doc_text(uri)
    if loaded is None or self.root is None:
      return None
    rel_path, text = loaded
    if not _is_texsys_file(rel_path):
      return None
    hit = _token_at_position(text, int(pos.get("line", 0)), int(pos.get("character", 0)))
    if hit is None:
      return None
    token, _ = hit

    if rel_path.endswith(".sdl.json"):
      return self._definition_sdl(uri, rel_path, text, token)
    if rel_path.endswith(".placement.json") and "#" in token:
      file_part, comp_name = token.split("#", 1)
      try:
        project = inspect_project(self.root)
      except ProjectError:
        project = None
      src_prefix = project.source if project else "src"
      target = self.root / src_prefix / file_part
      if target.is_file():
        target_text = target.read_text(encoding="utf-8")
        span = JsonSourceIndex(target_text).resolve(object_path=f"components.{comp_name}")
        return {
          "uri": path_to_uri(target),
          "range": (span or SourceSpan(1, 1, 1, 2)).to_lsp_range(),
        }
    return None

  def _definition_sdl(self, uri: str, rel_path: str, text: str, token: str) -> dict[str, Any] | None:
    try:
      data = json.loads(text)
    except ValueError:
      return None
    if not isinstance(data, dict):
      return None
    idx = JsonSourceIndex(text)
    components = data.get("components")
    imports = data.get("imports")

    # 1. Local component reference
    if isinstance(components, dict) and token in components:
      span = idx.resolve(object_path=f"components.{token}")
      if span:
        return {"uri": uri, "range": span.to_lsp_range()}

    # 2. Imported alias or direct .sdl.json import path
    if isinstance(imports, dict) and self.root is not None:
      target_rel = imports.get(token) if token in imports else (token if token.endswith(".sdl.json") else None)
      if isinstance(target_rel, str) and not target_rel.startswith("@"):
        try:
          project = inspect_project(self.root)
        except ProjectError:
          project = None
        src_prefix = project.source if project else "src"
        target_path = self.root / src_prefix / target_rel
        if target_path.is_file():
          return {"uri": path_to_uri(target_path), "range": SourceSpan(1, 1, 1, 2).to_lsp_range()}

    # 3. Connection endpoint "instance.port" -> jump to instance definition
    if "." in token and isinstance(components, dict):
      inst_name, _port_name = token.split(".", 1)
      for comp_name, comp in components.items():
        if isinstance(comp, dict) and isinstance(comp.get("instances"), dict) and inst_name in comp["instances"]:
          span = idx.resolve(object_path=f"components.{comp_name}.instances.{inst_name}")
          if span:
            return {"uri": uri, "range": span.to_lsp_range()}
    return None

  # --- Completion ---

  def _on_completion(self, params: dict[str, Any]) -> dict[str, Any] | None:
    td = params.get("textDocument") or {}
    pos = params.get("position") or {}
    uri = str(td.get("uri", ""))
    loaded = self._doc_text(uri)
    if loaded is None:
      return None
    rel_path, text = loaded
    if not rel_path.endswith(".sdl.json"):
      return None

    prefix = _line_prefix(text, int(pos.get("line", 0)), int(pos.get("character", 0)))
    items: list[dict[str, Any]] = []
    try:
      data = json.loads(text)
    except ValueError:
      data = {}

    if re.search(r'"direction"\s*:\s*"[^"]*$', prefix):
      for direction in _DIRECTIONS:
        items.append({"label": direction, "kind": 12, "detail": "SDL port direction"})
    elif re.search(r'"state"\s*:\s*"[^"]*$', prefix):
      for state in sorted(VALUE_STATES):
        items.append({"label": state, "kind": 12, "detail": "SDL value state"})
    elif re.search(r'"component"\s*:\s*"[^"]*$', prefix) and isinstance(data, dict):
      for name in sorted((data.get("components") or {}).keys()):
        items.append({"label": name, "kind": 7, "detail": "Local SDL component"})
      for alias in sorted((data.get("imports") or {}).keys()):
        items.append({"label": alias, "kind": 9, "detail": "Imported SDL component alias"})
    else:
      for key in (*_SDL_TOP_KEYS, *_SDL_COMPONENT_KEYS):
        items.append({"label": key, "kind": 10, "detail": "SDL schema field"})
    return {"isIncomplete": False, "items": items}

  # --- Document Symbols ---

  def _on_document_symbol(self, params: dict[str, Any]) -> list[dict[str, Any]]:
    td = params.get("textDocument") or {}
    uri = str(td.get("uri", ""))
    loaded = self._doc_text(uri)
    if loaded is None:
      return []
    rel_path, text = loaded
    if not _is_texsys_file(rel_path) or not rel_path.endswith(".json"):
      return []
    try:
      data = json.loads(text)
    except ValueError:
      return []
    if not isinstance(data, dict):
      return []
    idx = JsonSourceIndex(text)
    symbols: list[dict[str, Any]] = []

    if rel_path.endswith(".sdl.json"):
      components = data.get("components")
      if isinstance(components, dict):
        for comp_name, comp in components.items():
          span = idx.resolve(object_path=f"components.{comp_name}", prefer_key=False) or SourceSpan(1, 1, 1, 2)
          sel = idx.resolve(object_path=f"components.{comp_name}", prefer_key=True) or span
          children: list[dict[str, Any]] = []
          if isinstance(comp, dict):
            for pname in (comp.get("ports") or {}):
              pspan = idx.resolve(object_path=f"components.{comp_name}.ports.{pname}") or span
              children.append({
                "name": f"port:{pname}",
                "kind": 7,
                "range": pspan.to_lsp_range(),
                "selectionRange": pspan.to_lsp_range(),
              })
            for iname in (comp.get("instances") or {}):
              ispan = idx.resolve(object_path=f"components.{comp_name}.instances.{iname}") or span
              children.append({
                "name": f"instance:{iname}",
                "kind": 13,
                "range": ispan.to_lsp_range(),
                "selectionRange": ispan.to_lsp_range(),
              })
          symbols.append({
            "name": comp_name,
            "kind": 5,  # Class
            "range": span.to_lsp_range(),
            "selectionRange": sel.to_lsp_range(),
            "children": children,
          })
    elif rel_path.endswith(".ir.json"):
      for section in ("project", "racks", "aisles", "columns", "ac_units"):
        if section not in data:
          continue
        span = idx.resolve(object_path=section) or SourceSpan(1, 1, 1, 2)
        val = data[section]
        detail = f"{len(val)} items" if isinstance(val, list) else ""
        symbols.append({
          "name": section,
          "detail": detail,
          "kind": 2,  # Module
          "range": span.to_lsp_range(),
          "selectionRange": span.to_lsp_range(),
        })
    elif rel_path.endswith(".placement.json"):
      for section in ("spaces", "placements"):
        if section not in data:
          continue
        span = idx.resolve(object_path=section) or SourceSpan(1, 1, 1, 2)
        symbols.append({
          "name": section,
          "kind": 2,
          "range": span.to_lsp_range(),
          "selectionRange": span.to_lsp_range(),
        })
    return symbols

  # --- Code Actions ---

  def _on_code_action(self, params: dict[str, Any]) -> list[dict[str, Any]]:
    td = params.get("textDocument") or {}
    uri = str(td.get("uri", ""))
    loaded = self._doc_text(uri)
    if loaded is None:
      return []
    rel_path, text = loaded
    if not _is_texsys_file(rel_path):
      return []

    context = params.get("context") or {}
    diags = context.get("diagnostics") or []
    actions: list[dict[str, Any]] = []

    for diag in diags:
      if not isinstance(diag, dict):
        continue
      code = str(diag.get("code", ""))
      data = diag.get("data") if isinstance(diag.get("data"), dict) else {}
      if code == "F001" and rel_path.endswith(".json"):
        edits = self._canonical_format_edits(text)
        if edits:
          actions.append({
            "title": "Texsys: 应用规范 JSON 格式化 (texsys format)",
            "kind": "quickfix",
            "isPreferred": True,
            "diagnostics": [diag],
            "edit": {"changes": {uri: edits}},
          })
      suggested_fix = data.get("suggested_fix")
      if isinstance(suggested_fix, str) and suggested_fix.strip() and code != "F001":
        actions.append({
          "title": f"Texsys ({code}): {suggested_fix.strip()}",
          "kind": "quickfix",
          "diagnostics": [diag],
          "command": {
            "title": "Refresh Texsys Diagnostics",
            "command": "texsys.refreshDiagnostics",
          },
        })
    return actions

  # --- Formatting ---

  def _canonical_format_edits(self, text: str) -> list[dict[str, Any]]:
    try:
      formatted = _canonical_json(_load_json(text))
    except ValueError:
      return []
    if formatted == text:
      return []
    lines = text.splitlines(keepends=True)
    end_line = len(lines)
    return [{
      "range": {
        "start": {"line": 0, "character": 0},
        "end": {"line": end_line, "character": 0},
      },
      "newText": formatted,
    }]

  def _on_formatting(self, params: dict[str, Any]) -> list[dict[str, Any]]:
    td = params.get("textDocument") or {}
    uri = str(td.get("uri", ""))
    loaded = self._doc_text(uri)
    if loaded is None:
      return []
    rel_path, text = loaded
    if not (rel_path.endswith(".sdl.json") or rel_path.endswith(".placement.json")):
      return []
    return self._canonical_format_edits(text)

  # --- CodeLens ---

  def _on_code_lens(self, params: dict[str, Any]) -> list[dict[str, Any]]:
    td = params.get("textDocument") or {}
    uri = str(td.get("uri", ""))
    loaded = self._doc_text(uri)
    if loaded is None:
      return []
    rel_path, text = loaded
    lowered = rel_path.lower()
    top_range = {"start": {"line": 0, "character": 0}, "end": {"line": 0, "character": 1}}
    lenses: list[dict[str, Any]] = []

    if lowered == "texsys.toml":
      lenses.append({
        "range": top_range,
        "command": {"title": "▶ Texsys: Formal Check", "command": "texsys.runTask", "arguments": ["auto:verify:check"]},
      })
      lenses.append({
        "range": top_range,
        "command": {"title": "▶ Texsys: Full Build", "command": "texsys.runTask", "arguments": ["auto:verify:build"]},
      })
      lenses.append({
        "range": top_range,
        "command": {"title": "↻ Refresh Diagnostics", "command": "texsys.refreshDiagnostics"},
      })
    elif lowered.endswith(".sdl.json"):
      root_range = top_range
      try:
        data = json.loads(text)
        if isinstance(data, dict) and isinstance(data.get("root"), str):
          idx = JsonSourceIndex(text)
          span = idx.resolve(object_path=f"components.{data['root']}", prefer_key=True)
          if span is not None:
            root_range = span.to_lsp_range()
      except ValueError:
        pass
      lenses.append({
        "range": root_range,
        "command": {"title": "▶ Texsys: Formal Check", "command": "texsys.runTask", "arguments": ["auto:verify:check"]},
      })
      lenses.append({
        "range": root_range,
        "command": {"title": "▶ Texsys: Full Build", "command": "texsys.runTask", "arguments": ["auto:verify:build"]},
      })
    elif lowered.endswith(".routing.json") or lowered.endswith("/routing.json") or lowered == "routing.json":
      lenses.append({
        "range": top_range,
        "command": {"title": "▶ Texsys: PEX Extract + 3D CAE Scene", "command": "texsys.runTask", "arguments": ["auto:pex:extract"]},
      })
    elif lowered.endswith(".intent.json"):
      lenses.append({
        "range": top_range,
        "command": {
          "title": "▶ Texsys: SysDA Dual-Loop Synthesis",
          "command": "texsys.runTask",
          "arguments": [f"auto:sysda:{rel_path}"],
        },
      })
    return lenses

  # --- Execute Command ---

  def _on_execute_command(self, params: dict[str, Any]) -> Any:
    command = params.get("command")
    if command == "texsys.refreshDiagnostics":
      self.refresh_all()
      return {"ok": True}
    if command == "texsys.listTasks":
      if self.root is None:
        return {"tasks": []}
      from texsys.runner import RUNNER_SCHEMA_VERSION, discover_project_tasks

      tasks = discover_project_tasks(self.root)
      return {
        "schema_version": RUNNER_SCHEMA_VERSION,
        "count": len(tasks),
        "tasks": [task.as_dict() for task in tasks],
      }
    return None

  def serve_forever(self) -> int:
    try:
      while True:
        message = self.transport.read_message()
        if message is None:
          break
        if not self.handle_message(message):
          break
    finally:
      self.stop()
    return 0 if self._shutdown_requested else 0


def run_stdio_server(root: Path | None = None) -> int:
  transport = JsonRpcTransport(sys.stdin.buffer, sys.stdout.buffer)
  server = TexsysLanguageServer(transport, root=root)
  return server.serve_forever()
