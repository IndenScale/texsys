"""Canonical headless task catalog, execution, and IDE/CI config synchronization.

Implements ADR-0038 protocol decoupling so Tex Studio, VS Code, Antigravity IDE,
MCP clients, and GitHub Actions share one deterministic task and config surface.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tomllib
from typing import Any
import xml.etree.ElementTree as ET

from texsys.project import ProjectError, inspect_project

RUNNER_SCHEMA_VERSION = 1

_TEXSYS_PROBLEM_MATCHER: dict[str, Any] = {
  "owner": "texsys",
  "fileLocation": ["relative", "${workspaceFolder}"],
  "pattern": [
    {
      "regexp": r"^\[(?P<tier>tier[123])/(?P<severity>error|warning|info|hint)\]\s+(?P<code>\S+)\s+(?P<file>[^:\s]+)(?::(?P<line>\d+)(?::(?P<column>\d+))?)?(?:\s+\[[^\]]*\])?:\s+(?P<message>.+)$",
      "severity": 2,
      "code": 3,
      "file": 4,
      "line": 5,
      "column": 6,
      "message": 7,
    }
  ],
}


@dataclass(frozen=True)
class RunTask:
  id: str
  name: str
  category: str  # "physical-verification" | "pex" | "simulation" | "custom"
  source: str  # "tasks.json" | "launch.json" | "auto"
  badge: str
  command: str
  argv: tuple[str, ...]
  description: str = ""
  artifact_hints: tuple[str, ...] = ()
  metadata: dict[str, Any] = field(default_factory=dict)

  def as_dict(self) -> dict[str, Any]:
    data: dict[str, Any] = {
      "id": self.id,
      "name": self.name,
      "category": self.category,
      "source": self.source,
      "badge": self.badge,
      "command": self.command,
      "argv": list(self.argv),
    }
    if self.description:
      data["description"] = self.description
    if self.artifact_hints:
      data["artifact_hints"] = list(self.artifact_hints)
    if self.metadata:
      data["metadata"] = self.metadata
    return data


def strip_jsonc(text: str) -> str:
  """Strip // and /* */ comments and trailing commas from JSONC text."""
  out: list[str] = []
  in_string = False
  escaped = False
  i = 0
  n = len(text)
  while i < n:
    ch = text[i]
    nxt = text[i + 1] if i + 1 < n else ""
    if in_string:
      out.append(ch)
      if escaped:
        escaped = False
      elif ch == "\\":
        escaped = True
      elif ch == '"':
        in_string = False
      i += 1
      continue
    if ch == '"':
      in_string = True
      out.append(ch)
      i += 1
      continue
    if ch == "/" and nxt == "/":
      i += 2
      while i < n and text[i] != "\n":
        i += 1
      continue
    if ch == "/" and nxt == "*":
      i += 2
      while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
        i += 1
      i += 2
      continue
    out.append(ch)
    i += 1
  cleaned = "".join(out)
  return re.sub(r",\s*([}\]])", r"\1", cleaned)


def _load_jsonc(path: Path) -> dict[str, Any] | None:
  if not path.is_file():
    return None
  try:
    raw = strip_jsonc(path.read_text(encoding="utf-8")).strip()
    if not raw:
      return None
    parsed = json.loads(raw)
    return parsed if isinstance(parsed, dict) else None
  except (OSError, ValueError):
    return None


def _expand_vars(value: str, root: Path, active_file: str = "") -> str:
  return (
    value.replace("${workspaceFolder}", str(root))
    .replace("${file}", active_file)
    .replace("${relativeFile}", active_file)
  )


def _format_command(argv: tuple[str, ...]) -> str:
  return " ".join(shlex.quote(arg) for arg in argv)


def _classify_target(target: str) -> tuple[str, str]:
  lower = target.lower()
  if "lvs" in lower:
    return "LVS", "physical-verification"
  if "drc" in lower or "signoff" in lower:
    return "DRC", "physical-verification"
  if "transient" in lower or "dynamics" in lower or "ride-through" in lower:
    return "SIM", "simulation"
  if any(tok in lower for tok in ("domain-rc", "clearance", "pressure", "netlist")):
    return "RC", "physical-verification"
  return "BUILD", "physical-verification"


