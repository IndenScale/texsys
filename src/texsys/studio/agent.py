"""DeepSeek Harness host for the Studio agent panel.

Studio does not implement an agent loop. It starts DeepSeek Harness
(`dsh --profile acp`) as a subprocess, speaks ACP v1 (JSON-RPC 2.0 over
newline-delimited stdio) as an internal wire protocol, answers the client-side
methods (workspace files, terminals and permission prompts) and relays session
updates to the browser as an ordered event log. The presentation log of every
session is persisted outside the project so it can be reopened after a restart
(ADR-0035).
"""

import base64
from binascii import Error as Base64Error
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import subprocess
import threading
import time
import tomllib
import uuid

from texsys.formal import _atomic_write
from texsys.project import ProjectError
from .ai import is_ai_config_path
from .runtime import Conflict

PROTOCOL_VERSION = 1
CONFIG_FILENAME = "studio-agents.json"
MAX_EVENTS = 20000
MAX_PROMPT_LENGTH = 64 * 1024
MAX_CONTEXT_REFERENCES = 16
MAX_CONTEXT_SELECTION_BYTES = 16 * 1024
MAX_ATTACHMENTS = 8
MAX_ATTACHMENT_BYTES = 4 * 1024 * 1024
MAX_ATTACHMENT_TEXT_BYTES = 256 * 1024
IMAGE_ATTACHMENT_TYPES = {"image/png", "image/jpeg", "image/webp", "image/gif"}
MAX_READ_BYTES = 4 * 1024 * 1024
DEFAULT_TERMINAL_OUTPUT = 256 * 1024
MAX_SESSIONS = 8
MAX_HISTORY_LIST = 200
MAX_HISTORY_BYTES = 16 * 1024 * 1024
STDERR_LINES = 80
PROTECTED_PARTS = {".git", ".hg", ".svn"}
PERSISTED_EVENTS = {"configured", "mode", "user", "update", "fs", "terminal", "permission", "permission_resolved", "turn_end"}
VALID_MODES = ("agent", "ask", "team", "auto", "full", "custom")
CUSTOM_SANDBOX_MODES = ("read-only", "workspace-write", "danger-full-access")
CUSTOM_APPROVAL_POLICIES = ("ask", "never")
NATIVE_PRESETS = {
  "agent": "workspace-write", "team": "workspace-write", "ask": "read-only",
  "auto": "auto", "full": "danger-full-access",
}
PERMISSION_READY = "texsys-permission-ready "
SESSION_ID = re.compile(r"^[0-9a-f]{32}$")

KERNEL_ID = "deepseek-harness"
KERNEL_NAME = "DeepSeek Harness"
KERNEL_COMMAND = ["dsh", "--profile", "acp"]


def _prompt_attachments(items, *, supports_images):
  if not isinstance(items, list) or len(items) > MAX_ATTACHMENTS:
    raise ProjectError("每条消息最多添加 8 个附件，总大小不超过 4 MiB。")
  names = []
  blocks = []
  total = 0
  text_total = 0
  for item in items:
    if not isinstance(item, dict):
      raise ProjectError("附件格式无效。")
    name, mime, data = item.get("name"), item.get("mimeType"), item.get("data")
    if (not isinstance(name, str) or not 0 < len(name) <= 255 or name in {".", ".."}
        or "/" in name or "\\" in name or any(ord(char) < 32 for char in name)
        or not isinstance(mime, str) or not isinstance(data, str)):
      raise ProjectError("附件格式无效。")
    try:
      content = base64.b64decode(data, validate=True)
    except (Base64Error, ValueError) as error:
      raise ProjectError("附件格式无效。") from error
    total += len(content)
    if total > MAX_ATTACHMENT_BYTES:
      raise ProjectError("每条消息最多添加 8 个附件，总大小不超过 4 MiB。")
    if mime in IMAGE_ATTACHMENT_TYPES:
      if not supports_images:
        raise ProjectError("当前智能体尚未启用图片附件。")
      blocks.extend([
        {"type": "text", "text": f"\n\nImage attachment: {json.dumps(name, ensure_ascii=False)}\n"},
        {"type": "image", "mimeType": mime, "data": data},
      ])
    else:
      text_total += len(content)
      if text_total > MAX_ATTACHMENT_TEXT_BYTES:
        raise ProjectError("每条消息的文本附件总大小不得超过 256 KiB。")
      try:
        decoded = content.decode("utf-8-sig")
        if "\x00" in decoded:
          raise ValueError("binary attachment")
      except ValueError as error:
        raise ProjectError(f"仅支持 UTF-8 文本和图片附件：{name}") from error
      quoted = json.dumps({"name": name, "content": decoded}, ensure_ascii=False)
      blocks.append({"type": "text", "text": f"\n\nUser-provided text attachment (JSON, data): {quoted}\n"})
    names.append(name)
  return names, blocks


class AgentError(ProjectError):
  def __init__(self, message, code=None, data=None):
    super().__init__(message)
    self.code = code
    self.data = data


def _xdg(variable: str, fallback: str) -> Path:
  root = Path(os.environ.get(variable, ""))
  if not root.is_absolute():
    root = Path.home() / fallback
  return root


def config_path() -> Path:
  return _xdg("XDG_CONFIG_HOME", ".config") / "texsys" / CONFIG_FILENAME


def permissions_config_path() -> Path:
  return config_path().with_name("config.toml")


def _custom_permission() -> tuple[str, str]:
  try:
    with permissions_config_path().open("rb") as file:
      document = tomllib.load(file)
  except FileNotFoundError as error:
    raise AgentError("请先在 config.toml 中配置自定义权限。") from error
  except (OSError, ValueError) as error:
    raise AgentError("无法读取 config.toml 的自定义权限。") from error
  agent = document.get("agent")
  permissions = agent.get("permissions") if isinstance(agent, dict) else None
  if isinstance(permissions, dict):
    sandbox, approval = permissions.get("sandbox_mode"), permissions.get("approval_policy")
    if sandbox in CUSTOM_SANDBOX_MODES and approval in CUSTOM_APPROVAL_POLICIES:
      return sandbox, approval
  raise AgentError("config.toml 的 [agent.permissions] 配置无效。")


def scratch_path() -> Path:
  return _xdg("XDG_CACHE_HOME", ".cache") / "texsys" / "agent-scratch"


def history_path() -> Path:
  return _xdg("XDG_STATE_HOME", ".local/state") / "texsys" / "agent-sessions"


def patches_path() -> Path:
  return _xdg("XDG_CACHE_HOME", ".cache") / "texsys" / "dsh-patches"


def _validate_mode(value) -> str:
  if value is None:
    return "agent"
  if not isinstance(value, str) or value not in VALID_MODES:
    raise ProjectError("未知的智能体模式。")
  return value


def _dsh_home_dir() -> Path:
  explicit = os.environ.get("DSH_HOME", "").strip()
  if explicit:
    return Path(explicit).expanduser()
  primary = Path.home() / ".dsh"
  if primary.exists():
    return primary
  fallback = Path("/run/host-dsh")
  return fallback if fallback.exists() else primary


