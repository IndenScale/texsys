"""Export all official workspace engineering packages into a static read-only TPM registry."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import tomllib

from texsys.registry import package_details, publish_package

REPO_ROOT = Path(__file__).resolve().parents[1]


def export_static_registry(output_dir: Path, base_url: str | None = None) -> dict[str, object]:
  output_dir = output_dir.expanduser().resolve()
  if output_dir.exists():
    shutil.rmtree(output_dir)
  output_dir.mkdir(parents=True, exist_ok=True)

  package_dirs = sorted(p.parent for p in (REPO_ROOT / "packages").glob("*/texsys.toml"))
  if not package_dirs:
    raise RuntimeError("No packages/*/texsys.toml manifests found to export.")

  published_by_id: dict[tuple[str, str], dict[str, object]] = {}
  for pkg_dir in package_dirs:
    toml_meta = tomllib.loads((pkg_dir / "texsys.toml").read_text(encoding="utf-8"))
    pkg_section = toml_meta.get("package", {})
    if pkg_section.get("kind") not in {"capability", "component"}:
      continue
    result = publish_package(pkg_dir, output_dir)
    for item in result["packages"]:
      identity = (str(item["name"]), str(item["version"]))
      published_by_id[identity] = item

  # Validate every published package is readable via package_details and record sizes/paths.
  records: list[dict[str, object]] = []
  for name, version in sorted(published_by_id):
    details = package_details(output_dir, name, version)
    rel_meta = f"packages/{name}/{version}/package.json"
    rel_archive = f"packages/{name}/{version}/artifact.texpkg"
    archive_file = output_dir / rel_archive
    if not archive_file.is_file():
      raise RuntimeError(f"Missing published archive at {archive_file}")
    item = published_by_id[(name, version)]
    if details["digest"] != item["digest"] or details["archive_digest"] != item["archive_digest"]:
      raise RuntimeError(f"Checksum mismatch after publishing {name}@{version}")

    records.append({
      "name": name,
      "version": version,
      "kind": details.get("kind", ""),
      "capabilities": details.get("capabilities", []),
      "description": details.get("description", ""),
      "digest": details["digest"],
      "archive_digest": details["archive_digest"],
      "archive_size_bytes": archive_file.stat().st_size,
      "dependencies": details.get("dependencies", {}),
      "metadata_path": rel_meta,
      "archive_path": rel_archive,
    })

  index_payload: dict[str, object] = {
    "schema_version": 1,
    "generated_at": datetime.now(timezone.utc).isoformat(),
    "package_count": len(records),
    "packages": records,
  }
  if base_url:
    index_payload["base_url"] = base_url.rstrip("/")

  (output_dir / "index.json").write_text(
    json.dumps(index_payload, ensure_ascii=False, indent=2) + "\n",
    encoding="utf-8",
  )
  return index_payload


def main() -> int:
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument(
    "--output",
    type=Path,
    default=REPO_ROOT / "build" / "static-registry",
    help="Target static registry directory.",
  )
  parser.add_argument(
    "--base-url",
    default=None,
    help="Optional public base URL recorded in index.json metadata.",
  )
  args = parser.parse_args()

  summary = export_static_registry(args.output, args.base_url)
  print(
    json.dumps(
      {
        "output": str(args.output.expanduser().resolve()),
        "package_count": summary["package_count"],
      },
      ensure_ascii=False,
      indent=2,
    )
  )
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