def _classify_command(command: str, label: str) -> tuple[str, str]:
  joined = f"{label} {command}".lower()
  if "pex" in joined:
    if "eval" in joined:
      return ("PRE" if "pre-layout" in joined else "POST"), "pex"
    if "status" in joined:
      return "STAT", "pex"
    return "PEX", "pex"
  if "sysda" in joined:
    if "fmu-inspect" in joined:
      return "FMU", "simulation"
    if "pdk-inspect" in joined:
      return "PDK", "simulation"
    return "SYSDA", "simulation"
  if "openmodelica" in joined:
    return "DAE", "simulation"
  if "texsys test" in joined or "--scenario" in joined or "texsys sim" in joined:
    return "SIM", "simulation"
  if "lvs" in joined:
    return "LVS", "physical-verification"
  if "drc" in joined:
    return "DRC", "physical-verification"
  if "diagnostics" in joined:
    return "DIAG", "physical-verification"
  if "signoff" in joined:
    return "SEAL", "physical-verification"
  if "requirements" in joined:
    return "REQ", "physical-verification"
  if "texsys build" in joined:
    return "BUILD", "physical-verification"
  if "texsys check" in joined:
    return "CHECK", "physical-verification"
  return "TASK", "custom"


def _extract_manifest_targets(root: Path) -> list[str]:
  manifest_path = root / "texsys.toml"
  if not manifest_path.is_file():
    return []
  try:
    data = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
  except (OSError, tomllib.TOMLDecodeError):
    return []
  targets: list[str] = []
  seen: set[str] = set()

  def add(name: Any) -> None:
    if isinstance(name, str) and name.strip() and name not in seen:
      seen.add(name)
      targets.append(name)

  build_section = data.get("build")
  if isinstance(build_section, dict):
    default_targets = build_section.get("default_targets")
    if isinstance(default_targets, list):
      for item in default_targets:
        add(item)
    named = build_section.get("targets")
    if isinstance(named, dict):
      for key in named:
        add(key)
    elif isinstance(named, list):
      for item in named:
        if isinstance(item, dict):
          add(item.get("name") or item.get("target"))
  return targets


def _parse_vscode_tasks(root: Path, active_file: str = "") -> list[RunTask]:
  doc = _load_jsonc(root / ".vscode" / "tasks.json")
  if not doc:
    return []
  raw_tasks = doc.get("tasks")
  if not isinstance(raw_tasks, list):
    return []
  tasks: list[RunTask] = []
  for idx, entry in enumerate(raw_tasks):
    if not isinstance(entry, dict):
      continue
    label = str(entry.get("label") or "").strip()
    command = str(entry.get("command") or "").strip()
    if not label or not command:
      continue
    raw_args = entry.get("args")
    args_list = [
      _expand_vars(str(a), root, active_file)
      for a in (raw_args if isinstance(raw_args, list) else [])
    ]
    expanded_cmd = _expand_vars(command, root, active_file)
    if args_list:
      argv = (expanded_cmd, *args_list)
      cmd_str = _format_command(argv)
    else:
      try:
        argv = tuple(shlex.split(expanded_cmd))
      except ValueError:
        argv = (expanded_cmd,)
      cmd_str = expanded_cmd
    badge, category = _classify_command(cmd_str, label)
    tasks.append(
      RunTask(
        id=f"task:{idx}:{label}",
        name=label,
        category=category,
        source="tasks.json",
        badge=badge,
        command=cmd_str,
        argv=argv,
        description=str(entry.get("detail") or "VS Code tasks.json 任务"),
        metadata={"task_type": str(entry.get("type") or "shell")},
      )
    )
  return tasks