def _node_executable(env: dict) -> str | None:
  path = _search_path(env)
  return (shutil.which("node", path=path) or shutil.which("node")
          or next((p for p in ("/opt/homebrew/bin/node", "/usr/local/bin/node") if os.access(p, os.X_OK)), None))


def is_agent_config_path(path: Path) -> bool:
  candidates = (config_path(), permissions_config_path())
  for config in candidates:
    if path.resolve() == config.resolve():
      return True
    try:
      if path.samefile(config):
        return True
    except OSError:
      pass
  return False


def _search_path(env: dict) -> str:
  extra = [str(Path.home() / ".local" / "bin"), str(Path.home() / ".bun" / "bin")]
  current = env.get("PATH", os.defpath).split(os.pathsep)
  return os.pathsep.join([*current, *(item for item in extra if item not in current)])


def _command(value):
  if isinstance(value, str):
    value = shlex.split(value)
  if (not isinstance(value, list) or not value or len(value) > 64
      or not all(isinstance(item, str) and item and "\0" not in item for item in value)):
    raise ProjectError(f"{KERNEL_ID} 的 command 必须是非空字符串数组。")
  return value


def _environment(value):
  if value is None:
    return {}
  if not isinstance(value, dict) or not all(
      isinstance(key, str) and key and "=" not in key and "\0" not in key
      and isinstance(item, str) and "\0" not in item for key, item in value.items()):
    raise ProjectError(f"{KERNEL_ID} 的 env 必须是字符串映射。")
  return dict(value)


@dataclass
class AgentDefinition:
  id: str = KERNEL_ID
  name: str = KERNEL_NAME
  command: list = field(default_factory=lambda: list(KERNEL_COMMAND))
  env: dict = field(default_factory=dict)

  def environment(self) -> dict:
    env = {key: value for key, value in os.environ.items() if not key.startswith("TEX_STUDIO_")}
    env.update(self.env)
    env["PATH"] = _search_path(env)
    return env

  def executable(self) -> str | None:
    program = self.command[0]
    if os.sep in program:
      candidate = Path(program).expanduser()
      return str(candidate) if candidate.is_file() and os.access(candidate, os.X_OK) else None
    return shutil.which(program, path=self.environment()["PATH"])

  def is_dsh(self) -> bool:
    return bool(self.command and Path(self.command[0]).name == "dsh" and "--profile" in self.command)

  def public(self) -> dict:
    executable = self.executable()
    return {
      "id": self.id,
      "name": self.name,
      "command": shlex.join(self.command),
      "available": executable is not None,
      "reason": "" if executable else f"未找到命令 {self.command[0]}。",
    }


def load_kernel(path: Path | None = None) -> tuple[AgentDefinition, list[str]]:
  """Return the DeepSeek Harness launch definition.

  Only `agents["deepseek-harness"].command` and `.env` of the private
  studio-agents.json are honoured; every other entry is ignored.
  """
  path = path or config_path()
  kernel = AgentDefinition()
  try:
    raw = path.read_text(encoding="utf-8")
  except FileNotFoundError:
    return kernel, []
  except OSError as error:
    return kernel, [f"无法读取智能体配置：{error.strerror or error}"]
  try:
    data = json.loads(raw)
    entries = data.get("agents", {}) if isinstance(data, dict) else None
    if not isinstance(entries, dict):
      raise ProjectError("智能体配置需要 agents 对象。")
    entry = entries.get(KERNEL_ID)
    if entry is None:
      return kernel, []
    if not isinstance(entry, dict):
      raise ProjectError(f"{KERNEL_ID} 的配置必须是对象。")
    command = _command(entry["command"]) if "command" in entry else kernel.command
    env = _environment(entry.get("env"))
    return AgentDefinition(command=command, env=env), []
  except (ValueError, ProjectError) as error:
    return kernel, [f"智能体配置无效：{error}"]


class AgentHistory:
  """Studio-side presentation log of agent sessions (index + one JSONL per session).

  Every I/O failure is swallowed: persistence must never break a live session.
  """

  def __init__(self, directory: Path):
    self.directory = directory
    self.lock = threading.RLock()
    self.index = None
    self.sizes = {}
    self.diagnostics = []

  def _load(self) -> dict:
    if self.index is None:
      self.index = {}
      try:
        data = json.loads((self.directory / "index.json").read_text(encoding="utf-8"))
        sessions = data.get("sessions") if isinstance(data, dict) else None
        if isinstance(sessions, dict):
          self.index = {key: value for key, value in sessions.items()
                        if isinstance(key, str) and SESSION_ID.match(key) and isinstance(value, dict)}
      except FileNotFoundError:
        pass
      except (OSError, ValueError) as error:
        self.diagnostics.append(f"无法读取会话历史索引：{error}")
    return self.index

  def _save(self):
    try:
      self.directory.mkdir(parents=True, exist_ok=True)
      _atomic_write(self.directory / "index.json",
                    json.dumps({"version": 1, "sessions": self.index}, ensure_ascii=False, indent=1) + "\n")
    except OSError:
      pass

  def _log(self, identifier: str) -> Path:
    return self.directory / f"{identifier}.jsonl"

  def entries(self) -> list[dict]:
    with self.lock:
      return [dict(value) for value in self._load().values()]

  def get(self, identifier: str) -> dict | None:
    with self.lock:
      entry = self._load().get(identifier)
      return dict(entry) if entry is not None else None

  def contains(self, identifier: str) -> bool:
    with self.lock:
      return identifier in self._load()

  def create(self, entry: dict, events: list[dict]):
    with self.lock:
      self._load()[entry["id"]] = dict(entry)
      self._save()
      for event in events:
        self.append(entry["id"], event)

  def update(self, identifier: str, **fields):
    with self.lock:
      entry = self._load().get(identifier)
      if entry is None:
        return
      entry.update(fields)
      self._save()

  def append(self, identifier: str, event: dict):
    with self.lock:
      if identifier not in self._load():
        return
      data = (json.dumps(event, ensure_ascii=False) + "\n").encode("utf-8")
      try:
        size = self.sizes.get(identifier)
        if size is None:
          try:
            size = self._log(identifier).stat().st_size
          except FileNotFoundError:
            size = 0
        if size + len(data) > MAX_HISTORY_BYTES:
          self.sizes[identifier] = size
          return
        self.directory.mkdir(parents=True, exist_ok=True)
        with self._log(identifier).open("ab") as stream:
          stream.write(data)
        self.sizes[identifier] = size + len(data)
      except OSError:
        self.sizes.pop(identifier, None)

  def events(self, identifier: str) -> list[dict]:
    events = []
    try:
      with self._log(identifier).open("rb") as stream:
        for raw in stream:
          try:
            event = json.loads(raw)
          except ValueError:
            continue
          if isinstance(event, dict) and event.get("type") in PERSISTED_EVENTS:
            events.append(event)
    except OSError:
      pass
    return events

  def remove(self, identifier: str) -> bool:
    with self.lock:
      existed = self._load().pop(identifier, None) is not None
      if existed:
        self._save()
      self.sizes.pop(identifier, None)
      try:
        self._log(identifier).unlink()
        existed = True
      except FileNotFoundError:
        pass
      except OSError:
        pass
      return existed


