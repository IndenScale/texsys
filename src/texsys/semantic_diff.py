"""Engineering semantic diff across Git revisions or project snapshots.

Implements ADR-0038 / Chapter 11.2 semantic review: distinguishes design edits
(SDL components/instances/ports/connections/parameters, IR racks/power/cooling,
layout pose shifts and detachments) from dependency upgrades and surfaces
diagnostic deltas for GitHub Step Summary / PR comments / CLI / MCP.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
import subprocess
import tomllib
from typing import Any

from texsys.diagnostics import collect_project_diagnostics
from texsys.project import ProjectError, inspect_project

SEMANTIC_DIFF_SCHEMA_VERSION = 1


def _read_git_file(repo_root: Path, git_ref: str, rel_to_repo: str) -> str | None:
  try:
    proc = subprocess.run(
      ["git", "show", f"{git_ref}:{rel_to_repo}"],
      cwd=repo_root,
      capture_output=True,
      text=True,
      check=False,
    )
  except OSError:
    return None
  return proc.stdout if proc.returncode == 0 else None


def _git_repo_root(root: Path) -> Path | None:
  try:
    proc = subprocess.run(
      ["git", "rev-parse", "--show-toplevel"],
      cwd=root,
      capture_output=True,
      text=True,
      check=False,
    )
  except OSError:
    return None
  if proc.returncode != 0 or not proc.stdout.strip():
    return None
  return Path(proc.stdout.strip()).resolve()


def _list_git_tree_files(repo_root: Path, git_ref: str, subprefix: str) -> list[str]:
  args = ["git", "ls-tree", "-r", "--name-only", git_ref]
  if subprefix:
    args.append(subprefix)
  try:
    proc = subprocess.run(args, cwd=repo_root, capture_output=True, text=True, check=False)
  except OSError:
    return []
  if proc.returncode != 0:
    return []
  results: list[str] = []
  prefix = f"{subprefix}/" if subprefix else ""
  for line in proc.stdout.splitlines():
    clean = line.strip()
    if not clean:
      continue
    if prefix:
      if not clean.startswith(prefix):
        continue
      results.append(clean[len(prefix) :])
    else:
      results.append(clean)
  return sorted(results)


def _load_json_safe(text: str | None) -> dict[str, Any] | None:
  if not text:
    return None
  try:
    data = json.loads(text)
    return data if isinstance(data, dict) else None
  except ValueError:
    return None


def _load_toml_safe(text: str | None) -> dict[str, Any] | None:
  if not text:
    return None
  try:
    data = tomllib.loads(text)
    return data if isinstance(data, dict) else None
  except tomllib.TOMLDecodeError:
    return None


def _connection_index(links: list) -> dict[str, Any]:
  # Named records are stable across edits. Preserve multiplicity for legacy
  # unnamed links and malformed duplicate ids without depending on list order.
  result = {}
  for link in sorted(links, key=lambda x: json.dumps(x, sort_keys=True)):
    key = link.get("id") if isinstance(link, dict) else None
    if not isinstance(key, str):
      key = json.dumps(link, sort_keys=True)
    unique = key
    while unique in result:
      unique += "#"
    result[unique] = link
  return result


def _net_index(component: dict) -> dict:
  nets = component.get("nets")
  if not isinstance(nets, dict):
    return {}
  return {
    k: {**v, "connections": sorted(v["connections"], key=str)}
    if isinstance(v, dict) and isinstance(v.get("connections"), list) else v
    for k, v in nets.items()
  }


def _changes(left, right, category, component):
  for key in sorted(left.keys() | right.keys()):
    if key not in left or key not in right or left[key] != right[key]:
      yield {
        "component": component, category: key,
        "change": "added" if key not in left else "removed" if key not in right else "modified",
        "before": left.get(key), "after": right.get(key),
      }


def _diff_sdl(rel: str, base_data: dict[str, Any] | None, head_data: dict[str, Any] | None) -> dict[str, Any] | None:
  b_comps = (base_data or {}).get("components") or {}
  h_comps = (head_data or {}).get("components") or {}
  if not isinstance(b_comps, dict):
    b_comps = {}
  if not isinstance(h_comps, dict):
    h_comps = {}

  added_components = sorted(set(h_comps) - set(b_comps))
  removed_components = sorted(set(b_comps) - set(h_comps))
  instance_changes: list[dict[str, Any]] = []
  port_changes: list[dict[str, Any]] = []
  connection_delta = 0
  connection_changes = []
  net_changes = []
  definition_changes = list(_changes(
    {k: v for k, v in (base_data or {}).items() if k != "components"},
    {k: v for k, v in (head_data or {}).items() if k != "components"}, "field", None))

  for cname in sorted(set(b_comps) & set(h_comps)):
    bc = b_comps[cname] if isinstance(b_comps[cname], dict) else {}
    hc = h_comps[cname] if isinstance(h_comps[cname], dict) else {}

    b_inst = bc.get("instances") if isinstance(bc.get("instances"), dict) else {}
    h_inst = hc.get("instances") if isinstance(hc.get("instances"), dict) else {}
    for iname in sorted(set(h_inst) - set(b_inst)):
      instance_changes.append({"component": cname, "instance": iname, "change": "added", "after": h_inst[iname]})
    for iname in sorted(set(b_inst) - set(h_inst)):
      instance_changes.append({"component": cname, "instance": iname, "change": "removed", "before": b_inst[iname]})
    for iname in sorted(set(b_inst) & set(h_inst)):
      if b_inst[iname] != h_inst[iname]:
        instance_changes.append(
          {"component": cname, "instance": iname, "change": "modified", "before": b_inst[iname], "after": h_inst[iname]}
        )

    b_ports = bc.get("ports") if isinstance(bc.get("ports"), dict) else {}
    h_ports = hc.get("ports") if isinstance(hc.get("ports"), dict) else {}
    for pname in sorted(set(h_ports) - set(b_ports)):
      port_changes.append({"component": cname, "port": pname, "change": "added"})
    for pname in sorted(set(b_ports) - set(h_ports)):
      port_changes.append({"component": cname, "port": pname, "change": "removed"})
    for pname in sorted(set(b_ports) & set(h_ports)):
      if b_ports[pname] != h_ports[pname]:
        port_changes.append({"component": cname, "port": pname, "change": "modified"})

    b_conns = bc.get("connections") if isinstance(bc.get("connections"), list) else []
    h_conns = hc.get("connections") if isinstance(hc.get("connections"), list) else []
    connection_delta += len(h_conns) - len(b_conns)
    connection_changes.extend(_changes(_connection_index(b_conns), _connection_index(h_conns), "connection", cname))
    net_changes.extend(_changes(_net_index(bc), _net_index(hc), "net", cname))
    ignored = {"ports", "instances", "nets", "connections"}
    definition_changes.extend(_changes({k:v for k,v in bc.items() if k not in ignored},
                                       {k:v for k,v in hc.items() if k not in ignored}, "field", cname))

  if not any((added_components, removed_components, instance_changes, port_changes,
              connection_changes, net_changes, definition_changes)):
    return None
  return {
    "file": rel,
    "added_components": added_components,
    "removed_components": removed_components,
    "instance_changes": instance_changes,
    "port_changes": port_changes,
    "connection_delta": connection_delta,
    "connection_changes": connection_changes,
    "net_changes": net_changes,
    "definition_changes": definition_changes,
  }


def _ir_summary(data: dict[str, Any] | None) -> dict[str, Any]:
  if not data:
    return {"rack_count": 0, "total_it_power_kw": 0.0, "ac_count": 0, "cdu_count": 0}
  racks = data.get("racks") if isinstance(data.get("racks"), list) else []
  ac_units = data.get("ac_units") if isinstance(data.get("ac_units"), list) else []
  cdus = data.get("cdus") if isinstance(data.get("cdus"), list) else []
  total_kw = 0.0
  for r in racks:
    if isinstance(r, dict):
      p = r.get("power_kw", r.get("rated_power_kw", 0.0))
      if isinstance(p, (int, float)) and math.isfinite(p):
        total_kw += float(p)
  return {
    "rack_count": len(racks),
    "total_it_power_kw": round(total_kw, 3),
    "ac_count": len(ac_units),
    "cdu_count": len(cdus),
  }


def _diff_ir(rel: str, base_data: dict[str, Any] | None, head_data: dict[str, Any] | None) -> dict[str, Any] | None:
  if base_data == head_data:
    return None
  before = _ir_summary(base_data)
  after = _ir_summary(head_data)
  return {
    "file": rel,
    "before": before,
    "after": after,
    "deltas": {
      "rack_count": after["rack_count"] - before["rack_count"],
      "total_it_power_kw": round(after["total_it_power_kw"] - before["total_it_power_kw"], 3),
      "ac_count": after["ac_count"] - before["ac_count"],
      "cdu_count": after["cdu_count"] - before["cdu_count"],
    },
  }


def _diff_layout(rel: str, base_data: dict[str, Any] | None, head_data: dict[str, Any] | None) -> dict[str, Any] | None:
  b_pl = (base_data or {}).get("placements")
  h_pl = (head_data or {}).get("placements")
  if not isinstance(b_pl, dict):
    b_pl = {}
  if not isinstance(h_pl, dict):
    h_pl = {}
  added = sorted(set(h_pl) - set(b_pl))
  removed = sorted(set(b_pl) - set(h_pl))
  moved: list[dict[str, Any]] = []
  detached: list[str] = []
  for name in sorted(set(b_pl) & set(h_pl)):
    bp, hp = b_pl[name], h_pl[name]
    if bp == hp:
      continue
    if isinstance(hp, dict) and hp.get("detached_from") and not (isinstance(bp, dict) and bp.get("detached_from")):
      detached.append(name)
    bpos = bp.get("position") if isinstance(bp, dict) else None
    hpos = hp.get("position") if isinstance(hp, dict) else None
    moved.append({"name": name, "before": bpos, "after": hpos})
  if not (added or removed or moved or detached):
    return None
  return {"file": rel, "added": added, "removed": removed, "moved": moved, "newly_detached": detached}


def _budget_limit_direction(
  op_before: str | None,
  limit_before: Any,
  op_after: str | None,
  limit_after: Any,
) -> str:
  if not isinstance(limit_before, (int, float)) or not isinstance(limit_after, (int, float)):
    return "modified"
  if limit_before == limit_after and op_before == op_after:
    return "unchanged"
  if op_before == op_after:
    if op_after in {"<=", "<"}:
      return "relaxed" if limit_after > limit_before else "tightened"
    if op_after in {">=", ">"}:
      return "relaxed" if limit_after < limit_before else "tightened"
  return "modified"


def _diff_requirements(rel: str, base_data: dict[str, Any] | None, head_data: dict[str, Any] | None) -> dict[str, Any] | None:
  b_reqs = {
    r["id"]: r
    for r in ((base_data or {}).get("requirements") or [])
    if isinstance(r, dict) and isinstance(r.get("id"), str)
  }
  h_reqs = {
    r["id"]: r
    for r in ((head_data or {}).get("requirements") or [])
    if isinstance(r, dict) and isinstance(r.get("id"), str)
  }
  added_reqs = sorted(set(h_reqs) - set(b_reqs))
  removed_reqs = sorted(set(b_reqs) - set(h_reqs))
  modified_reqs: list[dict[str, Any]] = []
  waiver_changes: list[dict[str, Any]] = []

  for rid in sorted(set(b_reqs) & set(h_reqs)):
    br, hr = b_reqs[rid], h_reqs[rid]
    if br != hr:
      bw, hw = br.get("waiver"), hr.get("waiver")
      if bw != hw:
        waiver_changes.append({"id": rid, "before": bw, "after": hw})
      modified_reqs.append({"id": rid, "title": hr.get("title") or br.get("title")})

  b_buds = {
    b["id"]: b
    for b in ((base_data or {}).get("budgets") or [])
    if isinstance(b, dict) and isinstance(b.get("id"), str)
  }
  h_buds = {
    b["id"]: b
    for b in ((head_data or {}).get("budgets") or [])
    if isinstance(b, dict) and isinstance(b.get("id"), str)
  }
  budget_changes: list[dict[str, Any]] = []
  for bid in sorted(set(b_buds) | set(h_buds)):
    if bid not in b_buds:
      budget_changes.append({"id": bid, "change": "added", "after": h_buds[bid]})
    elif bid not in h_buds:
      budget_changes.append({"id": bid, "change": "removed", "before": b_buds[bid]})
    elif b_buds[bid] != h_buds[bid]:
      bb, hb = b_buds[bid], h_buds[bid]
      direction = _budget_limit_direction(bb.get("operator"), bb.get("limit"), hb.get("operator"), hb.get("limit"))
      budget_changes.append(
        {
          "id": bid,
          "change": direction,
          "before": {"operator": bb.get("operator"), "limit": bb.get("limit"), "unit": bb.get("unit", "")},
          "after": {"operator": hb.get("operator"), "limit": hb.get("limit"), "unit": hb.get("unit", "")},
        }
      )

  if not (added_reqs or removed_reqs or modified_reqs or waiver_changes or budget_changes):
    return None
  return {
    "file": rel,
    "added_requirements": added_reqs,
    "removed_requirements": removed_reqs,
    "modified_requirements": modified_reqs,
    "waiver_changes": waiver_changes,
    "budget_changes": budget_changes,
  }


def _diff_dependencies(base_toml: dict[str, Any] | None, head_toml: dict[str, Any] | None) -> list[dict[str, Any]]:
  b_deps = (base_toml or {}).get("dependencies") or {}
  h_deps = (head_toml or {}).get("dependencies") or {}
  if not isinstance(b_deps, dict):
    b_deps = {}
  if not isinstance(h_deps, dict):
    h_deps = {}
  changes: list[dict[str, Any]] = []
  for name in sorted(set(b_deps) | set(h_deps)):
    if name not in b_deps:
      changes.append({"package": name, "change": "added", "after": h_deps[name]})
    elif name not in h_deps:
      changes.append({"package": name, "change": "removed", "before": b_deps[name]})
    elif b_deps[name] != h_deps[name]:
      changes.append({"package": name, "change": "modified", "before": b_deps[name], "after": h_deps[name]})
  return changes


def compute_semantic_diff(
  root: Path,
  *,
  base_ref: str = "HEAD",
  base_dir: Path | None = None,
) -> dict[str, Any]:
  """Compute engineering semantic diff between base_ref (or base_dir) and current workspace."""
  resolved = root.expanduser().resolve()
  project = inspect_project(resolved)
  src_dir = project.source if project else "src"

  def list_head_files() -> list[str]:
    files: list[str] = []
    if (resolved / "texsys.toml").is_file():
      files.append("texsys.toml")
    src_root = resolved / src_dir
    if src_root.is_dir():
      for p in sorted(src_root.rglob("*.json")):
        if p.is_file():
          files.append(p.relative_to(resolved).as_posix())
    return sorted(set(files))

  def read_head(rel: str) -> str | None:
    p = resolved / rel
    return p.read_text(encoding="utf-8") if p.is_file() else None

  base_label: str
  base_files: list[str]
  read_base: Any

  if base_dir is not None:
    base_root = base_dir.expanduser().resolve()
    if not base_root.is_dir():
      raise ProjectError(f"Base directory does not exist: {base_root}")
    base_label = str(base_root)
    base_files = []
    if (base_root / "texsys.toml").is_file():
      base_files.append("texsys.toml")
    b_src = base_root / src_dir
    if b_src.is_dir():
      for p in sorted(b_src.rglob("*.json")):
        if p.is_file():
          base_files.append(p.relative_to(base_root).as_posix())
    def read_base(rel: str) -> str | None:
      return (base_root / rel).read_text(encoding="utf-8") if (base_root / rel).is_file() else None
  else:
    repo_root = _git_repo_root(resolved)
    if repo_root is None:
      raise ProjectError("Project is not inside a Git repository; pass --base-dir to compare two directories.")
    subprefix = "" if resolved == repo_root else resolved.relative_to(repo_root).as_posix()
    base_label = base_ref
    all_git = _list_git_tree_files(repo_root, base_ref, subprefix)
    base_files = [f for f in all_git if f == "texsys.toml" or (f.startswith(f"{src_dir}/") and f.endswith(".json"))]
    def read_base(rel: str) -> str | None:
      return _read_git_file(repo_root, base_ref, f"{subprefix}/{rel}" if subprefix else rel)

  head_files = list_head_files()
  all_files = sorted(set(base_files) | set(head_files))

  sdl_diffs: list[dict[str, Any]] = []
  ir_diffs: list[dict[str, Any]] = []
  layout_diffs: list[dict[str, Any]] = []
  req_diffs: list[dict[str, Any]] = []
  study_diffs = []

  for rel in all_files:
    if rel.endswith(".sdl.json"):
      d = _diff_sdl(rel, _load_json_safe(read_base(rel)), _load_json_safe(read_head(rel)))
      if d:
        sdl_diffs.append(d)
    elif rel.endswith(".study.json"):
      before, after = _load_json_safe(read_base(rel)) or {}, _load_json_safe(read_head(rel)) or {}
      for change in _changes(before, after, "section", None):
        study_diffs.append({"file": rel, **change})
    elif rel.endswith(".ir.json"):
      d = _diff_ir(rel, _load_json_safe(read_base(rel)), _load_json_safe(read_head(rel)))
      if d:
        ir_diffs.append(d)
    elif rel.endswith(".placement.json"):
      d = _diff_layout(rel, _load_json_safe(read_base(rel)), _load_json_safe(read_head(rel)))
      if d:
        layout_diffs.append(d)
    elif rel == f"{src_dir}/requirements.json" or rel.endswith(".requirements.json"):
      d = _diff_requirements(rel, _load_json_safe(read_base(rel)), _load_json_safe(read_head(rel)))
      if d:
        req_diffs.append(d)

  dep_diffs = _diff_dependencies(_load_toml_safe(read_base("texsys.toml")), _load_toml_safe(read_head("texsys.toml")))

  diagnostics = collect_project_diagnostics(resolved) if project is not None else []
  err_count = sum(1 for d in diagnostics if d.severity == "error")
  warn_count = sum(1 for d in diagnostics if d.severity == "warning")

  req_trace_summary: dict[str, Any] | None = None
  if project is not None:
    trace_path = resolved / project.build / "reports" / "requirements-trace.json"
    trace_data = _load_json_safe(trace_path.read_text(encoding="utf-8") if trace_path.is_file() else None)
    if trace_data and isinstance(trace_data.get("summary"), dict):
      req_trace_summary = {
        "status": trace_data.get("status"),
        "profile": trace_data.get("profile"),
        "summary": trace_data["summary"],
      }

  has_changes = bool(sdl_diffs or study_diffs or ir_diffs or layout_diffs or req_diffs or dep_diffs)
  return {
    "schema_version": SEMANTIC_DIFF_SCHEMA_VERSION,
    "project": project.name if project else resolved.name,
    "base": base_label,
    "has_changes": has_changes,
    "dependencies": dep_diffs,
    "sdl": sdl_diffs,
    "studies": study_diffs,
    "ir": ir_diffs,
    "layouts": layout_diffs,
    "requirements": req_diffs,
    "requirements_trace": req_trace_summary,
    "diagnostics": {
      "total": len(diagnostics),
      "errors": err_count,
      "warnings": warn_count,
      "top": [
        {"rule_id": d.rule_id, "tier": d.tier, "severity": d.severity, "file": d.file, "message": d.message}
        for d in diagnostics[:10]
      ],
    },
  }


def format_semantic_diff_markdown(diff: dict[str, Any]) -> str:
  """Render semantic diff as GitHub Step Summary / PR Review Markdown."""
  lines = [
    f"## Texsys Semantic Diff — `{diff['project']}`",
    "",
    f"- **Base**: `{diff['base']}`",
    f"- **Design/Dependency Changes**: `{'yes' if diff['has_changes'] else 'none'}`",
    f"- **Current Diagnostics**: `{diff['diagnostics']['errors']} error(s)`, `{diff['diagnostics']['warnings']} warning(s)` (total `{diff['diagnostics']['total']}`)",
    "",
  ]

  if diff["dependencies"]:
    lines.append("### Dependency Changes (`texsys.toml`)")
    for dep in diff["dependencies"]:
      lines.append(f"- `{dep['package']}`: **{dep['change']}**")
    lines.append("")

  for change in diff.get("studies", []):
    lines.append(f"- Study `{change['file']}` · `{change['section']}` {change['change']}")

  if diff["sdl"]:
    lines.append("### SDL Topology & Parameter Changes")
    for item in diff["sdl"]:
      lines.append(f"- **`{item['file']}`**:")
      if item["added_components"]:
        lines.append(f"  - Added components: {', '.join(f'`{c}`' for c in item['added_components'])}")
      if item["removed_components"]:
        lines.append(f"  - Removed components: {', '.join(f'`{c}`' for c in item['removed_components'])}")
      for ic in item["instance_changes"]:
        lines.append(f"  - Instance `{ic['component']}.{ic['instance']}`: **{ic['change']}**")
      if item["port_changes"]:
        lines.append(f"  - Port changes: `{len(item['port_changes'])}`")
      for kind in ("connection", "net", "definition"):
        for change in item.get(kind + "_changes", []):
          name = change.get(kind, change.get("field"))
          line = f"  - {kind} `{change['component'] or 'document'}.{name}` {change['change']}"
          if kind == "connection":
            for side in ("before", "after"):
              record = change[side]
              if isinstance(record, dict):
                line += f" {side} `{record.get('from')} → {record.get('to')}`"
          lines.append(line)
      if item["connection_delta"]:
        lines.append(f"  - Connection count delta: `{item['connection_delta']:+d}`")
    lines.append("")

  if diff["ir"]:
    lines.append("### Facility IR Changes")
    for item in diff["ir"]:
      d = item["deltas"]
      lines.append(
        f"- **`{item['file']}`**: racks `{item['before']['rack_count']} -> {item['after']['rack_count']}` (`{d['rack_count']:+d}`), "
        f"IT power `{item['before']['total_it_power_kw']} -> {item['after']['total_it_power_kw']} kW` (`{d['total_it_power_kw']:+.3f} kW`), "
        f"CDUs `{item['before']['cdu_count']} -> {item['after']['cdu_count']}`"
      )
    lines.append("")

  if diff["layouts"]:
    lines.append("### Authoritative Layout Changes (`.placement.json`)")
    for item in diff["layouts"]:
      bits: list[str] = []
      if item["added"]:
        bits.append(f"added={len(item['added'])}")
      if item["removed"]:
        bits.append(f"removed={len(item['removed'])}")
      if item["moved"]:
        bits.append(f"moved={len(item['moved'])}")
      if item["newly_detached"]:
        bits.append(f"newly_detached={','.join(item['newly_detached'])}")
      lines.append(f"- **`{item['file']}`**: {', '.join(bits)}")
    lines.append("")

  if diff.get("requirements"):
    lines.append("### Requirements & Performance Budget Changes")
    for item in diff["requirements"]:
      lines.append(f"- **`{item['file']}`**:")
      if item["added_requirements"]:
        lines.append(f"  - Added requirements: {', '.join(f'`{r}`' for r in item['added_requirements'])}")
      if item["removed_requirements"]:
        lines.append(f"  - Removed requirements: {', '.join(f'`{r}`' for r in item['removed_requirements'])}")
      for mr in item["modified_requirements"]:
        lines.append(f"  - Modified requirement `{mr['id']}` ({mr.get('title', '')})")
      for wc in item["waiver_changes"]:
        lines.append(f"  - Waiver changed on `{wc['id']}`")
      for bc in item["budget_changes"]:
        if bc["change"] in {"relaxed", "tightened", "modified"}:
          b0, b1 = bc["before"], bc["after"]
          lines.append(
            f"  - Budget `{bc['id']}` **{bc['change']}**: "
            f"`{b0.get('operator')} {b0.get('limit')} {b0.get('unit', '')}` -> "
            f"`{b1.get('operator')} {b1.get('limit')} {b1.get('unit', '')}`"
          )
        else:
          lines.append(f"  - Budget `{bc['id']}`: **{bc['change']}**")
    lines.append("")

  if diff.get("requirements_trace"):
    rt = diff["requirements_trace"]
    s = rt["summary"]
    lines.append("### Active Requirements Trace Summary")
    lines.append(
      f"- **Status**: `{rt['status']}` (`profile={rt['profile']}`), "
      f"pass=`{s.get('passed')}` fail=`{s.get('failed')}` indeterminate=`{s.get('indeterminate')}` waived=`{s.get('waived')}`"
    )
    lines.append("")

  if diff["diagnostics"]["top"]:
    lines.append("### Active Diagnostics (Top 10)")
    for diag in diff["diagnostics"]["top"]:
      lines.append(f"- `[{diag['tier']}/{diag['severity']}]` `{diag['rule_id']}` (`{diag['file']}`): {diag['message']}")
    lines.append("")

  return "\n".join(lines)