def _launch_config_to_argv(cfg: dict[str, Any], root: Path, active_file: str = "") -> tuple[str, ...]:
  cfg_type = str(cfg.get("type") or "").strip()
  def sub(s: Any) -> str:
    return _expand_vars(str(s), root, active_file)
  extra = [sub(a) for a in (cfg.get("args") if isinstance(cfg.get("args"), list) else [])]

  if cfg_type == "texsys-verify":
    action = str(cfg.get("action") or "check")
    if action == "build":
      argv = ["texsys", "build"]
      for target in cfg.get("targets") or []:
        argv.extend(["--target", sub(target)])
      return tuple([*argv, *extra])
    if action == "diagnostics":
      argv = ["texsys", "diagnostics"]
      if isinstance(cfg.get("tier"), int):
        argv.extend(["--tier", str(cfg["tier"])])
      return tuple([*argv, *extra])
    if action == "package-test":
      return tuple(["texsys", "package", "test", *extra])
    return tuple(["texsys", "check", *extra])

  if cfg_type == "texsys-pex":
    action = str(cfg.get("action") or "extract")
    if action == "status":
      return tuple(["texsys", "pex", "status", *extra])
    if action == "eval":
      argv = ["texsys", "pex", "eval"]
      if cfg.get("scenario"):
        argv.extend(["--scenario", sub(cfg["scenario"])])
      if cfg.get("mode"):
        argv.extend(["--mode", str(cfg["mode"])])
      if cfg.get("backend"):
        argv.extend(["--backend", str(cfg["backend"])])
      return tuple([*argv, *extra])
    argv = ["texsys", "pex", "extract"]
    if cfg.get("routing"):
      argv.extend(["--routing", sub(cfg["routing"])])
    if cfg.get("discipline"):
      argv.extend(["--discipline", str(cfg["discipline"])])
    if cfg.get("scene") is not False:
      argv.append("--scene")
    return tuple([*argv, *extra])

  if cfg_type == "texsys-sysda":
    action = str(cfg.get("action") or "synthesize")
    if action == "fmu-inspect" and cfg.get("fmu"):
      return tuple(["texsys", "sysda", "fmu-inspect", sub(cfg["fmu"]), *extra])
    if action == "pdk-inspect" and cfg.get("pdkModule"):
      return tuple(["texsys", "sysda", "pdk-inspect", sub(cfg["pdkModule"]), *extra])
    argv = ["texsys", "sysda", "synthesize"]
    if cfg.get("intent"):
      argv.append(sub(cfg["intent"]))
    if isinstance(cfg.get("topK"), int):
      argv.extend(["--top-k", str(cfg["topK"])])
    if cfg.get("fmu"):
      argv.extend(["--fmu", sub(cfg["fmu"])])
    if cfg.get("output"):
      argv.extend(["--output", sub(cfg["output"])])
    return tuple([*argv, *extra])

  if cfg_type == "texsys-sim":
    if cfg.get("pexMode"):
      argv = ["texsys", "pex", "eval", "--mode", str(cfg["pexMode"])]
    else:
      argv = ["texsys", "test"]
    if cfg.get("scenario"):
      argv.extend(["--scenario", sub(cfg["scenario"])])
    if cfg.get("backend"):
      argv.extend(["--backend", str(cfg["backend"])])
    return tuple([*argv, *extra])

  if cfg_type == "texsys-cli":
    cmd = sub(cfg.get("command") or "check")
    return tuple(["texsys", *shlex.split(cmd), *extra])

  if cfg_type in {"python", "debugpy"}:
    if cfg.get("module"):
      mod = str(cfg["module"])
      if mod == "texsys":
        return tuple(["texsys", *extra])
      return tuple(["python3", "-m", mod, *extra])
    if cfg.get("program"):
      return tuple(["python3", sub(cfg["program"]), *extra])
    return tuple(["python3", *extra])

  if cfg_type == "node":
    if cfg.get("program"):
      return tuple(["node", sub(cfg["program"]), *extra])
    return tuple(["node", *extra])

  if cfg.get("command"):
    return tuple([*shlex.split(sub(cfg["command"])), *extra])
  if cfg.get("program"):
    return tuple([sub(cfg["program"]), *extra])
  return tuple(extra)


def _parse_vscode_launch(root: Path, active_file: str = "") -> list[RunTask]:
  doc = _load_jsonc(root / ".vscode" / "launch.json") or _load_jsonc(root / ".texsys" / "launch.json")
  if not doc:
    return []
  configs = doc.get("configurations")
  if not isinstance(configs, list):
    return []
  tasks: list[RunTask] = []
  for idx, entry in enumerate(configs):
    if not isinstance(entry, dict):
      continue
    name = str(entry.get("name") or "").strip()
    cfg_type = str(entry.get("type") or "").strip()
    if not name or not cfg_type:
      continue
    argv = _launch_config_to_argv(entry, root, active_file)
    if not argv:
      continue
    cmd_str = _format_command(argv)
    badge, category = _classify_command(cmd_str, name)
    if isinstance(entry.get("badge"), str) and entry["badge"].strip():
      badge = entry["badge"].strip()
    if entry.get("category") in {"physical-verification", "pex", "simulation", "custom"}:
      category = str(entry["category"])
    tasks.append(
      RunTask(
        id=f"launch:{idx}:{name}",
        name=name,
        category=category,
        source="launch.json",
        badge=badge,
        command=cmd_str,
        argv=argv,
        description=str(entry.get("description") or f"launch.json ({cfg_type})"),
        metadata={"launch_type": cfg_type},
      )
    )
  return tasks


