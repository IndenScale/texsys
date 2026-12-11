"""AST and packaging architecture boundary guards for the TexSys kernel."""

from __future__ import annotations

import ast
from pathlib import Path
import tomllib

REPO = Path(__file__).resolve().parents[1]
SRC_TEXSYS = REPO / "src" / "texsys"

CORE_KERNEL_MODULES = (
  "project.py",
  "status.py",
  "evidence.py",
  "formal.py",
  "dependencies.py",
  "execution.py",
  "targets.py",
  "build_records.py",
  "providers.py",
)

FORBIDDEN_PRESENTATION_PREFIXES = (
  "texsys.cli",
  "texsys.mcp_server",
  "texsys.lsp",
  "texsys.studio",
  "texsys.visual_diagnostics",
)

SHOWCASE_MODULES = (
  "texsys_showcase",
  "satellite_twin",
  "trace_animation",
  "promo_renderer",
  "blender_scene_utils",
)


def _iter_kernel_imports(path: Path) -> list[str]:
  tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
  modules: list[str] = []
  for node in ast.walk(tree):
    if isinstance(node, ast.Import):
      modules.extend(alias.name for alias in node.names)
    elif isinstance(node, ast.ImportFrom) and node.module:
      modules.append(node.module)
  return modules


def test_kernel_has_no_reverse_package_imports() -> None:
  offenders: list[str] = []
  for path in sorted(SRC_TEXSYS.rglob("*.py")):
    for mod in _iter_kernel_imports(path):
      if mod == "texsys_*" or mod.startswith("texsys_"):
        offenders.append(f"{path.relative_to(REPO)} -> {mod}")
  assert not offenders, f"src/texsys must not directly import workspace packages: {offenders}"


def test_kernel_has_no_packages_sys_path_hacks() -> None:
  offenders: list[str] = []
  for path in sorted(SRC_TEXSYS.rglob("*.py")):
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))
    for node in ast.walk(tree):
      if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in {"insert", "append"}
        and isinstance(node.func.value, ast.Attribute)
        and isinstance(node.func.value.value, ast.Name)
        and node.func.value.value.id == "sys"
        and node.func.value.attr == "path"
      ):
        snippet = ast.get_source_segment(source, node) or ""
        if "packages" in snippet:
          offenders.append(f"{path.relative_to(REPO)}:{node.lineno}: {snippet}")
  assert not offenders, f"src/texsys must not inject packages/ into sys.path: {offenders}"


def test_kernel_has_no_showcase_coupling() -> None:
  import_offenders: list[str] = []
  literal_offenders: list[str] = []
  for path in sorted(SRC_TEXSYS.rglob("*.py")):
    for mod in _iter_kernel_imports(path):
      if any(mod == s or mod.startswith(f"{s}.") or s in mod.split(".") for s in SHOWCASE_MODULES):
        import_offenders.append(f"{path.relative_to(REPO)} -> {mod}")
    source = path.read_text(encoding="utf-8")
    if "COLOSSUS2" in source:
      literal_offenders.append(str(path.relative_to(REPO)))
  assert not import_offenders, f"src/texsys must not import showcase modules: {import_offenders}"
  assert not literal_offenders, f"src/texsys must not embed showcase scenes: {literal_offenders}"


def test_core_kernel_modules_do_not_import_presentation_layers() -> None:
  offenders: list[str] = []
  for filename in CORE_KERNEL_MODULES:
    path = SRC_TEXSYS / filename
    assert path.is_file(), f"Missing core module: {path}"
    for mod in _iter_kernel_imports(path):
      if any(mod == prefix or mod.startswith(f"{prefix}.") for prefix in FORBIDDEN_PRESENTATION_PREFIXES):
        offenders.append(f"{path.relative_to(REPO)} -> {mod}")
  assert not offenders, f"Core kernel modules must stay decoupled from CLI/MCP/LSP/Studio: {offenders}"


def test_studio_frontend_is_excluded_from_python_wheel() -> None:
  pyproject = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))
  package_data = pyproject["tool"]["setuptools"]["package-data"]["texsys"]
  assert not any("studio" in item for item in package_data), (
    f"pyproject.toml package-data must not bundle Studio assets: {package_data}"
  )
  assert not (SRC_TEXSYS / "assets" / "studio").exists()
  assert (REPO / "studio" / "host.tsx").is_file()
