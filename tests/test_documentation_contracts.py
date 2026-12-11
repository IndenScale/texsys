from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]


def test_adr_index_matches_immutable_adr_status() -> None:
  adr_dir = ROOT / "docs/adr"
  index = (adr_dir / "README.md").read_text(encoding="utf-8")
  rows = re.findall(r"^\| \[(\d{4})\]\(([^)]+)\)\s*\|[^\n]*$", index, re.MULTILINE)
  assert len(rows) >= 10
  indexed_files = {relative for _, relative in rows}
  actual_files = {path.name for path in adr_dir.glob("[0-9][0-9][0-9][0-9]-*.md")}
  assert indexed_files == actual_files
  for number, relative in rows:
    source = (adr_dir / relative).read_text(encoding="utf-8")
    status = re.search(r"^- 状态：(.+)$", source, re.MULTILINE)
    assert status is not None, relative
    row = next(line for line in index.splitlines() if line.startswith(f"| [{number}]("))
    current = re.match(r"[^（(；，。]+", status.group(1))
    assert current is not None and current.group(0) in row, relative


def test_current_product_pages_do_not_describe_studio_as_web_workspace() -> None:
  product = (ROOT / "website/content/product.mjs").read_text(encoding="utf-8")
  assert "本地网页工作区" not in product
  assert "Electron" in product