def _discover_auto_tasks(root: Path) -> list[RunTask]:
  project = inspect_project(root)
  tasks: list[RunTask] = []

  def add(
    task_id: str,
    name: str,
    category: str,
    badge: str,
    argv: tuple[str, ...],
    description: str = "",
    artifact_hints: tuple[str, ...] = (),
  ) -> None:
    tasks.append(
      RunTask(
        id=task_id,
        name=name,
        category=category,
        source="auto",
        badge=badge,
        command=_format_command(argv),
        argv=argv,
        description=description,
        artifact_hints=artifact_hints,
      )
    )

  if project is not None:
    add(
      "auto:verify:check",
      "Formal Check (texsys check)",
      "physical-verification",
      "CHECK",
      ("texsys", "check"),
      "SDL 形式检查、端口拓扑与领域静态规则门禁",
      (f"{project.build}/diagnostics.json",),
    )
    add(
      "auto:verify:build",
      "Full Build & Sign-Off (texsys build)",
      "physical-verification",
      "BUILD",
      ("texsys", "build"),
      "确定性编译图纸、OpenUSD 场景、清册与签核证据",
      (f"{project.build}/build.json", f"{project.build}/checks/drc-signoff-report.json"),
    )
    add(
      "auto:verify:diagnostics",
      "All-Tier Diagnostics (Tier 1-3)",
      "physical-verification",
      "DIAG",
      ("texsys", "diagnostics"),
      "刷新全量双锚定诊断并同步至问题面板",
      (f"{project.build}/diagnostics.json",),
    )
    add(
      "auto:verify:sarif",
      "Export SARIF 2.1.0 Diagnostics",
      "physical-verification",
      "SARIF",
      ("texsys", "diagnostics", "--format", "sarif", "-o", f"{project.build}/diagnostics.sarif"),
      "导出标准 SARIF 2.1.0 诊断文件供 GitHub Code Scanning / VS Code 消费",
      (f"{project.build}/diagnostics.sarif",),
    )

    src_check_dir = root / project.source
    has_requirements = src_check_dir.is_dir() and (
      (src_check_dir / "requirements.json").is_file() or any(src_check_dir.rglob("*.requirements.json"))
    )
    if has_requirements:
      add(
        "auto:req:trace",
        "Requirements Trace (read-only)",
        "physical-verification",
        "REQ",
        ("texsys", "requirements", "trace"),
        "对照既有构建、校核与仿真证据生成需求双向追踪矩阵与预算裕量表",
        (f"{project.build}/reports/requirements-trace.json", f"{project.build}/reports/requirements-trace.md"),
      )
      add(
        "auto:req:verify:fast",
        "Requirements Fast Gate (profile=fast)",
        "physical-verification",
        "REQ",
        ("texsys", "requirements", "verify", "--profile", "fast"),
        "执行快检层需求门禁（适合本地 pre-commit Hook）",
        (f"{project.build}/reports/requirements-trace.json",),
      )
      add(
        "auto:req:verify:pr",
        "Requirements PR Gate (profile=pr)",
        "physical-verification",
        "REQ",
        ("texsys", "requirements", "verify", "--profile", "pr"),
        "执行 PR 合并层需求与性能预算门禁",
        (f"{project.build}/reports/requirements-trace.json", f"{project.build}/reports/requirements-trace.md"),
      )
      add(
        "auto:req:verify:nightly",
        "Requirements Nightly Regression (profile=nightly)",
        "simulation",
        "SIM",
        ("texsys", "requirements", "verify", "--profile", "nightly"),
        "执行全量需求与瞬态/故障工况夜间回归测试",
        (f"{project.build}/reports/requirements-trace.json", f"{project.build}/reports/requirements-trace.md"),
      )

    has_signoff_decks = src_check_dir.is_dir() and (
      (src_check_dir / "signoff.deck.json").is_file() or any(src_check_dir.rglob("*.deck.json"))
    )
    if has_signoff_decks:
      add(
        "auto:signoff:pack",
        "Sign-Off Deck Pack & Seal",
        "physical-verification",
        "SEAL",
        ("texsys", "signoff", "pack", "--archive"),
        "执行声明范围门禁并导出不可变签核卷宗（.txdeck 与确定性归档包）",
        (f"{project.build}/signoff",),
      )

    for target in _extract_manifest_targets(root):
      badge, category = _classify_target(target)
      add(
        f"auto:target:{target}",
        f"{badge}: {target}",
        category,
        badge,
        ("texsys", "build", "--target", target),
        "按声明构建目标执行",
      )

  src_dir = root / (project.source if project else "src")
  assets_dir = root / (project.assets if project else "assets")

  routing_files: list[str] = []
  intent_files: list[str] = []
  scenario_files: list[str] = []
  fmu_files: list[str] = []

  if src_dir.is_dir():
    for p in sorted(src_dir.rglob("*")):
      if not p.is_file():
        continue
      rel = p.relative_to(root).as_posix()
      if rel.endswith(".routing.json") or p.name == "routing.json":
        routing_files.append(rel)
      elif rel.endswith(".intent.json"):
        intent_files.append(rel)

  if assets_dir.is_dir():
    for p in sorted(assets_dir.rglob("*")):
      if not p.is_file():
        continue
      rel = p.relative_to(root).as_posix()
      if "/scenarios/" in f"/{rel}" and rel.endswith(".json"):
        scenario_files.append(rel)
      elif rel.endswith(".fmu"):
        fmu_files.append(rel)

  if project is not None or routing_files:
    add(
      "auto:pex:extract",
      "PEX Parasitic Extract + 3D CAE Scene",
      "pex",
      "PEX",
      ("texsys", "pex", "extract", "--scene"),
      "从三维路由提取管阻、阻抗与光衰，执行 LVS 核对并生成 CAE 色标层",
      ("build/scenes/pex-routing.usda", "build/overlay/latest.overlay.json"),
    )
    add(
      "auto:pex:status",
      "PEX Status & Budget Summary",
      "pex",
      "STAT",
      ("texsys", "pex", "status"),
      "查看当前寄生参数提取与预算裕量状态",
    )

  for intent in intent_files:
    base = Path(intent).name
    add(
      f"auto:sysda:{intent}",
      f"SysDA Dual-Loop Synthesis ({base})",
      "simulation",
      "SYSDA",
      ("texsys", "sysda", "synthesize", intent, "--top-k", "8"),
      "快循环多目标帕累托综合 → 慢循环多灰盒故障穿越与 PID 抗振荡签核",
      ("build/sysda/dual-loop-report.md", "build/sysda/pareto-and-signoff.svg", "build/sysda/recommended-layout.usda"),
    )

  for scenario in scenario_files:
    label = Path(scenario).stem
    add(
      f"auto:pex-eval:{scenario}",
      f"Post-Layout Eval ({label})",
      "pex",
      "POST",
      ("texsys", "pex", "eval", "--scenario", scenario, "--mode", "post-layout", "--backend", "scipy"),
      "将 PEX 提取寄生参数反注后执行后仿复算",
    )
    add(
      f"auto:sim-scipy:{scenario}",
      f"SciPy Transient ({label})",
      "simulation",
      "SIM",
      ("texsys", "test", "--scenario", scenario, "--backend", "scipy"),
      "集总热水力动态瞬态仿真（SciPy 后端）",
    )
    add(
      f"auto:sim-om:{scenario}",
      f"OpenModelica DAE ({label})",
      "simulation",
      "DAE",
      ("texsys", "test", "--scenario", scenario, "--backend", "openmodelica"),
      "导出 Modelica 方程并调用 OpenModelica DASSL 高精度交叉求解",
    )

  for fmu in fmu_files:
    label = Path(fmu).name
    add(
      f"auto:fmu:{fmu}",
      f"Inspect FMU Grey-Box ({label})",
      "simulation",
      "FMU",
      ("texsys", "sysda", "fmu-inspect", fmu),
      "检查 FMI 2.0/3.0 灰盒端口、单位与加密 IP 摘要",
    )

  return tasks


