"""Select a bounded study by content and declared document relationships only."""

from collections import Counter
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

import yaml

HERE = Path(__file__).resolve().parent
HOME = HERE.parent
sys.path[:0] = [str(HERE), str(HOME / "targets"), str(HOME / "fabrics")]
import focus  # noqa:E402
import ports  # noqa:E402
from ports import batch, check, fingerprint, reader  # noqa:E402
from fiber_input import Outside, need, unresolved  # noqa:E402

# Keep dependencies isolated: only the pinned QMK worker opens the QMK runtime.
ARCHIVE = "sha256:c3121e0ff4583a63e9d8bc80989dad76d14e525050b0af0af362fa6b1282ff73"
WORKER = HERE / "qmk_documents.py"
bridge = focus.bank.bridge
KEYS = {"layouts", "matrix_pins", "matrix_size", "layout_aliases", "keyboard_name", "diode_direction"}
STUDIES = {"declared": focus.MODELS["declared"], "planes": ports.study}
FORMAT = "texsys.mixed.collection/1"


def policy(paths=()):
  # The locked keyboard reader needs no native board export or document scan.
  base = HOME / "collection"
  registry = base / "readers.lock.json"
  for name, pin in batch.read(registry).items():
    f = (batch.lib.ROOT / name).resolve()
    check(f.is_relative_to(batch.lib.ROOT) and batch.file_sha(f) == pin, "Reader drift " + name)
  files = [
    registry,
    *(base / k for k in ("paths.toml", "file_policy.py", "raw_readers.py", "observation_bank.py", "assemble.py")),
    HOME / "targets" / "focus.py",
    HOME / "targets" / "request_plan.py",
    HOME / "targets" / "requires.toml",
    Path(__file__),
    WORKER,
    HOME / "uv.lock",
    HOME / "pyproject.toml",
    HOME / "contacts.py",
    HOME / "intake.py",
    *paths,
  ]
  programs = batch.trial_set.programs(files)
  hand = dict(
    family=STUDIES["declared"].SCOPE["family"],
    engine=batch.traced.policy(batch.traced.Driver(STUDIES["declared"], [])),
    reader=dict(
      projection="QMK layout declarations", archive=ARCHIVE, programs=programs, base=batch.file_sha(registry)
    ),
  )
  return dict(
    format=FORMAT,
    programs=programs,
    delivery=batch.selective.producer(),
    scopes=dict(declared=hand, planes=ports.policy()),
  )


def snapshot(roots, missing, relations):
  check(
    type(missing) is list and all(type(k) is str for k in missing) and len(missing) == len(set(missing)),
    "Invalid missing ledger",
  )
  rows, original = batch.snapshot(roots, missing)
  check(type(relations) is dict and relations.keys() <= rows.keys(), "Unknown relationship")
  groups = {}
  for key, row in rows.items():
    chain = relations.get(key)
    if key in relations:
      check(
        type(chain) is list
        and 2 <= len(chain)
        and all(type(k) is str for k in chain)
        and len(chain) == len(row["files"])
        and set(chain) == row["files"].keys(),
        "Partial or ambiguous hierarchy",
      )
    row["hierarchy"] = chain
    old = row["source"]
    files = list(original.get(old, []))
    if chain:
      ordered = [row["files"][k] for k in chain]
      row["source"] = fingerprint(dict(ancestors=ordered, missing=row["missing"]))
      if not row["missing"]:
        index = {batch.lib.digest(b): b for b in files}
        files = [index[h] for h in ordered]
    obj = (files, row["missing"], bool(chain))
    check(groups.setdefault(row["source"], obj) == obj, "Group identity collision")
  return rows, groups


