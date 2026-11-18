"""构建或进入用于复现 CLI 与工程测试的 Linux 容器。"""

import argparse
import os
from pathlib import Path
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]
IMAGE = "localhost/texsys-cli-dev"
WORKSPACE = "/workspace/texsys"


def main():
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("action", choices=("build", "shell"))
  parser.add_argument("--podman", default=shutil.which("podman"))
  args = parser.parse_args()
  if not args.podman:
    parser.error("podman is required")
  if args.action == "build":
    command = ["build", "-t", IMAGE, "--build-arg", f"DEV_UID={os.getuid()}",
               "--build-arg", f"DEV_GID={os.getgid()}", str(ROOT / "tools/dev-container")]
  else:
    command = ["run", "--rm", "-it", "--volume", f"{ROOT}:{WORKSPACE}",
               "--volume", "texsys-cli-python:/var/texsys",
               "--volume", f"texsys-cli-node:{WORKSPACE}/node_modules",
               "--volume", "texsys-cli-home:/home/texsys", IMAGE]
  return subprocess.call([args.podman, *command])


if __name__ == "__main__":
  raise SystemExit(main())