def discover_project_tasks(root: Path, *, active_file: str = "") -> list[RunTask]:
  """Discover explicit workspace tasks (tasks.json, launch.json) and canonical kernel tasks."""
  resolved = root.expanduser().resolve()
  if not resolved.is_dir():
    raise ProjectError(f"Workspace directory does not exist: {resolved}")
  return [
    *_parse_vscode_tasks(resolved, active_file=active_file),
    *_parse_vscode_launch(resolved, active_file=active_file),
    *_discover_auto_tasks(resolved),
  ]


def find_project_task(root: Path, selector: str) -> RunTask:
  tasks = discover_project_tasks(root)
  for task in tasks:
    if task.id == selector:
      return task
  by_name = [task for task in tasks if task.name.lower() == selector.lower()]
  if len(by_name) == 1:
    return by_name[0]
  if len(by_name) > 1:
    raise ProjectError(f"Ambiguous task name {selector!r}; pass an explicit task id.")
  raise ProjectError(f"Unknown task: {selector!r}. Run `texsys run --list` to inspect available tasks.")


def resolve_execution_argv(task: RunTask) -> list[str]:
  """Translate canonical `texsys ...` argv to the active Python interpreter for headless reliability."""
  if not task.argv:
    raise ProjectError(f"Task {task.id!r} has an empty command.")
  if task.argv[0] == "texsys":
    return [sys.executable, "-m", "texsys", *task.argv[1:]]
  return list(task.argv)


def run_project_task(
  root: Path,
  selector: str,
  *,
  capture_output: bool = False,
  timeout: float | None = None,
) -> dict[str, Any]:
  """Execute one discovered task deterministically in the project root."""
  resolved = root.expanduser().resolve()
  task = find_project_task(resolved, selector)
  exec_argv = resolve_execution_argv(task)
  try:
    completed = subprocess.run(
      exec_argv,
      cwd=resolved,
      capture_output=capture_output,
      text=True,
      timeout=timeout,
      check=False,
    )
  except (OSError, subprocess.TimeoutExpired) as error:
    raise ProjectError(f"Failed to execute task {task.id}: {error}") from error
  result: dict[str, Any] = {
    "task": task.as_dict(),
    "returncode": completed.returncode,
    "status": {0: "pass", 1: "fail", 3: "indeterminate"}.get(completed.returncode, "error"),
  }
  if capture_output:
    result["stdout"] = completed.stdout
    result["stderr"] = completed.stderr
  return result


# --- Standard Cross-IDE & CI Config Generators ---


