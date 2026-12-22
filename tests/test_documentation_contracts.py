from pathlib import Path
import re
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]


def test_adr_is_a_single_document() -> None:
  directory = ROOT / "docs/adr"
  assert list(directory.rglob("*.md")) == [directory / "README.md"]


def test_package_documentation_is_self_contained() -> None:
  packages = ROOT / "packages"
  for doc in packages.rglob("*.md"):
    root = packages if doc.parent == packages else packages / doc.relative_to(packages).parts[0]
    text = doc.read_text(encoding="utf-8")
    assert not re.search(r"ADR-\d+|github\.com/indenscale/texsys\b|indenscale\.github\.io/texsys/", text, re.I), doc
    for path in re.findall(r"(?<![\w/])(?:docs|spec|examples|packages)/[\w./-]+", text):
      assert (root / path).exists(), (doc, path)
    for link in re.findall(r"\]\(([^)\s]+)", text):
      url = urlsplit(link)
      if url.scheme or url.netloc or not url.path:
        continue
      target = (doc.parent / unquote(url.path)).resolve()
      assert target.is_relative_to(root) and target.exists(), (doc, link)


def test_current_product_pages_do_not_describe_studio_as_web_workspace() -> None:
  product = (ROOT / "website/content/product.mjs").read_text(encoding="utf-8")
  assert "本地网页工作区" not in product
  assert "Electron" in product