def document(raw):
  need(0 < len(raw) <= 4194304 and b"\0" not in raw, "document_extent")
  try:
    text = raw.decode("utf-8-sig")
  except UnicodeError as e:
    raise Outside("text_encoding") from e
  if text.lstrip().startswith("{"):
    try:
      doc = reader.sonic.strict(text)
    except Outside as e:
      # The upstream HJSON reader handles comments and trailing commas. Its duplicate
      # guard and cross-domain check apply before any key is discarded.
      need(str(e) == "bad_json", str(e))
      return "hierarchy_candidate"
    need(not (KEYS.intersection(doc) and "interfaces" in doc), "ambiguous_domains")
    if "interfaces" not in doc:
      return "keyboard" if KEYS.intersection(doc) else "object"
  kind, _ = reader.route(raw)
  if kind == "template" and not text.lstrip().startswith("{"):
    try:
      reader.baseline.yaml_fields(text, ())
      root = yaml.compose(text, Loader=yaml.CSafeLoader)
      need(not any(k.value in KEYS for k, _ in root.value), "ambiguous_domains")
    except Outside:
      raise
    except (ValueError, TypeError, RecursionError, yaml.YAMLError) as e:
      raise Outside("ambiguous_yaml") from e
  if kind == "fixed":
    need(not re.search(r"(?m)^\s*(?:layouts|keyboard_name|matrix_pins)\s*:", text), "ambiguous_domains")
  return kind


def choose(files, missing, ordered):
  if missing:
    return None, "missing_member"
  try:
    need(0 < len(files) <= 6, "file_count")
    need(len({batch.lib.digest(b) for b in files}) == len(files), "duplicate_member")
    kinds = Counter(document(b) for b in files)
    bank = {"keyboard", "hierarchy_candidate", "object"}
    if kinds.keys() & bank:
      need(kinds.keys() <= bank, "ambiguous_domains")
      need(ordered or len(files) == 1, "unknown_precedence")
      need("keyboard" in kinds or "hierarchy_candidate" in kinds, "unsupported_object")
      return "declared", None
    need(not ordered, "unexpected_hierarchy")
    return "planes", None
  except (Outside, RecursionError, ValueError) as exc:
    return None, str(exc) if isinstance(exc, Outside) else "invalid_structure"


def read_layout(d, path):
  if d["status"] != "pass":
    return d
  try:
    text = batch.lib.encode(d["declaration"])
    path.write_bytes(text)
    result = bridge.keyboard(path, batch.lib.digest(text), None)
    selections = bridge.key_sites.collect(result["meta"], {}, [])
    need(selections["declared"], selections["issues"].get("declared", "no_observable_layout"))
  except (bridge.Missing, bridge.sensor.Outside, Outside) as exc:
    return unresolved(exc)
  return dict(
    status="pass",
    facts=selections["declared"],
    declaration=batch.lib.digest(text),
    extent=result["extent"],
    variants=result["variant_count"],
    wiring=result["wiring"],
    split=result["meta"]["split"]["enabled"],
    model=d["model"],
    layers=d["layers"],
    offset=d["offset"],
    precedence=d["order"],
  )


def keyboards(grouped, archive):
  if not grouped:
    return {}
  check(batch.file_sha(archive) == ARCHIVE, "Unknown QMK implementation")
  exe = [
    "uv",
    "run",
    "--locked",
    "--offline",
    "--project",
    str(HOME),
    "python",
    "-B",
    "-I",
    str(WORKER),
    str(archive.absolute()),
  ]
  out = {}
  keys = sorted(grouped)
  with TemporaryDirectory() as tmp:
    for start in range(0, len(keys), 240):
      payload = {k[7:]: [doc.decode("utf-8-sig") for doc in grouped[k]] for k in keys[start : start + 240]}
      p = subprocess.run(exe, input=batch.lib.encode(payload), capture_output=True, check=True, cwd=HOME, timeout=240)
      result = batch.traced.loads(p.stdout.decode())
      check(type(result) is dict and result.keys() == payload.keys(), "Missing declaration")
      for key, record in result.items():
        out["sha256:" + key] = read_layout(record, Path(tmp) / "declaration")
  return out


def observe(groups, archive, code):
  pending = {k: {} for k in STUDIES}
  data = {}
  for source, args in groups.items():
    scope, issue = choose(*args)
    if issue:
      data[source] = dict(scope=None, result=unresolved(issue))
    else:
      pending[scope][source] = args[0]
  readings = {"planes": reader.read_many(pending["planes"], code), "declared": keyboards(pending["declared"], archive)}
  for scope, bucket in readings.items():
    check(bucket.keys() == pending[scope].keys(), "Incomplete dispatch")
    for source, result in bucket.items():
      data[source] = dict(scope=scope, result=result)
  check(groups.keys() == data.keys(), "Unidentified material")
  return data