def generate_vscode_tasks(root: Path) -> dict[str, Any]:
  """Generate standard VS Code / Antigravity .vscode/tasks.json requiring zero extensions."""
  resolved = root.expanduser().resolve()
  auto_tasks = _discover_auto_tasks(resolved)
  entries: list[dict[str, Any]] = []

  for task in auto_tasks:
    if not task.argv or task.argv[0] != "texsys":
      continue
    entry: dict[str, Any] = {
      "label": f"Texsys: {task.name}",
      "type": "shell",
      "command": "texsys",
      "args": list(task.argv[1:]),
      "detail": task.description,
      "problemMatcher": _TEXSYS_PROBLEM_MATCHER,
      "presentation": {"reveal": "always", "panel": "shared", "clear": False},
    }
    if task.id == "auto:verify:build":
      entry["group"] = {"kind": "build", "isDefault": True}
    elif task.id == "auto:verify:check":
      entry["group"] = {"kind": "test", "isDefault": True}
    entries.append(entry)

  # Always provide a background watch task compatible with VS Code & Antigravity
  if inspect_project(resolved) is not None:
    entries.append(
      {
        "label": "Texsys: Watch & Rebuild (texsys build --watch)",
        "type": "shell",
        "command": "texsys",
        "args": ["build", "--watch"],
        "isBackground": True,
        "detail": "监听源文件变化并增量重建交付物",
        "problemMatcher": _TEXSYS_PROBLEM_MATCHER,
      }
    )

  return {"version": "2.0.0", "tasks": entries}


def generate_vscode_launch(root: Path) -> dict[str, Any]:
  """Generate standard VS Code / Antigravity .vscode/launch.json using standard debugpy."""
  resolved = root.expanduser().resolve()
  project = inspect_project(resolved)
  configs: list[dict[str, Any]] = [
    {
      "name": "Texsys: Debug Formal Check (debugpy)",
      "type": "debugpy",
      "request": "launch",
      "module": "texsys",
      "args": ["check", "-p", "${workspaceFolder}"],
      "console": "integratedTerminal",
      "justMyCode": False,
    },
    {
      "name": "Texsys: Debug Full Build (debugpy)",
      "type": "debugpy",
      "request": "launch",
      "module": "texsys",
      "args": ["build", "-p", "${workspaceFolder}"],
      "console": "integratedTerminal",
      "justMyCode": False,
    },
  ]
  if project is not None:
    for target in _extract_manifest_targets(resolved)[:4]:
      configs.append(
        {
          "name": f"Texsys: Debug Target {target} (debugpy)",
          "type": "debugpy",
          "request": "launch",
          "module": "texsys",
          "args": ["build", "-p", "${workspaceFolder}", "--target", target],
          "console": "integratedTerminal",
          "justMyCode": False,
        }
      )
  return {"version": "0.2.0", "configurations": configs}


def generate_github_workflow(root: Path) -> str:
  """Generate a standard headless GitHub Actions verification workflow for a texsys project."""
  resolved = root.expanduser().resolve()
  project = inspect_project(resolved)
  project_name = project.name if project else resolved.name
  src_dir = project.source if project else "src"
  build_dir = project.build if project else "build"
  return f"""name: Texsys Design Verification ({project_name})

on:
  push:
  pull_request:
  workflow_dispatch:

permissions:
  contents: read
  security-events: write

jobs:
  verify:
    runs-on: ubuntu-latest
    steps:
      - name: Check out repository
        uses: actions/checkout@v4

      - name: Set up Python / uv
        uses: astral-sh/setup-uv@v5

      - name: Verify dependency lock (when present)
        run: |
          if [ -f texsys.lock ]; then
            uv run texsys lock --check
          fi

      - name: Formal check & static rules
        run: uv run texsys check

      - name: Deterministic build & deliverables
        run: uv run texsys build

      - name: Verify PR requirements & performance budgets
        run: |
          if [ -f {src_dir}/requirements.json ] || [ -n "$(find {src_dir} -name '*.requirements.json' -print -quit 2>/dev/null)" ]; then
            uv run texsys requirements verify --profile pr --junit {build_dir}/reports/requirements-pr.junit.xml
          fi

      - name: Append requirements traceability summary
        if: always() && hashFiles('{build_dir}/reports/requirements-trace.md') != ''
        run: cat {build_dir}/reports/requirements-trace.md >> "$GITHUB_STEP_SUMMARY"

      - name: Export SARIF 2.1.0 diagnostics
        if: always()
        run: uv run texsys diagnostics --format sarif -o {build_dir}/diagnostics.sarif

      - name: Upload SARIF to GitHub Code Scanning
        if: always() && hashFiles('{build_dir}/diagnostics.sarif') != ''
        uses: github/codeql-action/upload-sarif@v3
        with:
          sarif_file: {build_dir}/diagnostics.sarif

      - name: Upload build evidence & deliverables
        if: always()
        uses: actions/upload-artifact@v4
        with:
          name: texsys-evidence
          path: |
            {build_dir}/build.json
            {build_dir}/diagnostics.json
            {build_dir}/diagnostics.sarif
            {build_dir}/checks/
            {build_dir}/reports/
"""


