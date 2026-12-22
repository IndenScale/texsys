"""Read a whole source lot with section-aware inventories. Keep the existing design, verifier, proof, and task format."""

from __future__ import annotations
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "standby")]
import service  # noqa:E402
from service import (  # noqa: E402, F401
  lib,
  lots,
  raw,
  read_schedule,
  observe,
  packet,
  recipe,
  judge,
  prompt,
  equivalence,
  solve,
  kernel,
  proof,
)
import inventory as scoped_inventory  # noqa:E402
import paragraphs  # noqa:E402
import balances  # noqa:E402
import parts  # noqa:E402
import corroboration  # noqa:E402
from texsys.environments.contracts import Outside, require  # noqa:E402


SCOPE = dict(service.SCOPE, version="17.0.0")


def dependencies():
  required = service.dependencies()
  for module in [service, paragraphs, parts, balances, scoped_inventory, corroboration]:
    path = Path(module.__file__).resolve()
    required["support"][path.relative_to(lib.ROOT).as_posix()] = lib.file_sha(path)
  return required


def extract_set(documents):
  require(1 <= len(documents) <= 3 and sum(d.size for d in documents) <= 32 * 1024**2, "dossier_budget")
  html = []
  pdfs = []
  for d in documents:
    raw_bytes = d.read(read_schedule.CAP)
    (pdfs if raw_bytes.startswith(b"%PDF-") else html).append((d.seal, raw_bytes))
  require(len(html) == 1, "one_source_page")
  seal, page = html[0]
  try:
    observed, evidence = scoped_inventory.authority(page, pdfs) if pdfs else paragraphs.electrical(page)
  except (read_schedule.pdfium.PdfiumError, UnicodeError) as e:
    raise Outside("unreadable_document") from e
  rec = dict(
    page=seal,
    members=sorted(d.seal for d in documents),
    evidence=evidence,
    boundary=observed["boundary"],
    facts=lib.fingerprint(observed),
  )
  return rec, [(lib.fingerprint(rec), dict(observed=observed, trace=rec))]


if __name__ == "__main__":
  raise SystemExit(lots.cli(sys.modules[__name__]))
