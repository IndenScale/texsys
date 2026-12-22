"""兼容既有初始化入口，只由 Bun 按仓库锁安装依赖。"""

from pathlib import Path
import subprocess


def main() -> int:
  root = Path(__file__).resolve().parents[1]
  if not (root / "bun.lock").is_file():
    raise FileNotFoundError("Missing bun.lock")
  return subprocess.run(
    ["bun", "--bun", "install", "--frozen-lockfile", "--ignore-scripts"], cwd=root, check=False
  ).returncode


if __name__ == "__main__":
  raise SystemExit(main())
