"""TexSys professional drawing target, no desktop or host plugin dependency."""

import hashlib
import json
import csv
import io
from itertools import pairwise
from pathlib import Path, PurePosixPath
from texsys.packages import TexsysPackage
from texsys.project import inspect_project
from texsys.targets import Artifact, TargetDefinition, TargetResult
from texsys.sdl_text import parse_sdl_text
from texsys.evidence import canonical_digest
from .catalog import CATALOG, MEDIA
from .symbol_basis import SCOPE
from .export import svg, cad, cadname
from .layout import project
from .locator import location_csv
from .modelspace import modelspace
from .registers import duty, DUTY_COLUMNS
from .pagination import paginate
from .projection import project_sdl
from .review import review
from .graph import Invalid
from .thermal_projection import balance_csv
from .service_projection import bind_services, route_csv


def read_inputs(context):
  info = inspect_project(context.root)
  allowed = {"source", "overlay", "model", "services", "service_input"}
  if {"services", "service_input"} & set(context.scope) and not {"services", "service_input", "model"} <= set(
    context.scope
  ):
    raise ValueError("a service projection needs declared inputs, computed services and SDL")
  if set(context.scope) - allowed or "source" not in context.scope:
    raise ValueError("unknown drawing scope")
  paths = {}
  for k, v in context.scope.items():
    ref = PurePosixPath(v)
    if not ref.parts or ref.is_absolute() or ".." in ref.parts or ref.parts[0] not in (info.source, info.assets):
      raise ValueError(f"invalid drawing path: {v}")
    path = context.root / v
    if path.resolve() != path or not path.is_file():
      raise ValueError(f"missing or linked drawing input: {v}")
    paths[k] = path
  return paths


def inputs(context):
  return tuple(sorted(p.relative_to(context.root).as_posix() for p in read_inputs(context).values()))


def equipment_csv(book):
  buffer = io.StringIO()
  writer = csv.writer(buffer, lineterminator="\n")
  extended = any(s.get("duties") for s in book["sheets"] if s["profile"] == "LIST")
  writer.writerow(["位号", "用途", "类型", "规格或工况", "功能依据", "参数依据"] + (DUTY_COLUMNS if extended else []))
  for sheet in book["sheets"]:
    if sheet["profile"] != "LIST":
      continue
    for tag in sheet["tags"]:
      row = book["objects"][tag]
      extra = [""] * len(DUTY_COLUMNS) if extended else []
      if tag in sheet.get("duties", {}):
        extra = duty(book, tag, sheet["duties"][tag])
      writer.writerow(
        [tag, row["name"], row["kind"], row.get("detail") or "待核", row["basis"], row.get("detail_basis", "?"), *extra]
      )
  return "\ufeff" + buffer.getvalue()


def connection_csv(book, pages):
  """Preserve the difference between model ancestry, sheet terminals and field evidence."""
  buffer = io.StringIO()
  writer = csv.writer(buffer, lineterminator="\n")
  writer.writerow(
    [
      "图号",
      "连接标识",
      "起点",
      "图上起端口",
      "终点",
      "图上末端口",
      "介质或信号",
      "反向",
      "图面来源",
      "SDL连接链",
      "连接依据",
    ]
  )
  for sheet, page in zip(book["sheets"], pages, strict=True):
    ancestry = {}
    for trace in sheet.get("trace", []):
      path = trace["path"]
      mode = (
        "展开"
        if len(path) > 2
        else "映射"
        if path != trace["endpoints"]
        else "缩并"
        if len(trace["source"]) > 1
        else "直连"
      )
      for a, b in pairwise(path):
        if (a, b) in ancestry:
          raise Invalid("BOOK.SDL", sheet["id"], f"ambiguous source for {a}>{b}")
        ancestry[a, b] = mode, " / ".join(trace["source"])
    for edge in page["routes"]:
      a, b = edge["src"], edge["dst"]
      mode, chain = ancestry.get((a, b), ("取样" if edge["role"] == "tap" else "图页声明", ""))
      writer.writerow(
        [
          page["id"],
          edge["id"],
          a,
          edge["ports"][0],
          b,
          edge["ports"][1],
          edge["medium"],
          "是" if edge["reverse"] else "否",
          mode,
          chain,
          edge.get("basis", page["link_basis"]),
        ]
      )
  return "\ufeff" + buffer.getvalue()


