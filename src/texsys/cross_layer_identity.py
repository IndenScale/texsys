"""PB-01: Full-stack 5-layer unified identity graph (CrossLayerIdentityIndex).

Extends SdlUsdIdentityMap across all five layers of the SSOT vertical pyramid:
  - L1 Visual / Perception: OpenUSD prim path + real SimReady PDK visual.usda asset reference + texsys:parentIdentity
  - L2 Engineering Geometry: deterministic IFC4X3 GlobalId + B-rep handle + 3D route segment IDs
  - L3 Schematic / Netlist: SDL object path, source span (file/line/col/pointer) & SVG data-texsys-id
  - L4 Multi-Fidelity Physics: solver branch indices & real NGSolve VTU asset/region binding
  - L5 Scenario Diagnostics: diagnostic codes, unsat_core targets & sensitivity_hints references
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from texsys.diagnostics import JsonSourceIndex
from texsys.evidence import canonical_digest
from texsys.usd_brep import decode_sdl_token, encode_sdl_token

IDENTITY_DRIFT_CODE = "IDENTITY-DRIFT"
CROSS_LAYER_SCHEMA_VERSION = 1


class IdentityDriftError(ValueError):
  """Raised when duplicate, dangling, or tampered cross-layer identities are detected."""

  def __init__(self, message: str, *, code: str = IDENTITY_DRIFT_CODE, identity: str | None = None) -> None:
    super().__init__(message)
    self.code = code
    self.identity = identity


def deterministic_ifc_guid(identity: str, *, namespace: str = "texsys-pyramid") -> str:
  """Generate a deterministic 22-character IFC4X3-compatible GlobalId from a texsys:identity."""
  if not identity or not isinstance(identity, str):
    raise IdentityDriftError("Identity must be a non-empty string.")
  try:
    import ifcopenshell.guid  # noqa: PLC0415

    return str(ifcopenshell.guid.compress(uuid5(NAMESPACE_URL, f"{namespace}:{identity}").hex))
  except Exception:
    alphabet = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_$"
    digest = hashlib.sha256(f"{namespace}:{identity}".encode("utf-8")).digest()
    val = int.from_bytes(digest[:16], "big")
    chars = []
    for _ in range(22):
      chars.append(alphabet[val & 63])
      val >>= 6
    return "".join(reversed(chars))


def deterministic_vtu_region_id(identity: str) -> int:
  digest = hashlib.sha256(f"vtu-region:{identity}".encode("utf-8")).digest()
  return (int.from_bytes(digest[:4], "big") & 0x7FFFFFFF) or 1


def svg_element_id(identity: str) -> str:
  return f"tx-{encode_sdl_token(identity)}"


@dataclass(frozen=True)
class SourceLocationAnchor:
  file: str
  line: int
  column: int
  end_line: int
  end_column: int
  json_pointer: str = "/"

  def as_dict(self) -> dict[str, Any]:
    return {
      "file": self.file,
      "line": self.line,
      "column": self.column,
      "end_line": self.end_line,
      "end_column": self.end_column,
      "json_pointer": self.json_pointer,
    }


@dataclass(frozen=True)
class CrossLayerIdentityRecord:
  """Bidirectional 5-layer anchor record for a single SSOT engineering entity."""

  identity: str
  kind: str
  discipline: str
  sdl_path: str
  svg_id: str
  source_location: SourceLocationAnchor | None = None
  ifc_guid: str = ""
  brep_handle: str = ""
  route_segment_ids: tuple[str, ...] = ()
  usd_prim_path: str = ""
  simready_visual_usd: str | None = None
  parent_identity: str | None = None
  representation: str = "engineering_brep"
  solver_branches: tuple[str, ...] = ()
  vtu_region_id: int = 0
  vtu_asset_path: str | None = None
  diagnostic_codes: tuple[str, ...] = ()
  unsat_core_refs: tuple[str, ...] = ()
  sensitivity_refs: tuple[str, ...] = ()
  candidate_id: str | None = None

  def as_dict(self) -> dict[str, Any]:
    return {
      "identity": self.identity,
      "kind": self.kind,
      "discipline": self.discipline,
      "layers": {
        "L1_visual": {
          "usd_prim_path": self.usd_prim_path,
          "simready_visual_usd": self.simready_visual_usd,
          "parent_identity": self.parent_identity,
          "representation": self.representation,
        },
        "L2_geometry": {
          "ifc_guid": self.ifc_guid,
          "brep_handle": self.brep_handle,
          "route_segment_ids": list(self.route_segment_ids),
        },
        "L3_schematic": {
          "sdl_path": self.sdl_path,
          "svg_id": self.svg_id,
          "data_texsys_id": self.identity,
          "source_location": self.source_location.as_dict() if self.source_location else None,
        },
        "L4_physics": {
          "solver_branches": list(self.solver_branches),
          "vtu_region_id": self.vtu_region_id,
          "vtu_asset_path": self.vtu_asset_path,
        },
        "L5_diagnostics": {
          "diagnostic_codes": list(self.diagnostic_codes),
          "unsat_core_refs": list(self.unsat_core_refs),
          "sensitivity_refs": list(self.sensitivity_refs),
        },
      },
      "candidate_id": self.candidate_id,
    }


@dataclass
class CrossLayerIdentityIndex:
  """Validated 5-layer bidirectional lookup graph anchored by texsys:identity."""

  source_digest: str
  root_prim: str = "/World"
  candidate_id: str | None = None
  records: dict[str, CrossLayerIdentityRecord] = field(default_factory=dict)
  _by_usd_prim: dict[str, str] = field(default_factory=dict, repr=False)
  _by_ifc_guid: dict[str, str] = field(default_factory=dict, repr=False)
  _by_svg_id: dict[str, str] = field(default_factory=dict, repr=False)
  _by_vtu_region: dict[int, str] = field(default_factory=dict, repr=False)
  _by_diagnostic: dict[str, list[str]] = field(default_factory=dict, repr=False)
  _by_solver_branch: dict[str, str] = field(default_factory=dict, repr=False)

  def register(self, record: CrossLayerIdentityRecord) -> None:
    if not record.identity or not record.identity.strip():
      raise IdentityDriftError("Cannot register empty texsys:identity.")
    if record.identity in self.records:
      raise IdentityDriftError(f"Duplicate texsys:identity detected: {record.identity!r}", identity=record.identity)
    if self.candidate_id and record.candidate_id and record.candidate_id != self.candidate_id:
      raise IdentityDriftError(
        f"Cross-candidate anchor tampering for {record.identity!r}: "
        f"expected {self.candidate_id!r}, got {record.candidate_id!r}",
        identity=record.identity,
      )
    if record.usd_prim_path:
      if record.usd_prim_path in self._by_usd_prim:
        raise IdentityDriftError(
          f"Duplicate USD prim path {record.usd_prim_path!r} for {record.identity!r}",
          identity=record.identity,
        )
      leaf = record.usd_prim_path.rstrip("/").split("/")[-1]
      if leaf.startswith("sdl_"):
        decoded = decode_sdl_token(leaf)
        if decoded != record.identity:
          raise IdentityDriftError(
            f"USD prim token mismatch for {record.identity!r}: decoded {decoded!r}",
            identity=record.identity,
          )
    if record.ifc_guid and record.ifc_guid in self._by_ifc_guid:
      raise IdentityDriftError(
        f"Duplicate IFC4X3 GlobalId {record.ifc_guid!r} for {record.identity!r}",
        identity=record.identity,
      )
    if record.svg_id and record.svg_id in self._by_svg_id:
      raise IdentityDriftError(
        f"Duplicate SVG element id {record.svg_id!r} for {record.identity!r}",
        identity=record.identity,
      )

    if record.vtu_region_id > 0 and record.vtu_region_id in self._by_vtu_region:
      raise IdentityDriftError(f"Duplicate VTU region {record.vtu_region_id}", identity=record.identity)
    for branch in record.solver_branches:
      if branch in self._by_solver_branch:
        raise IdentityDriftError(f"Duplicate solver branch {branch}", identity=record.identity)
    self.records[record.identity] = record
    if record.usd_prim_path:
      self._by_usd_prim[record.usd_prim_path] = record.identity
    if record.ifc_guid:
      self._by_ifc_guid[record.ifc_guid] = record.identity
    if record.svg_id:
      self._by_svg_id[record.svg_id] = record.identity
    if record.vtu_region_id > 0:
      self._by_vtu_region[record.vtu_region_id] = record.identity
    for branch in record.solver_branches:
      self._by_solver_branch[branch] = record.identity
    for code in record.diagnostic_codes:
      self._by_diagnostic.setdefault(code, []).append(record.identity)

  def validate_integrity(self) -> None:
    for ident, rec in self.records.items():
      if rec.parent_identity is not None and rec.parent_identity not in self.records:
        raise IdentityDriftError(
          f"Dangling parentIdentity {rec.parent_identity!r} referenced by {ident!r}",
          identity=ident,
        )
      if rec.representation == "promo_mesh" and rec.parent_identity is None and rec.kind == "detail-child":
        raise IdentityDriftError(
          f"Detail promo_mesh child {ident!r} is missing texsys:parentIdentity.",
          identity=ident,
        )
      if rec.usd_prim_path and self._by_usd_prim.get(rec.usd_prim_path) != ident:
        raise IdentityDriftError(f"Reverse USD prim lookup drift for {ident!r}", identity=ident)
      if rec.ifc_guid and self._by_ifc_guid.get(rec.ifc_guid) != ident:
        raise IdentityDriftError(f"Reverse IFC GlobalId lookup drift for {ident!r}", identity=ident)
      if rec.svg_id and self._by_svg_id.get(rec.svg_id) != ident:
        raise IdentityDriftError(f"Reverse SVG id lookup drift for {ident!r}", identity=ident)

  def attach_diagnostics(
    self,
    *,
    identity: str,
    diagnostic_codes: tuple[str, ...] = (),
    unsat_core_refs: tuple[str, ...] = (),
    sensitivity_refs: tuple[str, ...] = (),
  ) -> CrossLayerIdentityRecord:
    if identity not in self.records:
      raise IdentityDriftError(f"Cannot attach L5 diagnostic to unknown identity {identity!r}", identity=identity)
    old = self.records[identity]
    updated = CrossLayerIdentityRecord(
      identity=old.identity,
      kind=old.kind,
      discipline=old.discipline,
      sdl_path=old.sdl_path,
      svg_id=old.svg_id,
      source_location=old.source_location,
      ifc_guid=old.ifc_guid,
      brep_handle=old.brep_handle,
      route_segment_ids=old.route_segment_ids,
      usd_prim_path=old.usd_prim_path,
      simready_visual_usd=old.simready_visual_usd,
      parent_identity=old.parent_identity,
      representation=old.representation,
      solver_branches=old.solver_branches,
      vtu_region_id=old.vtu_region_id,
      vtu_asset_path=old.vtu_asset_path,
      diagnostic_codes=tuple(dict.fromkeys((*old.diagnostic_codes, *diagnostic_codes))),
      unsat_core_refs=tuple(dict.fromkeys((*old.unsat_core_refs, *unsat_core_refs))),
      sensitivity_refs=tuple(dict.fromkeys((*old.sensitivity_refs, *sensitivity_refs))),
      candidate_id=old.candidate_id,
    )
    self.records[identity] = updated
    for code in diagnostic_codes:
      bucket = self._by_diagnostic.setdefault(code, [])
      if identity not in bucket:
        bucket.append(identity)
    return updated

  def resolve(self, query: str | int) -> list[CrossLayerIdentityRecord]:
    if isinstance(query, int):
      ident = self._by_vtu_region.get(query)
      return [self.records[ident]] if ident else []
    q = str(query).strip()
    if not q:
      return []
    if q in self.records:
      return [self.records[q]]
    if q in self._by_usd_prim:
      return [self.records[self._by_usd_prim[q]]]
    if q in self._by_ifc_guid:
      return [self.records[self._by_ifc_guid[q]]]
    if q in self._by_svg_id:
      return [self.records[self._by_svg_id[q]]]
    if q in self._by_solver_branch:
      return [self.records[self._by_solver_branch[q]]]
    if q in self._by_diagnostic:
      return [self.records[i] for i in self._by_diagnostic[q]]
    if q.isdigit():
      ident = self._by_vtu_region.get(int(q))
      if ident:
        return [self.records[ident]]
    return []

  def index_digest(self) -> str:
    payload = {
      "schema_version": CROSS_LAYER_SCHEMA_VERSION,
      "source_digest": self.source_digest,
      "candidate_id": self.candidate_id,
      "entries": [self.records[k].as_dict() for k in sorted(self.records)],
    }
    return canonical_digest(payload)

  def is_stale_for_source(self, current_source_digest: str) -> bool:
    return self.source_digest != current_source_digest

  def to_dict(self) -> dict[str, Any]:
    self.validate_integrity()
    return {
      "schema_version": CROSS_LAYER_SCHEMA_VERSION,
      "source_digest": self.source_digest,
      "index_digest": self.index_digest(),
      "root_prim": self.root_prim,
      "candidate_id": self.candidate_id,
      "count": len(self.records),
      "entries": [self.records[k].as_dict() for k in sorted(self.records)],
    }


def _infer_discipline(name: str, comp_type: str = "") -> str:
  text = f"{name} {comp_type}".lower()
  if any(k in text for k in ("beam", "col", "wall", "slab", "struct", "shell")):
    return "structure"
  if any(k in text for k in ("bus", "swg", "ups", "pdu", "elec", "breaker", "cable", "power", "bess", "gen")):
    return "electrical"
  if any(k in text for k in ("drain", "condensate", "plumb")):
    return "drainage"
  if any(k in text for k in ("duct", "crah", "ahu", "air", "fan")):
    return "hvac"
  if any(k in text for k in ("fire", "damper", "sprinkler")):
    return "fire"
  if any(k in text for k in ("fws", "chiller", "tower", "pump", "buf", "tank")):
    return "fws"
  return "tcs"


def build_cross_layer_index_from_sdl(
  sdl_path: Path,
  *,
  root_prim: str = "/World",
  candidate_id: str | None = None,
  extra_routes: list[dict[str, Any]] | None = None,
  extra_structures: list[dict[str, Any]] | None = None,
  diagnostics: list[dict[str, Any]] | None = None,
) -> CrossLayerIdentityIndex:
  raw_text = sdl_path.read_text(encoding="utf-8")
  data = json.loads(raw_text)
  src_index = JsonSourceIndex(raw_text)
  source_digest = canonical_digest(data)
  idx = CrossLayerIdentityIndex(
    source_digest=source_digest,
    root_prim=root_prim.rstrip("/") or "/World",
    candidate_id=candidate_id,
  )

  root_name = str(data.get("root") or "System")
  components = data.get("components") or {}
  root_comp = components.get(root_name) if isinstance(components, dict) else {}
  if not isinstance(root_comp, dict):
    root_comp = {}
  instances = root_comp.get("instances") or {}
  nets = root_comp.get("nets") or root_comp.get("connections") or []
  rel_file = sdl_path.name
  base_prim = idx.root_prim

  if isinstance(instances, dict):
    for inst_name in sorted(instances):
      inst_obj = instances[inst_name] if isinstance(instances[inst_name], dict) else {}
      comp_type = str(inst_obj.get("component") or "")
      identity = f"{root_name}.{inst_name}"
      ptr = f"/components/{root_name}/instances/{inst_name}"
      span = src_index.by_pointer.get(ptr)
      src_loc = (
        SourceLocationAnchor(
          file=rel_file,
          line=span.line,
          column=span.column,
          end_line=span.end_line,
          end_column=span.end_column,
          json_pointer=ptr,
        )
        if span
        else SourceLocationAnchor(file=rel_file, line=1, column=1, end_line=1, end_column=1, json_pointer=ptr)
      )
      disc = _infer_discipline(inst_name, comp_type)
      idx.register(
        CrossLayerIdentityRecord(
          identity=identity,
          kind="equipment" if disc != "structure" else "structure",
          discipline=disc,
          sdl_path=ptr,
          svg_id=svg_element_id(identity),
          source_location=src_loc,
          ifc_guid=deterministic_ifc_guid(identity),
          brep_handle=f"brep://{encode_sdl_token(identity)}",
          usd_prim_path=f"{base_prim}/Equipment/{encode_sdl_token(identity)}",
          simready_visual_usd=inst_obj.get("visual_usd"),
          representation="engineering_brep",
          solver_branches=(f"{disc}:node:{inst_name}",),
          vtu_region_id=deterministic_vtu_region_id(identity),
          candidate_id=candidate_id,
        )
      )

  if isinstance(nets, list):
    for i, net in enumerate(nets):
      if not isinstance(net, dict):
        continue
      net_name = str(net.get("name") or net.get("id") or f"net_{i + 1:02d}")
      identity = f"{root_name}.net.{net_name}"
      if identity in idx.records:
        continue
      ptr = f"/components/{root_name}/nets/{i}"
      span = src_index.by_pointer.get(ptr)
      src_loc = (
        SourceLocationAnchor(
          file=rel_file,
          line=span.line,
          column=span.column,
          end_line=span.end_line,
          end_column=span.end_column,
          json_pointer=ptr,
        )
        if span
        else SourceLocationAnchor(file=rel_file, line=1, column=1, end_line=1, end_column=1, json_pointer=ptr)
      )
      disc = str(net.get("discipline") or _infer_discipline(net_name))
      idx.register(
        CrossLayerIdentityRecord(
          identity=identity,
          kind="net",
          discipline=disc,
          sdl_path=ptr,
          svg_id=svg_element_id(identity),
          source_location=src_loc,
          ifc_guid=deterministic_ifc_guid(identity),
          brep_handle=f"brep://{encode_sdl_token(identity)}",
          usd_prim_path=f"{base_prim}/Routes/{encode_sdl_token(identity)}",
          representation="engineering_brep",
          solver_branches=(f"{disc}:branch:{net_name}",),
          vtu_region_id=deterministic_vtu_region_id(identity),
          candidate_id=candidate_id,
        )
      )

  for struct in extra_structures or []:
    sid = str(struct.get("id") or "")
    if not sid:
      continue
    identity = f"{root_name}.structure.{sid}" if "." not in sid else sid
    if identity in idx.records:
      continue
    idx.register(
      CrossLayerIdentityRecord(
        identity=identity,
        kind="structure",
        discipline="structure",
        sdl_path=f"/structure/{sid}",
        svg_id=svg_element_id(identity),
        source_location=SourceLocationAnchor(
          file=rel_file, line=1, column=1, end_line=1, end_column=1, json_pointer=f"/structure/{sid}"
        ),
        ifc_guid=deterministic_ifc_guid(identity),
        brep_handle=f"brep://{encode_sdl_token(identity)}",
        usd_prim_path=f"{base_prim}/Structure/{encode_sdl_token(identity)}",
        representation="engineering_brep",
        solver_branches=(f"structure:member:{sid}",),
        vtu_region_id=deterministic_vtu_region_id(identity),
        candidate_id=candidate_id,
      )
    )

  for route in extra_routes or []:
    rid = str(route.get("net_id") or "")
    if not rid:
      continue
    identity = rid if rid in idx.records else f"{root_name}.net.{rid}"
    seg_ids = tuple(f"{rid}:seg:{k}" for k in range(max(1, len(route.get("waypoints") or []) - 1)))
    if identity in idx.records:
      old = idx.records[identity]
      idx.records[identity] = CrossLayerIdentityRecord(
        identity=old.identity,
        kind=old.kind,
        discipline=old.discipline,
        sdl_path=old.sdl_path,
        svg_id=old.svg_id,
        source_location=old.source_location,
        ifc_guid=old.ifc_guid,
        brep_handle=old.brep_handle,
        route_segment_ids=seg_ids,
        usd_prim_path=old.usd_prim_path,
        simready_visual_usd=old.simready_visual_usd,
        parent_identity=old.parent_identity,
        representation=old.representation,
        solver_branches=old.solver_branches,
        vtu_region_id=old.vtu_region_id,
        vtu_asset_path=old.vtu_asset_path,
        diagnostic_codes=old.diagnostic_codes,
        unsat_core_refs=old.unsat_core_refs,
        sensitivity_refs=old.sensitivity_refs,
        candidate_id=old.candidate_id,
      )
    else:
      disc = str(route.get("discipline") or _infer_discipline(rid))
      idx.register(
        CrossLayerIdentityRecord(
          identity=identity,
          kind="route-segment",
          discipline=disc,
          sdl_path=f"/routes/{rid}",
          svg_id=svg_element_id(identity),
          source_location=SourceLocationAnchor(
            file=rel_file, line=1, column=1, end_line=1, end_column=1, json_pointer=f"/routes/{rid}"
          ),
          ifc_guid=deterministic_ifc_guid(identity),
          brep_handle=f"brep://{encode_sdl_token(identity)}",
          route_segment_ids=seg_ids,
          usd_prim_path=f"{base_prim}/Routes/{encode_sdl_token(identity)}",
          representation="engineering_brep",
          solver_branches=(f"{disc}:branch:{rid}",),
          vtu_region_id=deterministic_vtu_region_id(identity),
          candidate_id=candidate_id,
        )
      )

  for diag in diagnostics or []:
    target = str(diag.get("target") or diag.get("identity") or "")
    code = str(diag.get("code") or diag.get("rule") or "")
    if not target or not code:
      continue
    for prefix in ("", f"{root_name}.", f"{root_name}.net.", f"{root_name}.structure."):
      cand_target = f"{prefix}{target}"
      if cand_target in idx.records:
        idx.attach_diagnostics(
          identity=cand_target,
          diagnostic_codes=(code,),
          unsat_core_refs=(str(diag["unsat_core_ref"]),) if diag.get("unsat_core_ref") else (),
          sensitivity_refs=(str(diag["sensitivity_ref"]),) if diag.get("sensitivity_ref") else (),
        )
        break

  idx.validate_integrity()
  return idx


def resolve_project_identity(project_root: Path, query: str) -> dict[str, Any]:
  root = project_root.expanduser().resolve()
  src_dir = root / "src"
  sdl_files = sorted(src_dir.glob("*.sdl.json")) if src_dir.is_dir() else []
  if not sdl_files:
    raise IdentityDriftError(f"No .sdl.json source found under {src_dir}")

  build_dir = root / "build"
  trace_candidates = sorted(build_dir.glob("*.pyrtrace.json")) if build_dir.is_dir() else []
  extra_routes: list[dict[str, Any]] = []
  extra_structures: list[dict[str, Any]] = []
  diagnostics: list[dict[str, Any]] = []
  candidate_id: str | None = None

  if trace_candidates:
    from texsys.pyramid_trace import project_trace, select_candidate

    trace_data = project_trace(root)
    active = select_candidate(trace_data)
    candidate_id = active["candidate_id"]
    idx_doc = trace_data["identity_indices"][candidate_id]
    anchors = []
    for item in idx_doc["entries"]:
      layers = item["layers"]
      if query in (item["identity"], layers["L1_visual"]["usd_prim_path"], layers["L3_schematic"]["svg_id"],
                   *layers["L2_geometry"]["route_segment_ids"], *layers["L5_diagnostics"]["diagnostic_codes"]):
        anchors.append(item)
    if anchors:
      return {"schema_version": CROSS_LAYER_SCHEMA_VERSION, "project": str(root), "query": query,
              "candidate_id": candidate_id, "source_digest": trace_data["source_digest"],
              "index_digest": idx_doc["index_digest"], "found": True, "match_count": len(anchors), "matches": anchors}
    # A separate SDL index cannot inherit candidate-specific diagnostics or generated geometry.
    candidate_id = None

  idx = build_cross_layer_index_from_sdl(
    sdl_files[0],
    candidate_id=candidate_id,
    extra_routes=extra_routes,
    extra_structures=extra_structures,
    diagnostics=diagnostics,
  )
  matches = idx.resolve(query)
  return {
    "schema_version": CROSS_LAYER_SCHEMA_VERSION,
    "project": str(root),
    "query": query,
    "source_digest": idx.source_digest,
    "index_digest": idx.index_digest(),
    "found": len(matches) > 0,
    "match_count": len(matches),
    "matches": [m.as_dict() for m in matches],
  }
