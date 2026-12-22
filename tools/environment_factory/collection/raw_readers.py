"""One observation per distinct content and reader. No solver or answer is accepted from source media."""

from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
import subprocess

from file_policy import (
  ROUTES,
  HERE,
  PATHS,
  file_sha,
  fingerprint,
  check,
  classify,
  key_sites,
  portable_views,
  board,
  sheets,
  pages,
  traced,
)

Missing = key_sites.handed.Missing
require = key_sites.handed.require
sensor = classify.sensing
TIMEOUTS = ("timeout", "export_failed")


def stamp(policy):
  # Reading does not depend on grouping, task names or optimization. All sensor code, adapters,
  # base classifiers and their locked distributions participate, including this dispatcher.
  return fingerprint(
    dict(
      registry=file_sha(PATHS),
      source={p.name: file_sha(p) for p in (Path(__file__), HERE / "file_policy.py", HERE / "paths.toml")},
      components={n: policy[n] for n in ("native", "profile", "visible", "portfolio")},
    )
  )


def keyboard(src, key, context):
  require(src.stat().st_size <= sensor.LIMITS["max_json_bytes"], "json_size")
  raw = sensor.decode(src.read_bytes())
  require(type(raw) is dict, "missing_layouts")
  kind = sensor.choose_json(raw)
  require(kind in ("qmk", "unrecognized"), "different_or_ambiguous_format")
  layouts = sensor.safe_keys(raw)
  require(kind == "qmk" or all(name == "LAYOUT" or name.startswith("LAYOUT_") for name in layouts), "unknown_identity")
  require(not raw.get("parse_errors") and not raw.get("parse_warnings"), "firmware_warnings")
  lim = ROUTES["limits"]
  require(len(layouts) <= lim["layouts"], "layout_count")
  dims, direct = sensor.size_from_declaration(raw)
  indices = []
  for box in layouts.values():
    require(type(box) is dict and type(box.get("layout")) is list and 3 <= len(box["layout"]) <= 256, "layout_size")
    for site in box["layout"]:
      require(type(site) is dict and "x" in site and "y" in site, "missing_position")
      p = site.get("matrix")
      require(type(p) is list and len(p) == 2 and all(type(v) is int and 0 <= v < 128 for v in p), "matrix_address")
      indices.append(p)
  require(0 < len(indices) <= lim["switches"], "switch_limit")
  span = dims or [1 + max(p[i] for p in indices) for i in (0, 1)]
  require(all(1 <= s <= 128 for s in span), "matrix_dimensions")
  split = raw.get("split", {}).get("enabled", False)
  require(all(i < span[0] and j < span[1] for i, j in indices), "matrix_address")
  declared = raw.get("matrix_pins", {})
  if direct:
    for i, j in indices:
      value = direct[i % len(direct)][j]
      require(type(value) is str and value.strip() == value and value not in ("", "NO_PIN"), "unassigned_direct")
  # Reduce to the inputs actually read. Preserve absence of bank evidence.
  meta = dict(
    layouts=layouts,
    matrix_size=dict(zip(("rows", "cols"), span, strict=True)),
    split=dict(enabled=split),
    matrix_pins=declared,
  )
  _, choices, refused = key_sites.handed.v.layouts(meta)
  require(choices and not refused, "unreadable_variant" if not refused else sorted(refused.values())[0])
  return dict(
    status="pass",
    meta=meta,
    extent="declared" if dims else "minimum_index_span",
    variant_count=len(choices),
    pairing=bool(dims) or not split,
    wiring="direct" if direct else ("banks" if declared.get("rows") else "unspecified"),
  )


def outline(src, key, context):
  base = src.parent / "contours"
  base.mkdir()
  core = context["profile"]["reader"]
  receipt, _ = board.bridge.measure(base, key, src, core)
  _, geometry, _ = board.verify((base, key, receipt, core))
  if geometry["status"] != "pass":
    return dict(status=geometry["status"], reason=geometry["reason"])
  _, result, _ = sheets.one((base / key[7:], key, receipt, geometry, "raw"))
  if result["status"] != "pass":
    return dict(status=result["status"], reason=result["reason"])
  # Generated CAD files include transient identifiers. The evidence covers actual geometry
  # and both checked representations, never the time-dependent file identity.
  return dict(
    status="pass",
    facts=result["facts"],
    verification=result["verification"],
    prior=result["prior"],
    rings=geometry["rings"],
    layers=geometry["layers"],
    warning=geometry["warning"],
  )


def terminals(src, key, context):
  base = src.parent / "pads"
  report, row = portable_views.acquire(base, key, src, fingerprint(context["native"]))
  exchange = report["exchange"]
  if row["status"] != "pass":
    return dict(status=row["status"], reason=row["reason"], exchange=exchange)
  if exchange != "read":
    return dict(
      status="error" if exchange in TIMEOUTS else "indeterminate", reason="ipc_" + exchange, exchange=exchange
    )
  measured = key_sites.handed.v.footprint(row, (base / key[7:] / "positions.csv").read_bytes())
  record = dict(status="pass", reason=None, count=len(measured["sites"]), source=report["csv"], **measured)
  contact = key_sites.handed.attach({key: record}, lambda _: row)[key]
  if not (contact["ends"] or contact["star"]):
    return dict(status="indeterminate", reason=contact["unresolved"] or "unsupported_network", exchange=exchange)
  return dict(status="pass", exchange=exchange, contact=contact)


def schedule(src, key, context):
  candidates = []
  stages = {}
  for n in ("readings", "cp2"):
    _, _, r, _ = pages.one((n, key, src, key, None))
    check(r["source"] == key, "Wrong publication")
    stages[n] = dict(
      status=r["status"], reason=r.get("reason"), evidence=fingerprint(r), candidates=len(r.get("candidates", []))
    )
    candidates.extend(r.get("candidates", []))
  # Do not select a fact from a partial scan with a worker error.
  active = any(r["status"] == "pass" for r in candidates)
  if any(z["status"] == "error" for z in stages.values()):
    return dict(status="error", reason="reader_failure", stages=stages)
  if not active:
    return dict(status="indeterminate", reason="unconfirmed" if candidates else "no_supported_claim", stages=stages)
  return dict(status="pass", stages=stages, candidates=candidates)


READERS = dict(schedule=schedule, keyboard=keyboard, outline=outline, terminals=terminals)


def observe(spec):
  role, key, path, identity, options = spec
  start = monotonic()
  with TemporaryDirectory() as tmp:
    suffix = {"schedule": ".pdf", "keyboard": ".json"}.get(role, ".kicad_pcb")
    src = Path(tmp) / ("original" + suffix)
    raw = classify.regular(path)
    check(traced.lib.digest(raw) == key, "Changed original")
    src.write_bytes(raw)
    try:
      record = READERS[role](src, key, options)
    except (Missing, sensor.Outside) as exc:
      record = dict(status="indeterminate", reason=str(exc))
    except subprocess.TimeoutExpired:
      record = dict(status="error", reason="worker_timeout")
    except Exception as exc:
      record = dict(status="error", reason="worker_" + type(exc).__name__)
    check(file_sha(src) == key and file_sha(path) == key, "Original changed during observation")
  check(
    record["status"] in ("pass", "indeterminate", "error") and (record["status"] == "pass" or record.get("reason")),
    "Invalid observation",
  )
  return dict(reader=role, source=key, identity=identity, record=record), round((monotonic() - start) * 1e3, 5)