def catalog_csv():
  buffer = io.StringIO()
  writer = csv.writer(buffer, lineterminator="\n")
  writer.writerow(
    [
      "符号",
      "名称",
      "族",
      "图块",
      "端口",
      "类别",
      "方向",
      "X 向右 mm",
      "Y 向下 mm",
      "可选",
      "画法参照",
      "版本",
      "参照范围",
      "画法边界",
    ]
  )
  for kind, item in sorted(CATALOG.items()):
    for pid, port in sorted(item["ports"].items()):
      writer.writerow(
        [
          kind,
          item["title"],
          item["family"],
          cadname(kind, 1),
          pid,
          port["kind"],
          port["direction"],
          port["x"],
          port["y"],
          "是" if port["optional"] else "否",
          item["reference"],
          item["version"],
          SCOPE[item["reference_scope"]],
          item["reference_note"],
        ]
      )
  return "\ufeff" + buffer.getvalue()


def build(context):
  paths = read_inputs(context)
  book = json.loads(paths["source"].read_text())
  overlay = json.loads(paths["overlay"].read_text()) if "overlay" in paths else {}
  try:
    if "water_balance" in book and "model" not in paths:
      raise Invalid("PFD.HEAT", "book", "water balance requires an SDL model")
    if "model" in paths:
      model = paths["model"].read_text()
      model = parse_sdl_text(model) if paths["model"].suffix == ".sdl" else json.loads(model)
      book = project_sdl(book, model)
    if "service_trace" in book or any(
      "route_data" in entry for s in book["sheets"] for k in ("streams", "feeders") for entry in s.get(k, {}).values()
    ):
      raise Invalid("BOOK.SERVICE", "book", "route data must come from the declared service report")
    proof = {}
    if "services" in paths:
      services = {k: json.loads(paths[k].read_text()) for k in ("service_input", "services")}
      bind_services(book, model, services["service_input"], services["services"])
      proof = {"service_basis": services}
    book, placement = paginate(book, overlay)
    pages = project(book, placement)
    report = review(book, pages)
    drawing = cad(pages)
    editable, windows = modelspace(drawing, pages)
  except Invalid as e:
    raise ValueError(f"{paths['source']}:1 {e}") from e
  out = context.build_path / Path(context.output or "plant/drawing.json").parent
  if Path(context.output or "drawing.json").name != "drawing.json":
    raise ValueError("expected drawing.json output")
  out.mkdir(parents=True, exist_ok=True)
  artifacts = []
  written = []

  def save(uid, name, content, kind="authoritative"):
    file = out / name
    if not isinstance(content, str):
      content = json.dumps(content, ensure_ascii=False, sort_keys=True, allow_nan=False, indent=2) + "\n"
    file.write_text(content, encoding="utf-8")
    written.append(file)
    artifacts.append(Artifact(uid, file.relative_to(context.root).as_posix(), kind))

  if all(p["profile"] == "LEGEND" for p in pages):
    save("port-index", "ports.csv", catalog_csv())
    save("catalog", "symbols.json", CATALOG)
  if "model" in paths:
    save("system-model", "system.sdl.json", model)
  if book.get("grid_refs"):
    save("plot-locations", "locations.csv", location_csv(book, pages))
  if "water_balance" in book:
    save("heat-balance", "water-balance.csv", balance_csv(book))
  if "service_trace" in book:
    save("service-routes", "service-routes.csv", route_csv(book))
  if any(p["profile"] == "LIST" for p in pages):
    save("equipment-list", "equipment.csv", equipment_csv(book))
  if any(p["routes"] for p in pages):
    save("drawing-connections", "connections.csv", connection_csv(book, pages))
  for i, page in enumerate(pages):
    save(f"diagram-{i}", page["id"] + ".svg", svg(page))
    if page["routes"]:
      save(f"evidence-{i}", page["id"] + ".basis.svg", svg(page, review=True), "diagnostic")
  save("cad", "plant.dxf", drawing)
  save("cad-model", "model.dxf", editable)
  save("cad-windows", "windows.csv", windows)
  save(
    "drawing-model", "drawing.json", dict(schema=1, source=book, medium=MEDIA, catalog=CATALOG, pages=pages, **proof)
  )
  save(
    "discipline-review",
    "review.json",
    dict(
      report,
      source_digest=canonical_digest(book),
      placement_digest=canonical_digest(overlay),
      sha256={p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in written},
    ),
    "diagnostic",
  )
  return TargetResult(
    artifacts=tuple(artifacts), details={"sheets": len(pages), "engineering_acceptance": "indeterminate"}
  )


class PlantDrafting(TexsysPackage):
  name = "plant-drafting"
  version = "0.1.0"

  def targets(self):
    return (
      TargetDefinition("plant:drawings", self.name, self.version, build, input_patterns=inputs, named_output=True),
    )


package = PlantDrafting()
