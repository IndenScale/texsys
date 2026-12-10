"""Build the headless TexSys Harbor evaluation base image using Docker or Podman."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCKERFILE = REPO_ROOT / "benchmarks" / "harbor" / "base" / "Dockerfile"
DEFAULT_TAG = "texsys-harbor-base:0.1.0"


def detect_container_engine(preferred: str | None = None) -> str:
  """Pick an available container CLI whose daemon/machine is running."""
  candidates = [preferred] if preferred else ["docker", "podman"]
  for engine in candidates:
    if not engine or shutil.which(engine) is None:
      continue
    probe = subprocess.run([engine, "info"], capture_output=True, text=True, check=False)
    if probe.returncode == 0:
      return engine
  raise RuntimeError("No running container engine found (checked docker, podman).")


def stage_build_context(dest: Path) -> None:
  """Copy only minimal Python/package sources so the container build context stays lean."""
  for filename in ("pyproject.toml", "uv.lock", "README.md"):
    shutil.copy2(REPO_ROOT / filename, dest / filename)
  shutil.copy2(DOCKERFILE, dest / "Dockerfile")

  ignore = shutil.ignore_patterns(
    "__pycache__",
    "*.pyc",
    ".pytest_cache",
    "node_modules",
    "build",
    ".texsys",
    ".DS_Store",
  )
  shutil.copytree(REPO_ROOT / "src", dest / "src", ignore=ignore)
  shutil.copytree(REPO_ROOT / "packages", dest / "packages", ignore=ignore)


def _build_proxy_args(engine: str) -> list[str]:
  """Rewrite loopback proxy env vars so container builds can reach a host proxy cleanly."""
  args: list[str] = []
  host_alias = "host.containers.internal" if engine == "podman" else "host.docker.internal"
  for key in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy", "NO_PROXY", "no_proxy"):
    val = os.environ.get(key)
    if not val:
      continue
    rewritten = val.replace("127.0.0.1", host_alias).replace("localhost", host_alias)
    args.extend(["--build-arg", f"{key}={rewritten}"])
  return args


def build_base_image(tag: str = DEFAULT_TAG, engine: str | None = None) -> str:
  """Build the Harbor base image and return the selected container engine."""
  chosen = detect_container_engine(engine)
  with tempfile.TemporaryDirectory(prefix="texsys-harbor-ctx-") as tmpdir:
    ctx = Path(tmpdir)
    stage_build_context(ctx)
    cmd = [chosen, "build", *_build_proxy_args(chosen), "-t", tag, "-f", str(ctx / "Dockerfile"), str(ctx)]
    subprocess.run(cmd, check=True)
  return chosen


def main(argv: list[str] | None = None) -> int:
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--tag", default=DEFAULT_TAG, help=f"OCI image tag (default: {DEFAULT_TAG})")
  parser.add_argument("--engine", choices=["docker", "podman"], default=None)
  args = parser.parse_args(argv)
  try:
    used = build_base_image(tag=args.tag, engine=args.engine)
  except Exception as error:
    print(f"build_base_image failed: {error}", file=sys.stderr)
    return 1
  print(f"Built {args.tag} using {used}.")
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