def generate_nightly_workflow(root: Path) -> str:
  """Generate a scheduled Nightly GitHub Actions simulation & requirements regression workflow."""
  resolved = root.expanduser().resolve()
  project = inspect_project(resolved)
  project_name = project.name if project else resolved.name
  src_dir = project.source if project else "src"
  build_dir = project.build if project else "build"
  return f"""name: Texsys Nightly Regression ({project_name})

on:
  schedule:
    - cron: "0 18 * * *"
  workflow_dispatch:

permissions:
  contents: read
  security-events: write

jobs:
  nightly-regression:
    runs-on: ubuntu-latest
    steps:
      - name: Check out repository
        uses: actions/checkout@v4

      - name: Set up Python / uv
        uses: astral-sh/setup-uv@v5

      - name: Verify dependency lock (when present)
        run: |
          if [ -f texsys.lock ]; then
            uv run texsys lock --check
          fi

      - name: Formal check & static rules
        run: uv run texsys check

      - name: Deterministic build & deliverables
        run: uv run texsys build

      - name: Nightly requirements & simulation regression
        run: |
          if [ -f {src_dir}/requirements.json ] || [ -n "$(find {src_dir} -name '*.requirements.json' -print -quit 2>/dev/null)" ]; then
            uv run texsys requirements verify --profile nightly --junit {build_dir}/reports/requirements-nightly.junit.xml
          fi

      - name: Append nightly traceability summary
        if: always() && hashFiles('{build_dir}/reports/requirements-trace.md') != ''
        run: cat {build_dir}/reports/requirements-trace.md >> "$GITHUB_STEP_SUMMARY"

      - name: Export SARIF 2.1.0 diagnostics
        if: always()
        run: uv run texsys diagnostics --format sarif -o {build_dir}/diagnostics.sarif

      - name: Upload nightly regression artifacts
        if: always()
        uses: actions/upload-artifact@v4
        with:
          name: texsys-nightly-evidence
          path: |
            {build_dir}/build.json
            {build_dir}/diagnostics.json
            {build_dir}/diagnostics.sarif
            {build_dir}/reports/
            {build_dir}/tests/
"""


def generate_git_hooks(root: Path) -> dict[str, str]:
  """Generate fast local Git hooks; heavy simulations stay in PR/Nightly CI."""
  resolved = root.expanduser().resolve()
  project = inspect_project(resolved)
  src_dir = project.source if project else "src"
  runner_snippet = (
    'if command -v texsys >/dev/null 2>&1; then\n'
    '  TEXSYS=(texsys)\n'
    'elif command -v uv >/dev/null 2>&1; then\n'
    '  TEXSYS=(uv run --locked texsys)\n'
    'else\n'
    '  TEXSYS=(python3 -m texsys)\n'
    'fi\n'
  )
  pre_commit = f"""#!/usr/bin/env bash
set -euo pipefail

# Fast local gate only (< 5s). Heavy builds and transient/CFD simulations run in PR & Nightly CI.
{runner_snippet}
if [ -f texsys.lock ]; then
  "${{TEXSYS[@]}}" lock --check
fi

"${{TEXSYS[@]}}" check

if [ -f {src_dir}/requirements.json ] || [ -n "$(find {src_dir} -name '*.requirements.json' -print -quit 2>/dev/null)" ]; then
  "${{TEXSYS[@]}}" requirements verify --profile fast
fi
"""
  pre_push = f"""#!/usr/bin/env bash
set -euo pipefail

# PR-tier local gate before push. Full nightly/fault simulation matrix runs in Nightly CI.
{runner_snippet}
"${{TEXSYS[@]}}" check

if [ -f {src_dir}/requirements.json ] || [ -n "$(find {src_dir} -name '*.requirements.json' -print -quit 2>/dev/null)" ]; then
  "${{TEXSYS[@]}}" requirements verify --profile pr
fi
"""
  return {
    ".githooks/pre-commit": pre_commit,
    ".githooks/pre-push": pre_push,
  }


def generate_vscode_mcp_config(root: Path) -> dict[str, Any]:
  """Generate standard .vscode/mcp.json (VS Code / Antigravity MCP server declaration)."""
  root.expanduser().resolve()
  return {
    "servers": {
      "texsys": {
        "type": "stdio",
        "command": "texsys",
        "args": ["mcp", "-p", "${workspaceFolder}"],
        "cwd": "${workspaceFolder}",
      }
    },
    "inputs": [],
  }


