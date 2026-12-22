"""Bind multirow headers and qualifiers to count schedules for different fabric scopes."""

from __future__ import annotations
from collections import Counter, defaultdict
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import book_tables as source  # noqa:E402
from book_tables import require, Outside, fingerprint, lib  # noqa:E402

sys.path.insert(0, str(HERE.parent / "delivery"))
import material_sets as grouped  # noqa:E402
import source_batch  # noqa:E402

__all__ = ["grouped", "source_batch"]
VIEWS = {
  "dev": "sha256:71fc6902dc394b1bce895826f3a9f8154f7bdf760c3110fc84cc07dcc22e1791",
  "first": "sha256:94059d83765c9bb4e74fc898d8cf95f096b7b9f0d56a8c8e29bd39dc33042d59",
  "second": "sha256:5db5804c6e071dfb54e8b37c96a3048c49e5d7bbb2d8b62dc120c963cd48a2d1",
}
BOOKS = "sha256:4c555f4e33626ec7dfa059e9ab64104d4d66fda5bffb658104d5fdae90a1a9ca"
COLUMNS = {
  "units": r"(su|scalable unit)(s)?( count)?",
  "nodes": r"(node count|cluster size of nodes|cluster size nodes|number of nodes)",
  "gpus": r"(gpu count|cluster size of gpus|cluster size gpus|number of gpus)",
  "leaves": r"(leaf switch counts?|(?:(?:infiniband|ethernet) )?switch counts? leaf)",
  "spines": r"(spine switch counts?|(?:(?:infiniband|ethernet) )?switch counts? spine)",
  "cores": r"(core switch counts?|(?:(?:infiniband|ethernet) )?switch counts? core)",
  "compute_ufm": r"(compute (?:and )?ufm (?:node )?cable counts?|cable counts? compute (?:and )?ufm)",
  "node_leaf": r"(?:node leaf cable counts?|cable counts? node leaf)",
  "leaf_spine": r"((?:leaf spine|spine leaf) cable counts?|cable counts? (?:leaf spine|spine leaf))",
  "spine_core": r"((?:spine core|core spine) cable counts?|cable counts? (?:core spine|spine core))",
}
REQUIRED = {"units", "nodes", "gpus", "leaves", "spines", "leaf_spine"}
LABELS = ("compute_ufm", "node_leaf", "leaf_spine", "spine_core")


def heading(path):
  text = " ".join(path).casefold()
  require(re.fullmatch(r"[a-z0-9 +#‐–-]+", text), "unsupported_header")
  normal = " ".join(re.sub(r"[+#‐–-]", " ", text).split())
  matches = [field for field, pat in COLUMNS.items() if re.fullmatch(pat, normal)]
  require(len(matches) == 1, "unbound_heading")
  return matches[0]


def fields(grid):
  columns = [heading(path) for path in grid.columns]
  require(len(set(columns)) == len(columns), "duplicate_measure")
  require(set(columns) >= REQUIRED, "incomplete_scope")
  require(("cores" in columns) == ("spine_core" in columns), "missing_core_partner")
  require(("node_leaf" in columns) != ("compute_ufm" in columns), "ambiguous_downlinks")
  return columns


def integer(text):
  require(re.fullmatch(r"(?:[1-9][0-9]{0,7}|[1-9][0-9]{0,2}(?:,[0-9]{3}){1,2})", text), "not_exact_count")
  return int(text.replace(",", ""))


