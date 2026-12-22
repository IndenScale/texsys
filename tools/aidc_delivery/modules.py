"""Materialize the actually instantiated portion of a lock-verified SDL catalog."""

from collections import Counter
import json
from math import isfinite
from pathlib import Path

from texsys.evidence import file_digest
from texsys.formal import resolve_sdl_imports
from texsys.library import library_entries
from texsys.sdl_catalog import read_sdl_catalog


def fit_margins(envelope, part):
  if any(not isinstance(dims, (list, tuple)) or len(dims) != 3 or
         any(type(x) not in (float, int) or not isfinite(x) or x <= 0 for x in dims) for dims in (envelope, part)):
    raise ValueError("装配和被引用部件均需三轴正尺寸")
  return [round((a-b)*1000, 5) for a,b in zip(envelope, part, strict=True)]


def collect(root, out, models, copy):
  catalog = read_sdl_catalog(root / "src", root)
  if any(d.status == "fail" for d in catalog.diagnostics):
    raise ValueError("项目库或锁定模块未通过校核")
  entries = library_entries(set(catalog.documents))
  by_doc, nodes, leaves = {}, {}, set()

  def visit(document, component, prefix):
    if document not in by_doc:
      imported, errors = resolve_sdl_imports(catalog.documents, entries, document)
      if errors:
        raise ValueError(f"装配引用无法解析 {errors}")
      by_doc[document] = imported
    definition = catalog.documents[document]["components"][component]
    for key, binding in definition.get("instances", {}).items():
      path = prefix + key
      ref = binding["component"]
      source, kind = by_doc[document].get(ref, (document, ref))
      child = catalog.documents[source]["components"][kind]
      parameters = {**child.get("behavior", {}).get("parameters", {}), **binding.get("parameters", {})}
      nodes[path] = {"document": source, "component": kind, "parameters": parameters}
      visit(source, kind, path + "/")
      if not child.get("instances"):
        leaves.add(path)

  visit("system.sdl.json", catalog.documents["system.sdl.json"]["root"], "")
  if leaves != {item["id"] for item in models["bom"]["items"]}:
    raise ValueError("装配树的末级实例与本次 BOM 不一致")
  counts = Counter((row["document"], row["component"]) for row in nodes.values())
  modules, specs = {}, {}
  for document in sorted(by_doc):
    if document not in catalog.modules:
      continue
    entry = catalog.files[document]
    manifest = catalog.modules[document]
    name = catalog.documents[document]["root"]
    declaration = catalog.documents[document]["components"][name]
    relative = Path("families") / Path(document).parent
    if relative.is_absolute() or ".." in relative.parts:
      raise ValueError("模块路径越界")
    assets = {key: spec["path"] for key, spec in manifest["assets"].items()}
    exports = {}
    for key, file in {"entry": entry.name, "manifest": "module.toml", **assets}.items():
      copy(entry.parent, file, file_digest(entry.parent/file), out/relative)
      exports[key] = (relative/file).as_posix()
    spec = json.loads((out/exports["specification"]).read_text()) if "specification" in exports else {}
    specs[document] = spec
    modules[document] = {"name": manifest["name"], "version": manifest["version"], "component": name,
                         "port_count": len(declaration.get("ports", {})), "count": counts[document, name],
                         "connection_limits": {k: v["max_connections"] for k,v in declaration.get("ports", {}).items()
                                               if k in {"branch_supply", "branch_return"} and v["kind"] == "tcs-bmqc"},
                         "exports": exports, "size_m": spec.get("envelope_m"), "basis": spec.get("basis", ""),
                         "state": spec.get("state", "pending")}
  cases = []
  for document, spec in specs.items():
    # Only compare a directly imported base unit with the declared equipment envelope.
    # Other references, e.g. a busway tap-off in a busway system, are not the whole assembly.
    base = spec.get("ocp_base_unit")
    if not base:
      continue
    children = [source for source, _ in by_doc[document].values() if str(Path(source).parent) == base]
    if len(children) != 1 or children[0] not in specs:
      raise ValueError(f"{document} 缺少锁定基准族")
    child = children[0]
    gap = fit_margins(spec["envelope_m"], specs[child]["envelope_m"])
    targets = sorted(k for k, v in nodes.items() if v["document"] == document and
                     v["component"] == modules[document]["component"])
    cases.append({"assembly": document, "base": child, "instances": targets, "margin_mm": gap,
                  "direct_fit": "excluded" if min(gap) < 0 else "pending"})
  return {"modules": modules, "nodes": nodes, "compatibility": cases}
