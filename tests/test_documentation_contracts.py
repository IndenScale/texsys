from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]


def test_adr_index_matches_immutable_adr_status() -> None:
  index = (ROOT / "docs/adr/README.md").read_text(encoding="utf-8")
  rows = re.findall(r"^\| \[(\d{4})\]\(([^)]+)\)\s*\|[^\n]*$", index, re.MULTILINE)
  assert len(rows) >= 43
  for number, relative in rows:
    source = (ROOT / "docs/adr" / relative).read_text(encoding="utf-8")
    status = re.search(r"^- 状态：(.+)$", source, re.MULTILINE)
    assert status is not None, relative
    row = next(line for line in index.splitlines() if line.startswith(f"| [{number}]("))
    current = re.match(r"[^（(；，。]+", status.group(1))
    assert current is not None and current.group(0) in row, relative


def test_current_product_pages_do_not_describe_studio_as_web_workspace() -> None:
  product = (ROOT / "website/content/product.mjs").read_text(encoding="utf-8")
  assert "本地网页工作区" not in product
  assert "Electron" in product