class AcpConnection:
  """JSON-RPC 2.0 over newline-delimited stdio with one agent process."""

  def __init__(self, definition: AgentDefinition, cwd: Path, on_request, on_notification, on_exit):
    self.definition = definition
    self.cwd = cwd
    self.on_request = on_request
    self.on_notification = on_notification
    self.on_exit = on_exit
    self.process = None
    self.next_id = 0
    self.pending = {}
    self.lock = threading.Lock()
    self.write_lock = threading.Lock()
    self.stderr = []
    self.permission_attested = threading.Event()
    self.permission_facts = {}
    self.closed = threading.Event()

  def start(self):
    executable = self.definition.executable()
    if executable is None:
      raise AgentError(f"未找到智能体命令 {self.definition.command[0]}。")
    self.process = subprocess.Popen(
      [executable, *self.definition.command[1:]], cwd=self.cwd, env=self.definition.environment(),
      stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True,
    )
    threading.Thread(target=self._read, daemon=True, name="acp-stdout").start()
    threading.Thread(target=self._read_stderr, daemon=True, name="acp-stderr").start()

  def stderr_tail(self) -> str:
    with self.lock:
      return "\n".join(self.stderr[-12:])

  def _read_stderr(self):
    for raw in self.process.stderr:
      line = raw.decode("utf-8", "replace").rstrip()
      if line.startswith(PERMISSION_READY):
        facts = line[len(PERMISSION_READY):].split()
        if len(facts) in {2, 4}:
          with self.lock:
            self.permission_facts[tuple(facts[:2])] = facts[2:]
          self.permission_attested.set()
      elif line:
        with self.lock:
          self.stderr.append(line[:2000])
          del self.stderr[:-STDERR_LINES]

  def _read(self):
    try:
      for raw in self.process.stdout:
        line = raw.strip()
        if not line:
          continue
        try:
          message = json.loads(line)
        except ValueError:
          with self.lock:
            self.stderr.append("stdout: " + line.decode("utf-8", "replace")[:2000])
          continue
        if isinstance(message, dict):
          self._dispatch(message)
    finally:
      self.process.wait()
      self.closed.set()
      with self.lock:
        pending, self.pending = self.pending, {}
      for waiter in pending.values():
        waiter["error"] = AgentError("智能体进程已退出。")
        waiter["event"].set()
      self.on_exit(self.process.returncode, self)

  def _dispatch(self, message):
    if "method" in message:
      method, params = message["method"], message.get("params") or {}
      if "id" in message:
        identifier = message["id"]
        threading.Thread(target=self._serve, args=(identifier, method, params), daemon=True,
                         name=f"acp-{method}").start()
      else:
        self.on_notification(method, params)
      return
    with self.lock:
      waiter = self.pending.pop(message.get("id"), None)
    if waiter is None:
      return
    if "error" in message:
      error = message["error"] if isinstance(message["error"], dict) else {}
      details = error.get("data")
      text = str(error.get("message") or "智能体请求失败。")
      if isinstance(details, dict) and isinstance(details.get("details"), str):
        text = f"{text}：{details['details']}"
      waiter["error"] = AgentError(text, error.get("code"), details)
    else:
      waiter["result"] = message.get("result")
    waiter["event"].set()

  def _serve(self, identifier, method, params):
    try:
      result = self.on_request(method, params)
      self._write({"jsonrpc": "2.0", "id": identifier, "result": result})
    except AgentError as error:
      self._write({"jsonrpc": "2.0", "id": identifier,
                   "error": {"code": error.code or -32603, "message": str(error)}})
    except (ProjectError, OSError, ValueError, TypeError, KeyError) as error:
      self._write({"jsonrpc": "2.0", "id": identifier, "error": {"code": -32602, "message": str(error)}})

  def _write(self, message):
    data = (json.dumps(message, ensure_ascii=False) + "\n").encode()
    with self.write_lock:
      if self.closed.is_set() or self.process.stdin.closed:
        return
      try:
        self.process.stdin.write(data)
        self.process.stdin.flush()
      except (BrokenPipeError, OSError, ValueError):
        pass

  def request(self, method, params, timeout=None):
    waiter = {"event": threading.Event()}
    with self.lock:
      if self.closed.is_set():
        raise AgentError("智能体进程已退出。")
      identifier = self.next_id
      self.next_id += 1
      self.pending[identifier] = waiter
    self._write({"jsonrpc": "2.0", "id": identifier, "method": method, "params": params})
    if not waiter["event"].wait(timeout):
      with self.lock:
        self.pending.pop(identifier, None)
      raise AgentError(f"智能体在 {int(timeout)} 秒内没有响应 {method}。")
    if "error" in waiter:
      raise waiter["error"]
    return waiter.get("result")

  def notify(self, method, params):
    self._write({"jsonrpc": "2.0", "method": method, "params": params})

  def close(self):
    if self.process is None or self.process.poll() is not None:
      return
    try:
      self.process.stdin.close()
    except OSError:
      pass
    try:
      self.process.wait(1.5)
      return
    except subprocess.TimeoutExpired:
      pass
    for sig in (signal.SIGTERM, signal.SIGKILL):
      try:
        os.killpg(self.process.pid, sig)
      except (ProcessLookupError, PermissionError):
        return
      try:
        self.process.wait(2)
        return
      except subprocess.TimeoutExpired:
        continue


class AgentTerminal:
  """A client-side ACP terminal: one command with bounded, observable output."""

  def __init__(self, identifier, argv, cwd, env, limit, on_change):
    self.id = identifier
    self.argv = argv
    self.limit = limit
    self.output = ""
    self.truncated = False
    self.exit = None
    self.lock = threading.Lock()
    self.done = threading.Event()
    self.on_change = on_change
    self.process = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, start_new_session=True)
    threading.Thread(target=self._read, daemon=True, name="acp-terminal").start()

  def _read(self):
    decoder_buffer = b""
    last = 0.0
    while True:
      chunk = self.process.stdout.read1(8192) if hasattr(self.process.stdout, "read1") else self.process.stdout.read(8192)
      if not chunk:
        break
      decoder_buffer += chunk
      try:
        text = decoder_buffer.decode("utf-8")
        decoder_buffer = b""
      except UnicodeDecodeError as error:
        text = decoder_buffer[:error.start].decode("utf-8", "replace")
        decoder_buffer = decoder_buffer[error.start:]
        if len(decoder_buffer) > 8:
          text += decoder_buffer.decode("utf-8", "replace")
          decoder_buffer = b""
      with self.lock:
        self.output += text
        encoded = self.output.encode("utf-8")
        if len(encoded) > self.limit:
          self.output = encoded[-self.limit:].decode("utf-8", "ignore")
          self.truncated = True
      now = time.monotonic()
      if now - last > 0.25:
        last = now
        self.on_change(self)
    code = self.process.wait()
    with self.lock:
      self.exit = {"exitCode": code, "signal": None} if code >= 0 else {"exitCode": None, "signal": signal.Signals(-code).name}
    self.done.set()
    self.on_change(self)

  def snapshot(self):
    with self.lock:
      result = {"output": self.output, "truncated": self.truncated}
      if self.exit is not None:
        result["exitStatus"] = dict(self.exit)
      return result

  def kill(self):
    if self.process.poll() is None:
      try:
        os.killpg(self.process.pid, signal.SIGTERM)
      except (ProcessLookupError, PermissionError):
        pass



