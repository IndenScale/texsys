"""Check the frozen SDL and headless implementation without importing the candidate kernel."""

from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def inventory(root: Path) -> list[str]:
  kernel = root / "src/texsys"
  files = []
  for path in kernel.rglob("*"):
    parts = path.relative_to(kernel).parts
    if parts[0] == "studio" or "__pycache__" in parts or path.name == ".DS_Store":
      continue
    if path.is_symlink():
      raise ValueError(f"Unexpected link in frozen kernel: {path}")
    if path.is_file():
      files.append(path)
  files.extend((root / "spec/sdl").glob("0[0-6]-*.md"))
  files.extend((root / "spec/build").glob("0[0-2]-*.md"))
  return [
    f"{sha256(path.read_bytes()).hexdigest()}  {path.relative_to(root).as_posix()}"
    for path in sorted(files)
  ]


def test_frozen_kernel():
  expected = (ROOT / "spec/kernel.lock").read_text(encoding="utf-8").splitlines()
  assert expected and inventory(ROOT) == expected, "SDL 或内核与冻结基线不一致，见 docs/adr/README.md"


def test_inventory_boundary(tmp_path):
  source = tmp_path / "src/texsys/formal.py"
  source.parent.mkdir(parents=True)
  source.write_text("original")
  baseline = inventory(tmp_path)
  assert len(baseline) == 1
  for name in ("packages/electrical/solver.py", "benchmarks/grader.py", "spec/sdl/08-power.md",
               "src/texsys/studio/app.py", "src/texsys/__pycache__/formal.pyc"):
    path = tmp_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()
  assert inventory(tmp_path) == baseline
  for name in ("src/texsys/new.py", "spec/sdl/06-text-syntax.md", "spec/build/02-hooks.md"):
    path = tmp_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()
    assert len(inventory(tmp_path)) == 2
    path.unlink()
  source.write_text("changed")
  assert inventory(tmp_path) != baseline
  source.unlink()
  assert inventory(tmp_path) == []


if __name__ == "__main__":
  print(*inventory(ROOT), sep="\n")