def sync_ide_configs(
  root: Path,
  *,
  vscode: bool = True,
  github_actions: bool = False,
  nightly: bool = False,
  git_hooks: bool = False,
  mcp: bool = False,
  force: bool = False,
) -> dict[str, Any]:
  """Write standard cross-IDE and CI configuration files without overwriting unless forced."""
  resolved = root.expanduser().resolve()
  if not resolved.is_dir():
    raise ProjectError(f"Workspace directory does not exist: {resolved}")

  written: list[str] = []
  skipped: list[str] = []

  def write_file(rel_path: str, content: str, *, executable: bool = False) -> None:
    target = resolved / rel_path
    if target.exists() and not force:
      skipped.append(rel_path)
      return
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    if executable:
      target.chmod(0o755)
    written.append(rel_path)

  if vscode:
    write_file(".vscode/tasks.json", json.dumps(generate_vscode_tasks(resolved), ensure_ascii=False, indent=2) + "\n")
    write_file(".vscode/launch.json", json.dumps(generate_vscode_launch(resolved), ensure_ascii=False, indent=2) + "\n")

  if mcp:
    write_file(".vscode/mcp.json", json.dumps(generate_vscode_mcp_config(resolved), ensure_ascii=False, indent=2) + "\n")

  if github_actions:
    write_file(".github/workflows/texsys-verify.yml", generate_github_workflow(resolved))

  if nightly:
    write_file(".github/workflows/texsys-nightly.yml", generate_nightly_workflow(resolved))

  if git_hooks:
    for rel_hook, hook_script in generate_git_hooks(resolved).items():
      write_file(rel_hook, hook_script, executable=True)

  return {"root": str(resolved), "written": written, "skipped": skipped}


# --- Standard JUnit XML Export ---


def write_junit_xml(target: Path, results: tuple[Any, ...], *, suite_name: str = "texsys") -> Path:
  """Write standard JUnit XML for `texsys test` results consumable by GitHub/GitLab/Jenkins."""
  resolved = target.expanduser().resolve()
  resolved.parent.mkdir(parents=True, exist_ok=True)

  testsuites = ET.Element("testsuites", name=suite_name)
  failures = 0
  errors = 0
  skipped = 0
  total = 0

  testsuite = ET.SubElement(testsuites, "testsuite", name=suite_name)

  for item in results:
    item_name = getattr(item, "name", str(item))
    assertions = getattr(item, "assertions", ())
    if assertions:
      for assertion in assertions:
        total += 1
        a_obj = getattr(assertion, "assertion", None)
        metric = getattr(a_obj, "metric", "assertion") if a_obj is not None else "assertion"
        op = getattr(a_obj, "operator", "") if a_obj is not None else ""
        expected = getattr(a_obj, "expected", "") if a_obj is not None else ""
        actual = getattr(assertion, "actual", None)
        status = getattr(assertion, "status", "error")
        tc = ET.SubElement(testsuite, "testcase", classname=item_name, name=f"{metric} {op} {expected}".strip())
        if status == "fail":
          failures += 1
          el = ET.SubElement(tc, "failure", message=f"Expected {metric} {op} {expected}, got {actual}")
          el.text = f"status={status} actual={actual}"
        elif status == "indeterminate":
          skipped += 1
          el = ET.SubElement(tc, "skipped", message=f"Indeterminate result for {metric} (actual={actual})")
          el.text = f"status={status} actual={actual}"
        elif status != "pass":
          errors += 1
          el = ET.SubElement(tc, "error", message=f"Error evaluating {metric}: status={status}")
          el.text = f"status={status} actual={actual}"
    # Keep solver-level failure or missing evidence when no assertion carries that verdict.
    overall = getattr(item, "status", "pass")
    if not assertions or (overall != "pass" and not any(
      getattr(assertion, "status", None) == overall for assertion in assertions
    )):
      total += 1
      status = overall
      tc = ET.SubElement(testsuite, "testcase", classname=suite_name, name=item_name)
      if status == "fail":
        failures += 1
        ET.SubElement(tc, "failure", message=f"{item_name} failed")
      elif status == "indeterminate":
        skipped += 1
        ET.SubElement(tc, "skipped", message=f"{item_name} indeterminate")
      elif status != "pass":
        errors += 1
        ET.SubElement(tc, "error", message=f"{item_name} errored")

  testsuite.set("tests", str(total))
  testsuite.set("failures", str(failures))
  testsuite.set("errors", str(errors))
  testsuite.set("skipped", str(skipped))
  testsuites.set("tests", str(total))
  testsuites.set("failures", str(failures))
  testsuites.set("errors", str(errors))

  tree = ET.ElementTree(testsuites)
  ET.indent(tree, space="  ")
  tree.write(resolved, encoding="utf-8", xml_declaration=True)
  return resolved