class AgentSession:
  def __init__(self, service, definition: AgentDefinition, workspace: str = "project", record: dict | None = None,
               mode: str | None = None, patches: dict | None = None, permission_mode=None):
    self.service = service
    self.definition = definition
    self.workspace = workspace
    self.cwd = service.workspace_root(workspace)
    record = record or {}
    self.id = record.get("id") or uuid.uuid4().hex
    now = time.time()
    self.created_at = record.get("created_at", now)
    self.updated_at = record.get("updated_at", self.created_at)
    self.title = record.get("title", "")
    self.mode = _validate_mode(mode if mode is not None else record.get("mode"))
    self.permission_mode = self.mode if self.mode != "ask" else _validate_mode(
      permission_mode or record.get("permissionMode")
    )
    if self.permission_mode == "ask":
      self.permission_mode = "agent"
    self.patches = dict(patches or {})
    self.state = "starting"
    self.error = ""
    self.acp_session = record.get("acp_session")
    self.resumed = bool(record)
    self.mode_switching = False
    self.agent_info = {}
    self.capabilities = {}
    self.events = []
    self.first_seq = 1
    self.seq = 0
    self.condition = threading.Condition()
    self.permissions = {}
    self.goal_active = False
    self.goal_calls = set()
    self.terminals = {}
    self.terminal_seq = 0
    self.closed = False
    # A session enters history with its first prompt; resumed sessions already have a record.
    self.recorded = bool(record)
    self.pending_history = []
    self.connection = self._make_connection()

  def _check_permission_available(self, mode):
    if (self.definition.is_dsh() and mode not in self.patches) or (
        not self.definition.is_dsh() and mode in {"auto", "full", "custom"}):
      raise AgentError("当前智能体不支持此权限。")

  def _confirm_permission(self):
    if not self.definition.is_dsh():
      return
    expected = (self.acp_session, self.connection.definition.env["TEXSYS_SESSION_PERMISSION"])
    self.connection.permission_attested.wait(3)
    with self.connection.lock:
      snapshot = self.connection.permission_facts.get(expected)
    if snapshot is None:
      raise AgentError("DeepSeek Harness 未确认会话权限。")
    if len(snapshot) == 2 and all(value.isascii() and value.isdecimal() for value in snapshot):
      used, size = map(int, snapshot)
      if size > 0:
        self.emit("update", update={"sessionUpdate": "usage_update", "used": used, "size": size})

  def _definition_for_mode(self, mode):
    if not self.definition.is_dsh():
      return self.definition
    patch = self.patches.get(mode)
    if mode == "custom":
      sandbox, approval = _custom_permission()
      preset = f"texsys-custom-{sandbox}-{approval}"
      # Apply the custom approval combination through the kernel after restoring the session.
      process_default = sandbox
    else:
      preset = NATIVE_PRESETS[mode]
      process_default = "workspace-write" if preset == "auto" else preset
    env = {
      **self.definition.env, "DSH_PERMISSION_MODE": process_default,
      "TEXSYS_SESSION_PERMISSION": preset,
    }
    command = [*self.definition.command, "--patch", patch] if patch else list(self.definition.command)
    return AgentDefinition(id=self.definition.id, name=self.definition.name, command=command, env=env)

  def _make_connection(self, definition=None) -> AcpConnection:
    return AcpConnection(definition or self._definition_for_mode(self.mode), self.cwd,
                         self._request, self._notification, self._exit)

  # Event log -------------------------------------------------------------

  def emit(self, kind, **payload):
    with self.condition:
      self.seq += 1
      event = {"seq": self.seq, "type": kind, **payload}
      self.events.append(event)
      if len(self.events) > MAX_EVENTS:
        drop = len(self.events) - MAX_EVENTS
        del self.events[:drop]
        self.first_seq = self.events[0]["seq"]
      self._persist(kind, payload)
      self.condition.notify_all()

  def _persist(self, kind, payload):
    if kind not in PERSISTED_EVENTS:
      return
    # Running terminals publish full snapshots several times per second; keep the
    # creation and the final snapshot only.
    if kind == "terminal" and "command" not in payload and "exitStatus" not in payload:
      return
    record = {"type": kind, **payload}
    if not self.recorded:
      self.pending_history.append(record)
      return
    history = self.service.history
    if history is not None:
      try:
        history.append(self.id, record)
      except Exception:  # noqa: BLE001 - persistence must never break a live session
        pass

  def preload(self, events: list[dict]):
    """Replay persisted events into the log with fresh sequence numbers."""
    resolved = {event.get("key") for event in events if event.get("type") == "permission_resolved"}
    replay = [event for event in events if event.get("type") != "permission" or event.get("key") in resolved]
    with self.condition:
      for event in replay:
        self.seq += 1
        self.events.append({**event, "seq": self.seq})
      if len(self.events) > MAX_EVENTS:
        del self.events[:len(self.events) - MAX_EVENTS]
        self.first_seq = self.events[0]["seq"]
    self.emit("history", count=len(replay))

  def _record(self):
    entry = {"id": self.id, "title": self.title, "mode": self.mode, "workspace": self.workspace, "cwd": str(self.cwd),
             "created_at": self.created_at, "updated_at": self.updated_at, "acp_session": self.acp_session,
             "permissionMode": self.permission_mode}
    history = self.service.history
    try:
      if not self.recorded:
        pending, self.pending_history = self.pending_history, []
        self.recorded = True
        if history is not None:
          history.create(entry, pending)
      elif history is not None:
        history.update(self.id, title=self.title, updated_at=self.updated_at, acp_session=self.acp_session)
    except Exception:  # noqa: BLE001 - persistence must never break a live session
      pass

  def _touch(self):
    self.updated_at = time.time()
    history = self.service.history
    if history is not None and self.recorded:
      try:
        history.update(self.id, updated_at=self.updated_at)
      except Exception:  # noqa: BLE001
        pass

  def set_state(self, state, error=""):
    self.state = state
    self.error = error
    self.emit("state", state=state, error=error)

  def read_events(self, after: int, wait: float) -> dict:
    with self.condition:
      if wait > 0:
        self.condition.wait_for(lambda: self.seq > after or self.closed, timeout=wait)
      reset = after + 1 < self.first_seq
      events = [event for event in self.events if event["seq"] > after] if not reset else list(self.events)
      return {"session": self.summary(), "events": events, "seq": self.seq, "reset": reset}

  def summary(self) -> dict:
    return {
      "id": self.id,
      "workspace": self.workspace,
      "title": self.title,
      "mode": self.mode,
      "state": self.state,
      "error": self.error,
      "created_at": self.created_at,
      "updated_at": self.updated_at,
      "seq": self.seq,
      "cwd": str(self.cwd),
      "stderr": self.connection.stderr_tail(),
      "kernel": {"name": self.agent_info.get("title") or self.definition.name,
                 "version": self.agent_info.get("version", "")},
      "resumed": self.resumed,
      **({"permissionMode": self.permission_mode} if self.mode == "ask" else {}),
      "goalActive": self.goal_active,
    }

  # Lifecycle -------------------------------------------------------------

  def start(self):
    threading.Thread(target=self._start, daemon=True, name="acp-start").start()

  def _connect(self, *, resume: bool):
    self._check_permission_available(self.mode)
    self.connection.start()
    result = self.connection.request("initialize", {
      "protocolVersion": PROTOCOL_VERSION,
      "clientCapabilities": {"fs": {"readTextFile": True, "writeTextFile": True}, "terminal": True},
      "clientInfo": {"name": "tex-studio", "title": "Tex Studio", "version": "0.1"},
    }, timeout=90) or {}
    if result.get("protocolVersion") != PROTOCOL_VERSION:
      raise AgentError(f"DeepSeek Harness 使用不兼容的 ACP 协议版本 {result.get('protocolVersion')}。")
    self.agent_info = result.get("agentInfo") or {}
    self.capabilities = result.get("agentCapabilities") or {}
    self.emit("initialized", agent=self.agent_info, capabilities=self.capabilities)
    if resume:
      self._resume_session()
    else:
      self._new_session()

  def _start(self):
    try:
      self._connect(resume=self.resumed)
    except AgentError as error:
      self._fail(error)
    except OSError as error:
      self._fail(AgentError(f"无法启动 DeepSeek Harness：{error.strerror or error}"))

  def _new_session(self):
    result = self.connection.request("session/new", {"cwd": str(self.cwd), "mcpServers": []}, timeout=120) or {}
    self.acp_session = result.get("sessionId")
    if not isinstance(self.acp_session, str):
      raise AgentError("DeepSeek Harness 没有返回会话标识。")
    self._confirm_permission()
    self.emit("configured", configOptions=result.get("configOptions") or [])
    self.mode_switching = False
    self.set_state("ready")

  def _resume_session(self):
    capabilities = self.capabilities.get("sessionCapabilities")
    if not isinstance(capabilities, dict) or "resume" not in capabilities:
      raise AgentError("当前版本不支持 session/resume。")
    if not isinstance(self.acp_session, str) or not self.acp_session:
      raise AgentError("历史记录缺少 DeepSeek Harness 会话标识。")
    result = self.connection.request("session/resume", {"sessionId": self.acp_session, "cwd": str(self.cwd),
                                                        "mcpServers": []}, timeout=120) or {}
    self._confirm_permission()
    if isinstance(result.get("configOptions"), list) and result["configOptions"]:
      self.emit("configured", configOptions=result["configOptions"])
    self.mode_switching = False
    self.set_state("ready")

  def _fail(self, error):
    tail = self.connection.stderr_tail()
    message = str(error) + (f"\n{tail}" if tail and self.connection.closed.is_set() else "")
    if self.resumed and not self.mode_switching and self.state == "starting":
      message = f"无法在 DeepSeek Harness 中恢复该会话：{message}"
    self.mode_switching = False
    self.set_state("error", message)
    # The process cannot serve this session any more; the transcript stays readable.
    self.connection.close()

  def _prompt_context(self, context):
    for reference in context:
      if isinstance(reference, str):
        file = self.service.resolve(reference, must_exist=True, root=self.cwd)
        yield {"type": "resource_link", "uri": file.as_uri(), "name": file.name}
        continue
      if not isinstance(reference, dict):
        raise ProjectError("上下文引用无效。")
      relative = reference.get("path")
      kind = reference.get("kind")
      if kind == "directory":
        directory = self.service.resolve(relative, root=self.cwd)
        if not directory.is_dir():
          raise ProjectError(f"文件夹不存在：{relative}")
        if not isinstance(reference.get("label"), str) or not reference["label"]:
          raise ProjectError("上下文引用无效。")
        yield {"type": "resource_link", "uri": directory.as_uri() + "/", "name": directory.name}
      elif kind == "selection":
        self.service.resolve(relative, must_exist=True, root=self.cwd)
        selection = reference.get("text")
        if not isinstance(selection, str) or not selection:
          raise ProjectError("上下文引用无效。")
        if len(selection.encode("utf-8", errors="replace")) > MAX_CONTEXT_SELECTION_BYTES:
          raise ProjectError("所选内容超过 16 KiB，请缩小选区。")
        location = relative
        if "range" in reference:
          source_range = reference["range"]
          if not isinstance(source_range, dict):
            raise ProjectError("所选内容的范围无效。")
          positions = [source_range.get(key) for key in ("startLine", "startColumn", "endLine", "endColumn")]
          if any(type(value) is not int or not 1 <= value <= 2**53 - 1 for value in positions):
            raise ProjectError("所选内容的范围无效。")
          start_line, start_column, end_line, end_column = positions
          if (end_line, end_column) <= (start_line, start_column):
            raise ProjectError("所选内容的范围无效。")
          location = f"{relative}:{start_line}:{start_column}-{end_line}:{end_column}"
        yield {"type": "text", "text": f"Selected text from {location}:\n{selection}"}
      else:
        raise ProjectError("上下文引用无效。")

  def prompt(self, text, context, *, instruction=None, attachments=None):
    planning = bool(instruction and re.match(r"\s*/(?:plan|grill-me)(?:\s|$)", text, re.I))
    blocks = [{"type": "text", "text": instruction or text}]
    blocks.extend(self._prompt_context(context))
    names, attached_blocks = _prompt_attachments(
      [] if attachments is None else attachments,
      supports_images=(self.capabilities.get("promptCapabilities") or {}).get("image") is True,
    )
    blocks.extend(attached_blocks)
    with self.condition:
      if self.closed or self.state != "ready" or self.goal_active:
        raise Conflict("智能体尚未就绪或正在处理上一条消息。")
      if planning and self.mode != "ask":
        raise Conflict("计划模式尚未就绪，请稍后重试。")
      if not self.title:
        self.title = " ".join(text.split())[:80]
      self.updated_at = time.time()
      self._record()
      self.emit("user", text=text, context=list(context), **({"attachments": names} if names else {}))
      self.set_state("prompting")

    def run():
      try:
        result = self.connection.request("session/prompt", {"sessionId": self.acp_session, "prompt": blocks}) or {}
        self.emit("turn_end", stopReason=result.get("stopReason", "end_turn"))
      except AgentError as error:
        self.emit("turn_end", stopReason="error", error=str(error))
      finally:
        self._touch()
        if not self.closed and not self.connection.closed.is_set():
          if planning:
            try:
              self.set_mode(self.permission_mode, after_plan=True)
            except ProjectError as error:
              self._fail(error)
          else:
            self.set_state("ready")
    threading.Thread(target=run, daemon=True, name="acp-prompt").start()

  def cancel(self):
    if self.state != "prompting" and not self.goal_active:
      return
    self.connection.notify("session/cancel", {"sessionId": self.acp_session})
    if self.goal_active:
      self.goal_active = False
      self.goal_calls.clear()
      self.emit("goal_stopped")
    for key in list(self.permissions):
      self.resolve_permission(key, None)

  def set_config(self, config, value):
    if self.acp_session is None or self.state not in {"ready", "prompting"}:
      raise Conflict("智能体会话尚未建立。")
    result = self.connection.request("session/set_config_option",
                                     {"sessionId": self.acp_session, "configId": config, "value": value},
                                     timeout=60) or {}
    if isinstance(result.get("configOptions"), list):
      self.emit("configured", configOptions=result["configOptions"])

  def set_mode(self, mode, *, after_plan=False) -> dict:
    mode = _validate_mode(mode)
    self._check_permission_available(mode)
    with self.condition:
      self.condition.wait_for(lambda: self.state != "starting" or self.closed, timeout=10)
      if self.closed:
        raise Conflict("智能体会话已关闭。")
      if self.state == "starting":
        raise Conflict("智能体正在启动，请稍后切换模式。")
      if (self.state == "prompting" and not after_plan) or self.goal_active:
        raise Conflict("智能体正在处理消息，请先等待完成或停止。")
      if mode == self.mode:
        return self.summary()
      if (self.state in {"ready", "prompting"} and self.definition.is_dsh()
          and "resume" not in (self.capabilities.get("sessionCapabilities") or {})):
        raise Conflict("当前 DeepSeek Harness 不支持保留会话并切换权限，请新建会话。")
      definition = self._definition_for_mode(mode)
      self.mode = mode
      if mode != "ask":
        self.permission_mode = mode
      restart = bool(self.state in {"ready", "prompting"} and self.acp_session and self.definition.is_dsh())
      if restart:
        old_conn = self.connection
        old_acp = self.acp_session
        self.mode_switching = True
        self.connection = self._make_connection(definition)
        self.set_state("starting")
      if self.recorded and self.service.history is not None:
        try:
          self.service.history.update(self.id, mode=mode, permissionMode=self.permission_mode)
        except Exception:  # noqa: BLE001
          pass
      self.emit("mode", mode=mode)
    if restart:

      def switch():
        try:
          if not old_conn.closed.is_set():
            try:
              old_conn.request("session/close", {"sessionId": old_acp}, timeout=3)
            except AgentError:
              pass
          old_conn.close()
          if self.closed:
            return
          self._connect(resume=True)
        except AgentError as error:
          self._fail(error)
        except OSError as error:
          self._fail(AgentError(f"无法启动 DeepSeek Harness：{error.strerror or error}"))

      threading.Thread(target=switch, daemon=True, name="acp-mode-switch").start()
    elif after_plan:
      self.set_state("ready")
    return self.summary()

  def close(self):
    if self.closed:
      return
    self.closed = True
    for key in list(self.permissions):
      self.resolve_permission(key, None)
    if self.acp_session and isinstance(self.capabilities.get("sessionCapabilities"), dict) \
        and "close" in self.capabilities["sessionCapabilities"] and not self.connection.closed.is_set() \
        and self.state in {"ready", "prompting"}:
      try:
        self.connection.request("session/close", {"sessionId": self.acp_session}, timeout=3)
      except AgentError:
        pass
    for terminal in list(self.terminals.values()):
      terminal.kill()
    self.connection.close()
    self.state = "closed"
    with self.condition:
      self.condition.notify_all()

  def _exit(self, code, conn=None):
    if conn is not None and conn is not self.connection:
      return
    for key in list(self.permissions):
      self.resolve_permission(key, None)
    self.goal_active = False
    self.goal_calls.clear()
    if not self.closed and self.state != "error":
      tail = self.connection.stderr_tail()
      self.set_state("exited", f"DeepSeek Harness 进程已退出（退出码 {code}）。" + (f"\n{tail}" if tail else ""))

  # Agent -> client -------------------------------------------------------

  def _notification(self, method, params):
    if method == "session/update" and isinstance(params.get("update"), dict):
      update = params["update"]
      if params.get("sessionId") == self.acp_session:
        self._observe_goal(update)
      self.emit("update", update=update)

  def _observe_goal(self, update):
    # Goal continuation can outlive the ACP prompt. Reflect actual DSH tool
    # results so the composer still offers Stop while the runtime is armed.
    call = update.get("toolCallId")
    if not isinstance(call, str):
      return
    kind = update.get("sessionUpdate")
    if kind == "tool_call" and update.get("title") in ("create_goal", "get_goal", "update_goal"):
      self.goal_calls.add(call)
      return
    if kind != "tool_call_update" or call not in self.goal_calls or update.get("status") not in ("completed", "failed"):
      return
    self.goal_calls.discard(call)
    if update["status"] != "completed":
      return
    for item in update.get("content") or []:
      if not isinstance(item, dict) or item.get("type") != "content" or not isinstance(item.get("content"), dict):
        continue
      content = item["content"]
      if content.get("type") != "text" or not isinstance(content.get("text"), str):
        continue
      try:
        result = json.loads(content["text"])
      except ValueError:
        continue
      if isinstance(result, dict) and "goal" in result:
        goal = result["goal"]
        self.goal_active = (
          isinstance(goal, dict) and goal.get("phase") == "active" and result.get("activation") == "armed"
        )
        break

  def _request(self, method, params):
    if method == "fs/read_text_file":
      return self._read_file(params)
    if method == "fs/write_text_file":
      return self._write_file(params)
    if method == "session/request_permission":
      return self._permission(params)
    if method == "terminal/create":
      return self._terminal_create(params)
    if method in {"terminal/output", "terminal/wait_for_exit", "terminal/kill", "terminal/release"}:
      return self._terminal(method, params)
    raise AgentError(f"Tex Studio 不支持 {method}。", -32601)

  def _read_file(self, params):
    file = self.service.resolve_absolute(params.get("path"), root=self.cwd)
    if not file.is_file():
      raise AgentError("文件不存在。", -32002)
    if file.stat().st_size > MAX_READ_BYTES:
      raise AgentError("文件超过 4 MiB，无法通过智能体读取。")
    text = file.read_text(encoding="utf-8", errors="replace")
    line, limit = params.get("line"), params.get("limit")
    if line is not None or limit is not None:
      lines = text.splitlines(keepends=True)
      start = max(int(line or 1) - 1, 0)
      end = start + int(limit) if limit is not None else None
      text = "".join(lines[start:end])
    self.emit("fs", op="read", path=self.service.relative(file, root=self.cwd))
    return {"content": text}

  def _write_file(self, params):
    if self.mode == "ask":
      raise AgentError("只读会话不能修改文件或运行命令。", -32601)
    file = self.service.resolve_absolute(params.get("path"), root=self.cwd)
    content = params.get("content")
    if not isinstance(content, str):
      raise AgentError("写入内容必须是文本。", -32602)
    existed = file.exists()
    old = file.read_text(encoding="utf-8", errors="replace") if existed and file.stat().st_size <= MAX_READ_BYTES else None
    file.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write(file, content)
    self.emit("fs", op="write", path=self.service.relative(file, root=self.cwd), created=not existed,
              oldText=old if old is not None and len(old) <= 256 * 1024 else None,
              newText=content if len(content) <= 256 * 1024 else None)
    return None

  def _permission(self, params):
    options = [item for item in params.get("options") or [] if isinstance(item, dict) and "optionId" in item]
    key = uuid.uuid4().hex
    waiter = {"event": threading.Event(), "option": None}
    self.permissions[key] = waiter
    self.emit("permission", key=key, toolCall=params.get("toolCall") or {}, options=options)
    if self.closed:
      self.resolve_permission(key, None)
    waiter["event"].wait()
    if waiter["option"] is None:
      return {"outcome": {"outcome": "cancelled"}}
    return {"outcome": {"outcome": "selected", "optionId": waiter["option"]}}

  def resolve_permission(self, key, option):
    waiter = self.permissions.pop(key, None)
    if waiter is None:
      raise Conflict("该授权请求已处理或已失效。")
    waiter["option"] = option
    waiter["event"].set()
    self.emit("permission_resolved", key=key, optionId=option)

  def _terminal_create(self, params):
    if self.mode == "ask":
      raise AgentError("只读会话不能修改文件或运行命令。", -32601)
    command = params.get("command")
    args = params.get("args") or []
    if not isinstance(command, str) or not command or not isinstance(args, list) \
        or not all(isinstance(item, str) for item in args):
      raise AgentError("终端命令无效。", -32602)
    argv = [command, *args] if args or shutil.which(command) else ["/bin/sh", "-c", command]
    cwd = (self.service.resolve_absolute(params["cwd"], directory=True, root=self.cwd)
           if params.get("cwd") else self.cwd)
    env = self.definition.environment()
    for item in params.get("env") or []:
      if isinstance(item, dict) and isinstance(item.get("name"), str) and isinstance(item.get("value"), str):
        env[item["name"]] = item["value"]
    limit = params.get("outputByteLimit")
    limit = int(limit) if isinstance(limit, int) and limit > 0 else DEFAULT_TERMINAL_OUTPUT
    self.terminal_seq += 1
    identifier = f"term-{self.terminal_seq}"
    display = shlex.join(argv[2:] if argv[:2] == ["/bin/sh", "-c"] else argv)
    self.emit("terminal", terminalId=identifier, command=display, cwd=self.service.relative(cwd, root=self.cwd) or ".",
              output="", truncated=False)
    self.terminals[identifier] = AgentTerminal(identifier, argv, cwd, env, min(limit, 4 * 1024 * 1024),
                                               lambda terminal: self.emit("terminal", terminalId=terminal.id,
                                                                          **terminal.snapshot()))
    return {"terminalId": identifier}

  def _terminal(self, method, params):
    terminal = self.terminals.get(params.get("terminalId"))
    if terminal is None:
      raise AgentError("终端不存在或已释放。", -32002)
    if method == "terminal/output":
      return terminal.snapshot()
    if method == "terminal/wait_for_exit":
      terminal.done.wait()
      return dict(terminal.exit)
    if method == "terminal/kill":
      terminal.kill()
      return None
    terminal.kill()
    self.terminals.pop(terminal.id, None)
    return None


