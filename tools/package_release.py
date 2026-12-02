"""Build and bundle all standalone distributable artifacts for a TexSys release."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import zipfile

TOOLS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TOOLS_DIR.parent
if str(TOOLS_DIR) not in sys.path:
  sys.path.insert(0, str(TOOLS_DIR))

from build_portable_python import build_portable_python, build_wheelhouse  # noqa: E402
from export_static_registry import export_static_registry  # noqa: E402


def _node_platform_arch() -> tuple[str, str]:
  plat = {"darwin": "darwin", "linux": "linux", "win32": "win32"}.get(sys.platform, sys.platform)
  machine = platform.machine().lower()
  arch_map = {
    "x86_64": "x64",
    "amd64": "x64",
    "arm64": "arm64",
    "aarch64": "arm64",
  }
  return plat, arch_map.get(machine, machine)


def _sha256_file(path: Path) -> str:
  digest = hashlib.sha256()
  with path.open("rb") as handle:
    for chunk in iter(lambda: handle.read(1024 * 1024), b""):
      digest.update(chunk)
  return digest.hexdigest()


def _create_tar_gz_from_dir(source_dir: Path, dest_tar_gz: Path, arc_prefix: str = "") -> None:
  if dest_tar_gz.exists():
    dest_tar_gz.unlink()
  with tarfile.open(dest_tar_gz, "w:gz") as tar:
    for item in sorted(source_dir.rglob("*")):
      rel = item.relative_to(source_dir).as_posix()
      arcname = f"{arc_prefix}/{rel}".lstrip("/") if arc_prefix else rel
      tar.add(item, arcname=arcname, recursive=False)


def _package_desktop_archive(built_dir: Path, version: str, output_dir: Path) -> Path:
  plat, arch = _node_platform_arch()
  if plat == "darwin":
    app_bundle = built_dir / "Tex Studio.app"
    if not app_bundle.is_dir():
      raise RuntimeError(f"Expected macOS app bundle at {app_bundle}")
    dmg_name = f"Tex-Studio-{version}-darwin-{arch}.dmg"
    dmg_path = output_dir / dmg_name
    if dmg_path.exists():
      dmg_path.unlink()
    with tempfile.TemporaryDirectory(prefix="texsys-dmg-stage-") as stage_raw:
      stage_dir = Path(stage_raw)
      staged_app = stage_dir / "Tex Studio.app"
      subprocess.run(["/usr/bin/ditto", str(app_bundle), str(staged_app)], check=True)
      os.symlink("/Applications", stage_dir / "Applications")
      subprocess.run(
        [
          "/usr/bin/hdiutil",
          "create",
          "-volname",
          f"Tex Studio {version}",
          "-srcfolder",
          str(stage_dir),
          "-ov",
          "-format",
          "UDZO",
          str(dmg_path),
        ],
        check=True,
      )
    return dmg_path

  if plat == "linux":
    archive_path = output_dir / f"Tex-Studio-{version}-linux-{arch}.tar.gz"
    _create_tar_gz_from_dir(built_dir, archive_path, arc_prefix=f"Tex-Studio-{version}-linux-{arch}")
    return archive_path

  if plat == "win32":
    zip_path = output_dir / f"Tex-Studio-{version}-win32-{arch}.zip"
    if zip_path.exists():
      zip_path.unlink()
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
      for item in sorted(built_dir.rglob("*")):
        rel = item.relative_to(built_dir).as_posix()
        arcname = f"Tex-Studio-{version}-win32-{arch}/{rel}"
        if item.is_dir():
          continue
        zf.write(item, arcname=arcname)
    return zip_path

  raise RuntimeError(f"Unsupported desktop packaging platform: {plat}")


def main() -> int:
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--output", type=Path, default=None, help="Release output directory.")
  parser.add_argument("--skip-desktop", action="store_true", help="Skip standalone desktop packaging.")
  parser.add_argument("--skip-registry", action="store_true", help="Skip static TPM registry export.")
  parser.add_argument("--skip-vsix", action="store_true", help="Skip VS Code VSIX build.")
  parser.add_argument("--skip-cli", action="store_true", help="Skip CLI wheelhouse archive.")
  args = parser.parse_args()

  uv_bin = shutil.which("uv")
  bun_bin = shutil.which("bun")
  node_bin = shutil.which("node")
  npm_bin = shutil.which("npm")
  if not uv_bin:
    raise RuntimeError("'uv' is required.")

  root_toml = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
  version = str(root_toml["project"]["version"])
  output_dir = (args.output or (REPO_ROOT / "build" / "release" / f"v{version}")).expanduser().resolve()
  output_dir.mkdir(parents=True, exist_ok=True)

  produced_files: list[Path] = []

  with tempfile.TemporaryDirectory(prefix="texsys-release-work-") as work_raw:
    work_dir = Path(work_raw)

    # 1. Build shared wheelhouse if CLI bundle or standalone desktop is enabled.
    wheelhouse_dir = work_dir / "wheelhouse"
    if not args.skip_cli or not args.skip_desktop:
      packages, _, _ = build_wheelhouse(uv_bin, wheelhouse_dir)
      (wheelhouse_dir / "manifest.json").write_text(
        json.dumps(
          {
            "schema_version": 1,
            "version": version,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "packages": packages,
          },
          ensure_ascii=False,
          indent=2,
        )
        + "\n",
        encoding="utf-8",
      )
      if not args.skip_cli:
        cli_bundle = output_dir / f"texsys-cli-{version}-wheels.tar.gz"
        _create_tar_gz_from_dir(wheelhouse_dir, cli_bundle)
        produced_files.append(cli_bundle)

    # 2. Build & copy VS Code VSIX extension.
    if not args.skip_vsix:
      js_bin = bun_bin or node_bin
      if not js_bin:
        raise RuntimeError("'bun' or 'node' is required to build the VS Code VSIX extension.")
      subprocess.run([js_bin, "integrations/vscode/build.mjs"], cwd=REPO_ROOT, check=True)
      subprocess.run([js_bin, "integrations/vscode/package-vsix.mjs"], cwd=REPO_ROOT, check=True)
      vsix_src = REPO_ROOT / "integrations" / "vscode" / "build" / f"texsys-vscode-{version}.vsix"
      if not vsix_src.is_file():
        raise RuntimeError(f"Expected VSIX at {vsix_src}")
      vsix_dest = output_dir / vsix_src.name
      shutil.copy2(vsix_src, vsix_dest)
      produced_files.append(vsix_dest)

    # 3. Build standalone Tex Studio desktop bundle with embedded portable Python.
    if not args.skip_desktop:
      if not bun_bin and not npm_bin:
        raise RuntimeError("'bun' or 'npm' is required to package Tex Studio.")
      portable_py_dir = work_dir / "python-runtime"
      build_portable_python(portable_py_dir, wheelhouse_dir, skip_wheels=True)
      pkg_cmd = (
        [bun_bin, "run", "--cwd", "desktop", "package:standalone", "--"]
        if bun_bin
        else [npm_bin, "--prefix", "desktop", "run", "package:standalone", "--"]
      )
      subprocess.run(
        [*pkg_cmd, f"--python-runtime={portable_py_dir}"],
        cwd=REPO_ROOT,
        check=True,
      )
      plat, arch = _node_platform_arch()
      built_desktop_dir = REPO_ROOT / "desktop" / "build" / f"{plat}-{arch}"
      desktop_archive = _package_desktop_archive(built_desktop_dir, version, output_dir)
      produced_files.append(desktop_archive)

    # 4. Export static TPM registry directory & archive.
    if not args.skip_registry:
      reg_dir = output_dir / "registry"
      export_static_registry(reg_dir)
      reg_tar = output_dir / f"texsys-tpm-registry-{version}.tar.gz"
      _create_tar_gz_from_dir(reg_dir, reg_tar, arc_prefix="registry")
      produced_files.append(reg_tar)

  # 5. Copy standalone installer scripts.
  for script_name in ("install.sh", "install.ps1"):
    src_script = REPO_ROOT / "docs-site" / "public" / script_name
    if src_script.is_file():
      dest_script = output_dir / script_name
      shutil.copy2(src_script, dest_script)
      produced_files.append(dest_script)

  # 6. Emit SHA256SUMS.txt and release-assets.json.
  assets_meta: list[dict[str, object]] = []
  sum_lines: list[str] = []
  for artifact in sorted(produced_files, key=lambda p: p.name):
    sha = _sha256_file(artifact)
    size_bytes = artifact.stat().st_size
    sum_lines.append(f"{sha}  {artifact.name}")
    assets_meta.append({
      "filename": artifact.name,
      "size_bytes": size_bytes,
      "sha256": sha,
    })

  (output_dir / "SHA256SUMS.txt").write_text("\n".join(sum_lines) + "\n", encoding="utf-8")
  summary = {
    "schema_version": 1,
    "version": version,
    "generated_at": datetime.now(timezone.utc).isoformat(),
    "output_dir": str(output_dir),
    "assets": assets_meta,
  }
  (output_dir / "release-assets.json").write_text(
    json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
    encoding="utf-8",
  )
  print(json.dumps(summary, ensure_ascii=False, indent=2))
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
