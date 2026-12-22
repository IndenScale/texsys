"""Route by content and scope. File names carry only companion relations and group boundaries."""

from __future__ import annotations
from dataclasses import dataclass, field
import os
import re
import stat

from runtime import check, fingerprint, lib, partition
import sensing
from material import regular

LIMIT = sensing.LIMITS["max_bytes"]
LOG = partition.LOG_SUFFIX
OFFICE = b"application/vnd.oasis.opendocument.spreadsheet"
MAGICS = (b"PK\x03\x04", b"\xfd7zXZ\x00", b"\x1f\x8b", b"PAR1")
FIRMWARE = {"via", "qmk", "zmk", "board", "training", "inference", "json"}
PLAN = re.compile(rb"(?m)^[ \t]*0[ \t]*\r?\n[ \t]*SECTION[ \t]*\r?\n[ \t]*2[ \t]*\r?\n", re.I)
STATION = re.compile(
  rb"(?i)\b(?:emergency|backup|standby)\s+(?:diesel|generat|power)|\benvironmental permit\b|\bEPR[/ ]"
)


@dataclass
class Group:
  label: str
  files: dict = field(default_factory=dict)
  roles: dict = field(default_factory=dict)
  issues: list = field(default_factory=list)
  jobs: dict = field(default_factory=dict)

  def send(self, channel, names=None):
    keys = sorted(self.files if names is None else names)
    check(channel not in self.jobs and keys and set(keys) <= self.files.keys(), "Incorrect routing")
    self.jobs[channel] = keys

  def block(self, reason):
    self.issues.append(reason)


def head(path, meta):
  before = path.lstat()
  check(stat.S_ISREG(before.st_mode) and before.st_size == meta["bytes"], "Unstable material")
  with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as handle:
    check(os.path.samestat(before, os.fstat(handle.fileno())), "Changed entry")
    return handle.read(131072)


def classify(path, meta):
  data = head(path, meta)
  sample = data.removeprefix(b"\xef\xbb\xbf").lstrip()
  if not sample:
    return "empty"
  if sample.startswith(b"%PDF-"):
    return "pdf"
  if PLAN.search(sample[:8192]) and sample.startswith((b"0", b"999")):
    return "dxf"
  if sample.startswith((b"MAX FORCE = ", b"Maximum,")) or (sample.startswith(MAGICS[0]) and OFFICE in sample[:512]):
    return "force"
  if sample.startswith(MAGICS) or sample[257:262] == b"ustar":
    return "container"
  if sample.startswith(b"(kicad_pcb"):
    return "board"
  if re.search(rb"(?i)<(?:!doctype\s+html|html|head|body|table)\b", sample[:8192]):
    if "节能".encode() in sample and "审查意见".encode() in sample:
      return "energy_page"
    if STATION.search(sample):
      return "station_page"
    return "html"
  if "审查意见".encode() in sample and "节能".encode() in sample:
    return "energy"
  if b'"zmk,matrix-transform"' in sample and b"{" in sample:
    return "zmk"
  if sample.startswith((b"{", b"[")):
    if meta["bytes"] > sensing.LIMITS["max_json_bytes"]:
      return "json"
    try:
      obj = sensing.decode(regular(path))
      if isinstance(obj, dict) and obj.get("type") in ("node", "pdu") and "uid" in obj:
        return "equipment" if sensing.choose_json(obj) == "unrecognized" else "ambiguous_equipment"
      kind = sensing.choose_json(obj)
      return kind if kind in FIRMWARE else "json"
    except (lib.Outside, ValueError):
      return "json"
  if b"\x00" not in sample[:4096] and re.search(rb"[,;\t]", sample[:4096]) and b"\n" in sample[:4096]:
    return "table"
  return "unsupported"


def assign(group):
  roles = group.roles
  if not roles:
    return group.block("empty_group")
  logs = {k for k in roles if k.endswith(LOG)}
  parents = {n[: -len(LOG)] for n in logs}
  if not parents <= roles.keys() or logs & parents:
    return group.block("unpaired_observation")
  types = {v for k, v in roles.items() if k not in logs}
  big = {k for k, v in group.files.items() if v["bytes"] > LIMIT}
  drawings = {k for k, v in roles.items() if v == "dxf"}
  if "ambiguous_equipment" in types:
    return group.block("ambiguous_equipment")
  if logs:
    if types - {"training", "inference", "json"} or big:
      return group.block("ambiguous_observation_scope")
    group.send("declaration")
    return
  if "equipment" in types:
    if types != {"equipment"} or big:
      return group.block("incomplete_site_collection")
    group.send("inventory")
    return
  if types & {"energy", "energy_page"}:
    if len(roles) != 1 or big:
      return group.block("ambiguous_energy_source")
    group.send("notice")
    return
  if "force" in types:
    group.send("cycle")
    group.send("combined")
    return
  if drawings:
    usable = drawings - big
    if usable:
      group.send("inspection", usable)
    if big or types - {"pdf", "dxf"} or len(roles) > 32 or any("/" in p for p in roles):
      group.block("jig_requires_flat_plan_set")
    elif "pdf" in types:
      group.send("jig")
    else:
      group.block("missing_companion_sheet")
    return
  if "station_page" in types or ({"html", "pdf"} <= types):
    group.send("standby")
    return
  if types & {"table", "container"} and not types & ((FIRMWARE - {"json"}) | {"html", "pdf"}):
    group.send("recording")
    return
  if types & FIRMWARE or types & {"html", "pdf"}:
    scoped = {k for k, v in roles.items() if v in FIRMWARE | {"html", "pdf"}} - big
    if scoped:
      group.send("declaration", scoped)
    if big:
      group.block("declaration_size")
    return
  group.block("unknown_format")


def plan(root):
  check(root.is_dir() and not root.is_symlink(), "Supply an ordinary directory")
  manifest = partition.inventory(root)
  folders = sorted(root.iterdir())
  many = all(p.is_dir() for p in folders)
  check(many or all(p.is_file() for p in folders), "Mixed top-level files and groups")
  groups = {p.name: Group(p.name) for p in folders} if many else {"root": Group("root")}
  check(len(groups) <= 1000, "Group limit")
  for name, meta in manifest["entries"].items():
    label, member = name.split("/", 1) if many else ("root", name)
    group = groups[label]
    group.files[member] = meta
    group.roles[member] = classify(root / name, meta)
  for g in groups.values():
    assign(g)
  if sum("inventory" in g.jobs for g in groups.values()) > 512:
    raise ValueError("Too many independent inventories")
  return manifest, many, groups


def alias(group):
  return "A" + fingerprint(group)[7:31]