def quantities(grid):
  columns = fields(grid)
  require(1 <= len(grid.rows) <= 128, "row_count")
  rows = []
  footnotes = set()
  slot_limit = None
  for number, values in enumerate(grid.rows):
    row = {}
    for field, text in zip(columns, values, strict=True):
      if text in ("–", "—", "-") and field in ("cores", "spine_core"):
        row[field] = None
        continue
      mark = re.fullmatch(r"([0-9,]+) *(¹|[a-z])", text)
      if mark:
        require(field == "nodes", "qualified_cable_or_switch_count")
        targets = [n for n in grid.notes if n.startswith(mark[2])]
        require(len(targets) == 1, "unresolved_footnote")
        qualifier = targets[0]
        # A cited nominal slot count and a single explicit displacement must reconcile with each row.
        statement = re.fullmatch(
          r"(?:¹[.]|[a-z]) This is a ([1-9][0-9]*) node per SU design[,;] however a [A-Za-z0-9 -]+ system must be removed to accommodate for UFM connectivity[.]",
          qualifier,
        )
        require(statement and "compute_ufm" in columns, "unclear_reservation")
        reserved = int(statement[1])
        require(slot_limit in (None, reserved), "competing_footnotes")
        slot_limit = reserved
        footnotes.add(qualifier)
        text = mark[1]
      row[field] = integer(text)
    rows.append(row)
  require(footnotes == set(grid.notes), "unbound_qualifier")
  require(len({r["units"] for r in rows}) == len(rows), "ambiguous_scale")
  require(all((row.get("cores") is None) == (row.get("spine_core") is None) for row in rows), "core_cable_mismatch")
  if slot_limit:
    require(all(r["nodes"] + 1 == slot_limit * r["units"] for r in rows), "reservation_mismatch")
  require(all(r["gpus"] % r["nodes"] == 0 for r in rows), "heterogeneous_population")
  require(len({r["gpus"] // r["nodes"] for r in rows}) == 1, "changing_device_density")
  # Only assert a homogeneous, repeated leaf architecture. Keep explicit cable quantities as declared.
  require(
    all(r["leaves"] % r["units"] == 0 for r in rows) and len({r["leaves"] // r["units"] for r in rows}) == 1,
    "changing_leaf_density",
  )
  for r in rows:
    require(max(r["leaves"], r["spines"]) <= r["leaf_spine"], "isolated_switch_count")
    if r.get("cores"):
      require(r["spine_core"] >= max(r["spines"], r["cores"]), "isolated_core_count")
  return rows


def observable(row):
  families = [k for k in LABELS if row.get(k)]
  return dict(
    scale={k: row[k] for k in ("units", "nodes", "gpus", "leaves", "spines", "cores") if row.get(k)},
    populations=[[k, row[k]] for k in families],
  )


def project(grids, views):
  selected = defaultdict(list)
  conflicts = Counter()
  index = {}
  for doc, group in grids.items():
    for g in group:
      spot = doc + "/" + g.source
      audit = index[spot] = dict(
        shape=g.shape, structure=source.trace(g), rows=len(g.rows), origin=doc, location=g.source
      )
      try:
        counterpart = views.get(doc, {}).get(g.source)
        require(
          counterpart and counterpart["match"] and counterpart["shape"] == g.shape, "independent_reading_disagrees"
        )
        rows = quantities(g)
        audit.update(columns=fields(g), records=rows)
        for n, row in enumerate(rows):
          key = fingerprint([k for k in LABELS[:2] if k in row]) + ":" + str(row["units"])
          selected[key].append((row, spot, n))
      except Outside as exc:
        audit["reason"] = str(exc)
        conflicts[str(exc)] += 1
  opportunities = {}
  for identities in selected.values():
    codes = {fingerprint(semantic) for semantic, _, _ in identities}
    if len(codes) != 1:
      conflicts["competing_configurations"] += 1
      for _, name, n in identities:
        index[name].setdefault("conflicts", []).append(n)
      continue
    value = identities[0][0]
    label = "case-" + fingerprint(value)[7:31]
    lib.check(label not in opportunities, "Repeated claim identity")
    opportunities[label] = dict(facts=observable(value), locations=[[s, n] for _, s, n in identities])
  return index, dict(conflicts), opportunities


class Reading:
  def __init__(self, driver, home, phase):
    self.driver = driver
    self.home = home
    self.phase = phase
    source_file = home / "library.json"
    lib.check(lib.file_sha(source_file) == BOOKS, "Unexpected books")
    self.books = lib.load(source_file)["books"]
    self.visible = home / "visual" / (phase + ".json")
    self.views = lib.load(self.visible, max_bytes=128 << 20)
    lib.check(
      self.views["split"] == phase and self.views["materials"] == BOOKS and lib.file_sha(self.visible) == VIEWS[phase],
      "Unattested views",
    )
    self.roster = {}
    for label, row in self.books.items():
      if row["split"] != phase:
        continue
      ids = {x["name"]: x["seal"] for x in row["files"].values() if "seal" in x}
      if not ids:
        continue
      names = tuple(sorted(ids))
      lib.check(names not in self.roster, "Ambiguous source association")
      self.roster[names] = (label, ids, row["total"] == row["available"])

  def __getattr__(self, name):
    return getattr(self.driver, name)

  def dependencies(self):
    lib.check(
      lib.file_sha(self.home / "library.json") == BOOKS and lib.file_sha(self.visible) == VIEWS[self.phase],
      "Unbound visual or source reference",
    )
    files = (
      Path(__file__),
      Path(source.__file__),
      Path(grouped.__file__),
      Path(lib.__file__),
      lib.HOME / "pyproject.toml",
      lib.HOME / "uv.lock",
    )
    return dict(
      catalog=BOOKS,
      views=VIEWS,
      decoder={str(p.relative_to(lib.ROOT)): lib.file_sha(p) for p in files},
      evaluator=self.driver.dependencies(),
    )

  def extract_set(self, documents):
    names = tuple(sorted(d.key for d in documents))
    require(names in self.roster, "unregistered_book")
    ref, manifest, available = self.roster[names]
    require(available, "partial_book")
    require(len(names) == len(manifest) and manifest == {d.key: d.seal for d in documents}, "document_drift")
    records = {}
    views = {}
    tables = {}
    for d in documents:
      require(d.seal in self.views["records"], "unread_source")
      raw = d.read(48 << 20)
      views[d.seal] = self.views["records"][d.seal]
      try:
        results, reasons, count = source.extract(raw)
        tables[d.seal] = results
        records[d.key] = dict(seal=d.seal, tables=count, candidates=len(results), blocked=reasons)
      except Outside as exc:
        records[d.key] = dict(seal=d.seal, reason=str(exc))
    table_data, blockers, found = project(tables, views)
    audit = dict(book=ref, files=records, projection=table_data, blocked=blockers, claims=found)
    if not found:
      audit["blocker"] = sorted(blockers)[0] if blockers else "no_supported_network_table"
    token = fingerprint(audit)
    return audit, [(k, dict(facts=v["facts"], binding=token)) for k, v in sorted(found.items())]


def observation(blob):
  from texsys.strict_json import loads

  p = loads(blob.decode("utf-8"))
  obj = p["body"]
  lib.check(p["format"] == source_batch.FORMAT and p["dependency"] == obj["binding"], "Evidence disconnected")
  return obj["facts"], dict(
    source=lib.digest(blob),
    facts=fingerprint(obj["facts"]),
    membership=p["source"],
    group=p["member"],
    method=p["engine"],
    evidence=p["dependency"],
  )