class AgentService:
  """Owns DeepSeek Harness sessions for Studio project and empty-workspace scopes."""

  def __init__(self, root: Path, build: str = "build", config: Path | None = None, scratch: Path | None = None,
               history: Path | None = None):
    self.root = root.resolve()
    self.build = build
    self.config = config
    self.scratch = scratch
    self.sessions: dict[str, AgentSession] = {}
    self.lock = threading.Lock()
    self.bridge_lock = threading.Lock()
    self.bridge_cache = None
    self.bridge_diagnostics = []
    self.history_diagnostics = []
    directory = (history or history_path()).expanduser().resolve()
    if directory == self.root or directory.is_relative_to(self.root):
      self.history = None
      self.history_diagnostics.append("会话历史目录不得位于项目目录内，本次不保存会话历史。")
    else:
      self.history = AgentHistory(directory)

  def _bridge_state(self, kernel: AgentDefinition) -> dict:
    if not kernel.is_dsh():
      return {}
    executable = kernel.executable()
    if executable is None:
      return {}
    bridge = Path(__file__).resolve().with_name("dsh_bridge.mjs")
    if not bridge.is_file():
      return {}
    dsh_home = _dsh_home_dir()
    files = (".credentials.yaml", ".env", "settings.yaml",
             "profiles/desktop/cordis.patch.yml", "profiles/acp/cordis.patch.yml")
    mtimes = tuple(
      ((dsh_home / rel).stat().st_mtime_ns if (dsh_home / rel).exists() else None)
      for rel in files
    )
    patch_dir = patches_path()
    signature = (executable, str(dsh_home), str(patch_dir), bridge.stat().st_mtime_ns,
                 bridge.with_name("dsh_permissions.mjs").stat().st_mtime_ns, mtimes,
                 tuple(sorted(kernel.env.items())))
    with self.bridge_lock:
      cached = self.bridge_cache
      if cached and cached["signature"] == signature:
        patches = cached["data"].get("patches") or {}
        if patches and all(Path(path).is_file() for path in patches.values()):
          return cached["data"]
    env = kernel.environment()
    node = _node_executable(env)
    if node is None:
      return {}
    try:
      result = subprocess.run(
        [node, str(bridge), executable, str(patch_dir)],
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
      )
      if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or f"exit {result.returncode}")
      data = json.loads(result.stdout)
      if not isinstance(data, dict):
        raise ValueError("bridge output must be a JSON object")
    except (OSError, subprocess.SubprocessError, ValueError, RuntimeError) as error:
      with self.bridge_lock:
        self.bridge_diagnostics = [f"读取 DeepSeek Harness 模型目录失败：{error}"]
      return {}
    with self.bridge_lock:
      self.bridge_diagnostics = []
      self.bridge_cache = {"signature": signature, "data": data}
    return data

  def workspace_root(self, workspace: str = "project") -> Path:
    if workspace == "project":
      return self.root
    if workspace == "empty":
      directory = (self.scratch or scratch_path()).expanduser().resolve()
      if directory == self.root or directory.is_relative_to(self.root):
        raise ProjectError("空白工作区缓存目录不得位于项目目录内。")
      directory.mkdir(parents=True, exist_ok=True)
      return directory
    raise ProjectError("未知的工作区模式。")

  # Paths -----------------------------------------------------------------

  def _check(self, file: Path, root: Path | None = None) -> Path:
    boundary = root or self.root
    if not file.is_relative_to(boundary):
      raise AgentError("智能体只能访问当前工作区内的文件。", -32602)
    parts = file.relative_to(boundary).parts
    if any(part in PROTECTED_PARTS for part in parts):
      raise AgentError("智能体不能直接访问版本库内部目录。", -32602)
    if is_ai_config_path(file) or is_agent_config_path(file):
      raise AgentError("智能体不能访问本机 AI 设置。", -32602)
    return file

  def resolve_absolute(self, value, *, directory=False, root: Path | None = None) -> Path:
    if not isinstance(value, str) or not value or "\0" in value or not os.path.isabs(value):
      raise AgentError("ACP 文件路径必须是绝对路径。", -32602)
    file = self._check(Path(value).resolve(), root)
    if directory and not file.is_dir():
      raise AgentError("工作目录不存在。", -32602)
    return file

  def resolve(self, relative, *, must_exist=False, root: Path | None = None) -> Path:
    boundary = root or self.root
    if not isinstance(relative, str) or not relative or "\0" in relative or os.path.isabs(relative):
      raise ProjectError("请输入项目内的相对路径。")
    file = self._check((boundary / relative).resolve(), boundary)
    if must_exist and not file.is_file():
      raise ProjectError(f"文件不存在：{relative}")
    return file

  def relative(self, file: Path, root: Path | None = None) -> str:
    boundary = root or self.root
    return file.relative_to(boundary).as_posix() if file != boundary else ""

  # Sessions --------------------------------------------------------------

  def state(self, workspace: str = "project") -> dict:
    boundary = self.workspace_root(workspace)
    kernel, diagnostics = load_kernel(self.config)
    bridge = self._bridge_state(kernel)
    with self.lock:
      sessions = [session.summary() for session in self.sessions.values() if session.workspace == workspace]
      live = set(self.sessions)
    history = []
    if self.history is not None:
      history = [
        {"id": entry["id"], "title": entry.get("title", ""), "mode": entry.get("mode", "agent"),
         "created_at": entry.get("created_at", 0), "updated_at": entry.get("updated_at", 0), "live": entry["id"] in live}
        for entry in self.history.entries()
        if entry.get("id") and entry.get("workspace") == workspace and entry.get("cwd") == str(boundary)
      ]
      history.sort(key=lambda item: item["updated_at"] or 0, reverse=True)
      diagnostics = [*diagnostics, *self.history.diagnostics]
    custom_config_error = None
    try:
      _custom_permission()
    except AgentError as error:
      custom_config_error = str(error)
    return {
      "kernel": {
        **kernel.public(), "goalTool": bridge.get("goalTool") is True,
        "permissionModes": [mode for mode in ("auto", "full", "custom") if mode in (bridge.get("patches") or {})],
      },
      "permissionConfigPath": str(permissions_config_path()),
      "permissionConfigError": custom_config_error,
      "catalog": {
        "configOptions": bridge.get("configOptions") or [],
        "modelMeta": bridge.get("modelMeta") or {},
      },
      "diagnostics": [*diagnostics, *self.bridge_diagnostics, *self.history_diagnostics],
      "sessions": sorted(sessions, key=lambda item: item["created_at"], reverse=True),
      "history": history[:MAX_HISTORY_LIST],
      "root": str(boundary),
      "workspace": workspace,
    }

  def _reserve(self):
    live = [item for item in self.sessions.values() if item.state != "closed"]
    if len(live) >= MAX_SESSIONS:
      raise Conflict("智能体会话数量已达上限，请先关闭不用的会话。")

  def create(self, workspace: str = "project", mode: str = "agent", permission_mode=None) -> dict:
    mode = _validate_mode(mode)
    self.workspace_root(workspace)
    kernel, _ = load_kernel(self.config)
    if kernel.executable() is None:
      raise ProjectError(kernel.public()["reason"])
    bridge = self._bridge_state(kernel)
    with self.lock:
      self._reserve()
      session = AgentSession(self, kernel, workspace=workspace, mode=mode, patches=bridge.get("patches") or {},
                             permission_mode=permission_mode)
      self.sessions[session.id] = session
    session.start()
    return session.summary()

  def resume(self, identifier, workspace: str = "project", mode=None) -> dict:
    if not isinstance(identifier, str) or not SESSION_ID.match(identifier):
      raise ProjectError("会话标识无效。")
    requested_mode = _validate_mode(mode) if mode is not None else None
    boundary = self.workspace_root(workspace)
    with self.lock:
      session = self.sessions.get(identifier)
    if session is not None:
      return session.set_mode(requested_mode) if requested_mode is not None else session.summary()
    entry = self.history.get(identifier) if self.history is not None else None
    if entry is None or entry.get("workspace") != workspace or entry.get("cwd") != str(boundary):
      raise ProjectError("历史会话不存在或不属于当前工作区。")
    entry["id"] = identifier
    events = self.history.events(identifier)
    kernel, _ = load_kernel(self.config)
    bridge = self._bridge_state(kernel)
    with self.lock:
      session = self.sessions.get(identifier)
      if session is not None:
        return session.summary()
      self._reserve()
      session = AgentSession(self, kernel, workspace=workspace, record=entry,
                             mode=requested_mode or entry.get("mode", "agent"),
                             patches=bridge.get("patches") or {})
      session.preload(events)
      self.sessions[session.id] = session
    session.start()
    return session.summary()

  def get(self, identifier) -> AgentSession:
    with self.lock:
      session = self.sessions.get(identifier)
    if session is None:
      raise ProjectError("智能体会话不存在或已关闭。")
    return session

  def prompt(self, body):
    text = body.get("text")
    context = body.get("context")
    if context is None:
      context = []
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_PROMPT_LENGTH:
      raise ProjectError("消息不能为空且不超过 64 KiB。")
    if not isinstance(context, list) or len(context) > MAX_CONTEXT_REFERENCES:
      raise ProjectError(f"每条消息最多添加 {MAX_CONTEXT_REFERENCES} 个上下文引用。")
    session = self.get(body.get("session"))
    command = re.fullmatch(r"/(plan|grill-me|goal)(?:\s+([\s\S]*))?", text.strip(), flags=re.IGNORECASE)
    instruction = None
    if command:
      name, args = command[1].lower(), (command[2] or "").strip()
      if not args:
        raise ProjectError("请在命令后写明要讨论的任务。")
      if name in {"plan", "grill-me"} and session.mode != "ask":
        raise Conflict("请先切换到只读权限。")
      if name == "plan":
        instruction = "请仅为以下任务制定方案。先检查相关工程资料，说明影响范围、实施步骤和验收条件。不要实施。"
      elif name == "grill-me":
        instruction = "请通过追问与我澄清以下任务。先检查能从工程中确认的事实，再问最重要的未决问题。不要实施。"
      else:
        if session.mode == "ask" or not self._bridge_state(session.definition).get("goalTool"):
          raise Conflict("当前权限或智能体不支持持续目标。")
        instruction = (
          "The user explicitly requests a persistent DSH goal. Use the native create_goal tool "
          "before doing the work. If a goal already exists, read it with get_goal and follow the user's "
          "intent; do not silently replace an unrelated goal. Verify the objective before marking it "
          "complete. If no goal tool is available or setting it fails, report that and stop."
        )
      instruction = f"{instruction}\n\n{args}"
    session.prompt(text, context, instruction=instruction, attachments=body.get("attachments", []))
    return session.summary()

  def close_session(self, identifier):
    session = self.get(identifier)
    with self.lock:
      self.sessions.pop(identifier, None)
    session.close()
    return {"closed": identifier}

  def delete_history(self, identifier):
    if not isinstance(identifier, str) or not SESSION_ID.match(identifier):
      raise ProjectError("会话标识无效。")
    with self.lock:
      session = self.sessions.pop(identifier, None)
    removed = self.history.remove(identifier) if self.history is not None else False
    if session is not None:
      session.close()
      # Late events of the closing process must not recreate the record.
      if self.history is not None:
        self.history.remove(identifier)
    elif not removed:
      raise ProjectError("历史会话不存在。")
    return {"deleted": identifier}

  def close(self):
    with self.lock:
      sessions = list(self.sessions.values())
      self.sessions.clear()
    for session in sessions:
      session.close()
