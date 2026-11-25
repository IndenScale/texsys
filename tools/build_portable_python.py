"""Build a self-contained, relocatable Python 3.12 runtime with locked texsys wheels."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import tomllib

REPO_ROOT = Path(__file__).resolve().parents[1]
PRUNE_STDLIB_DIRS = ("test", "idlelib", "turtledemo")


def _clean_env() -> dict[str, str]:
  env = dict(os.environ)
  env.pop("VIRTUAL_ENV", None)
  env.pop("PYTHONPATH", None)
  env["PYTHONNOUSERSITE"] = "1"
  return env


def _discover_workspace_packages() -> list[str]:
  root_meta = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
  names = [str(root_meta["project"]["name"])]
  for pkg_toml in sorted((REPO_ROOT / "packages").glob("*/pyproject.toml")):
    meta = tomllib.loads(pkg_toml.read_text(encoding="utf-8"))
    names.append(str(meta["project"]["name"]))
  return names


def _find_standalone_python_root(uv_bin: str) -> Path:
  result = subprocess.run(
    [uv_bin, "python", "find", "--no-project", "--managed-python", "3.12"],
    cwd=tempfile.gettempdir(),
    env=_clean_env(),
    capture_output=True,
    text=True,
    check=False,
  )
  if result.returncode != 0 or not result.stdout.strip():
    raise RuntimeError(
      f"Unable to locate uv-managed Python 3.12 standalone distribution: {result.stderr.strip()}"
    )
  exe = Path(result.stdout.strip()).resolve()
  if exe.parent.name in {"bin", "Scripts"}:
    root = exe.parent.parent
  else:
    root = exe.parent
  if not (root / "lib").is_dir() and not (root / "Lib").is_dir():
    raise RuntimeError(f"Unexpected standalone Python directory layout at {root}")
  return root


def _copy_standalone_python(source_root: Path, output_dir: Path) -> None:
  if output_dir.exists():
    shutil.rmtree(output_dir)
  output_dir.parent.mkdir(parents=True, exist_ok=True)
  shutil.copytree(source_root, output_dir, symlinks=True)

  stdlib_candidates = [output_dir / "lib" / "python3.12", output_dir / "Lib"]
  for stdlib in stdlib_candidates:
    if not stdlib.is_dir():
      continue
    for prune_name in PRUNE_STDLIB_DIRS:
      target = stdlib / prune_name
      if target.is_dir():
        shutil.rmtree(target)
    ext_managed = stdlib / "EXTERNALLY-MANAGED"
    if ext_managed.is_file():
      ext_managed.unlink()


def _target_python(output_dir: Path) -> Path:
  candidates = (
    [output_dir / "python.exe", output_dir / "Scripts" / "python.exe"]
    if os.name == "nt"
    else [output_dir / "bin" / "python3", output_dir / "bin" / "python"]
  )
  for cand in candidates:
    if cand.exists():
      return cand
  raise RuntimeError(f"Packaged Python executable not found inside {output_dir}")


def _target_texsys(output_dir: Path) -> Path:
  candidates = (
    [output_dir / "Scripts" / "texsys.exe", output_dir / "bin" / "texsys.exe"]
    if os.name == "nt"
    else [output_dir / "bin" / "texsys"]
  )
  for cand in candidates:
    if cand.exists():
      return cand
  raise RuntimeError(f"Packaged texsys CLI executable not found inside {output_dir}")


def build_wheelhouse(uv_bin: str, wheelhouse_dir: Path) -> tuple[list[str], Path, Path]:
  packages = _discover_workspace_packages()
  wheelhouse_dir.mkdir(parents=True, exist_ok=True)
  wheels_dir = wheelhouse_dir / "wheels"
  subprocess.run(
    [
      uv_bin,
      "build",
      "--wheel",
      "--all-packages",
      "--clear",
      "--no-create-gitignore",
      "-o",
      str(wheels_dir),
    ],
    cwd=REPO_ROOT,
    check=True,
  )

  constraints_path = wheelhouse_dir / "constraints.txt"
  subprocess.run(
    [
      uv_bin,
      "export",
      "--locked",
      "--all-packages",
      "--no-dev",
      "--no-group",
      "docs-lint",
      "--no-hashes",
      "--no-emit-workspace",
      "--no-header",
      "--no-annotate",
      "-o",
      str(constraints_path),
    ],
    cwd=REPO_ROOT,
    check=True,
  )

  packages_path = wheelhouse_dir / "packages.txt"
  packages_path.write_text("\n".join(packages) + "\n", encoding="utf-8")
  return packages, constraints_path, packages_path


def _rewrite_posix_shebangs(output_dir: Path) -> int:
  if os.name == "nt":
    return 0
  bin_dir = output_dir / "bin"
  if not bin_dir.is_dir():
    return 0
  rewritten = 0
  relocatable_header = "#!/bin/sh\n'''exec' \"$(dirname \"$0\")/python3\" \"$0\" \"$@\"\n' '''\n"
  for entry in bin_dir.iterdir():
    if entry.is_symlink() or not entry.is_file():
      continue
    if entry.name.startswith("python"):
      continue
    raw = entry.read_bytes()
    if not raw.startswith(b"#!"):
      continue
    first_nl = raw.find(b"\n")
    if first_nl == -1:
      continue
    first_line = raw[:first_nl].decode("utf-8", errors="ignore")
    if "python" not in first_line.lower():
      continue
    rest = raw[first_nl + 1 :].decode("utf-8")
    entry.write_text(relocatable_header + rest, encoding="utf-8")
    entry.chmod(0o755)
    rewritten += 1
  return rewritten


def _verify_no_workspace_references(output_dir: Path) -> None:
  repo_str = str(REPO_ROOT)
  for pth_file in output_dir.rglob("*.pth"):
    content = pth_file.read_text(encoding="utf-8", errors="ignore")
    if repo_str in content:
      raise RuntimeError(f"Non-relocatable workspace path leaked in {pth_file}: {content.strip()}")
  for direct_url in output_dir.rglob("direct_url.json"):
    content = direct_url.read_text(encoding="utf-8", errors="ignore")
    if '"editable": true' in content or repo_str in content:
      raise RuntimeError(f"Editable or source-bound install leaked in {direct_url}: {content.strip()}")


def _smoke_verify_runtime(output_dir: Path) -> dict[str, object]:
  py = _target_python(output_dir)
  texsys_bin = _target_texsys(output_dir)
  env = _clean_env()

  ver_res = subprocess.run(
    [str(texsys_bin), "--version"],
    cwd=tempfile.gettempdir(),
    env=env,
    capture_output=True,
    text=True,
    check=False,
  )
  if ver_res.returncode != 0:
    raise RuntimeError(f"Bundled texsys --version failed: {ver_res.stderr or ver_res.stdout}")

  import_check = (
    "import json, sys; "
    "import texsys, texsys.studio.sidecar, pxr, numpy, scipy, ezdxf, ifcopenshell, "
    "texsys_studio_hvac, texsys_studio_rack_planner; "
    "from importlib.metadata import entry_points, version; "
    "eps = sorted(ep.name for ep in entry_points(group='texsys.studio')); "
    "assert 'hvac' in eps and 'rack-planner' in eps, f'Missing studio plugins: {eps}'; "
    "print(json.dumps({'python': sys.version.split()[0], 'texsys': version('texsys'), 'studio_plugins': eps}))"
  )
  mod_res = subprocess.run(
    [str(py), "-I", "-c", import_check],
    cwd=tempfile.gettempdir(),
    env=env,
    capture_output=True,
    text=True,
    check=False,
  )
  if mod_res.returncode != 0:
    raise RuntimeError(f"Bundled Python smoke check failed: {mod_res.stderr or mod_res.stdout}")

  info = json.loads(mod_res.stdout.strip())

  # Confirm dev-only packages were excluded.
  dev_res = subprocess.run(
    [str(py), "-I", "-c", "import importlib.util; print([m for m in ('lingua', 'pytest', 'ruff') if importlib.util.find_spec(m)])"],
    cwd=tempfile.gettempdir(),
    env=env,
    capture_output=True,
    text=True,
    check=True,
  )
  if dev_res.stdout.strip() != "[]":
    raise RuntimeError(f"Dev-only packages leaked into portable runtime: {dev_res.stdout.strip()}")

  return info


def build_portable_python(output_dir: Path, wheelhouse_dir: Path | None, skip_wheels: bool) -> dict[str, object]:
  uv_bin = shutil.which("uv")
  if not uv_bin:
    raise RuntimeError("'uv' executable is required to build the portable Python runtime.")

  output_dir = output_dir.expanduser().resolve()
  temp_wh: tempfile.TemporaryDirectory[str] | None = None
  if wheelhouse_dir is None:
    temp_wh = tempfile.TemporaryDirectory(prefix="texsys-wheelhouse-")
    wh_path = Path(temp_wh.name)
  else:
    wh_path = wheelhouse_dir.expanduser().resolve()

  try:
    if skip_wheels:
      packages_file = wh_path / "packages.txt"
      constraints_path = wh_path / "constraints.txt"
      if not packages_file.is_file() or not constraints_path.is_file() or not (wh_path / "wheels").is_dir():
        raise RuntimeError(f"Incomplete pre-built wheelhouse at {wh_path}")
      packages = [line.strip() for line in packages_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    else:
      packages, constraints_path, _ = build_wheelhouse(uv_bin, wh_path)

    source_root = _find_standalone_python_root(uv_bin)
    _copy_standalone_python(source_root, output_dir)
    target_py = _target_python(output_dir)

    subprocess.run(
      [
        uv_bin,
        "pip",
        "install",
        "--python",
        str(target_py),
        "--find-links",
        str(wh_path / "wheels"),
        "--constraints",
        str(constraints_path),
        "--no-sources",
        "--reinstall",
        "--break-system-packages",
        *packages,
      ],
      cwd=tempfile.gettempdir(),
      env=_clean_env(),
      check=True,
    )

    rewritten = _rewrite_posix_shebangs(output_dir)
    _verify_no_workspace_references(output_dir)
    smoke_info = _smoke_verify_runtime(output_dir)

    texsys_bin = _target_texsys(output_dir)
    manifest = {
      "schema_version": 1,
      "created_at": datetime.now(timezone.utc).isoformat(),
      "platform": sys.platform,
      "arch": platform.machine(),
      "python_version": smoke_info["python"],
      "texsys_version": smoke_info["texsys"],
      "studio_plugins": smoke_info["studio_plugins"],
      "python_executable": target_py.relative_to(output_dir).as_posix(),
      "texsys_executable": texsys_bin.relative_to(output_dir).as_posix(),
      "shebangs_rewritten": rewritten,
      "workspace_packages": packages,
    }
    (output_dir / "python-runtime-manifest.json").write_text(
      json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
      encoding="utf-8",
    )
    return manifest
  finally:
    if temp_wh is not None:
      temp_wh.cleanup()


def main() -> int:
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--output", required=True, type=Path, help="Output directory for portable Python runtime.")
  parser.add_argument("--wheelhouse", type=Path, default=None, help="Directory for built workspace wheels and constraints.")
  parser.add_argument("--skip-wheels", action="store_true", help="Reuse an existing --wheelhouse without rebuilding.")
  args = parser.parse_args()

  manifest = build_portable_python(args.output, args.wheelhouse, args.skip_wheels)
  print(json.dumps(manifest, ensure_ascii=False, indent=2))
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
