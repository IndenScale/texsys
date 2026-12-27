"""TexSys professional drawing target, no desktop or host plugin dependency."""

import hashlib
import json
import csv
import io
from pathlib import Path, PurePosixPath
from texsys.packages import TexsysPackage
from texsys.project import inspect_project
from texsys.targets import Artifact, TargetDefinition, TargetResult
from texsys.sdl_text import parse_sdl_text
from texsys.evidence import canonical_digest
from .catalog import CATALOG, MEDIA
from .export import svg, cad, cadname
from .layout import project
from .pagination import paginate
from .projection import project_sdl
from .review import review
from .graph import Invalid


def read_inputs(context):
  info = inspect_project(context.root)
  if set(context.scope) - {"source", "overlay", "model"} or "source" not in context.scope:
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
  writer.writerow(["位号", "用途", "类型", "规格或工况", "依据"])
  for sheet in book["sheets"]:
    if sheet["profile"] != "LIST":
      continue
    for tag in sheet["tags"]:
      row = book["objects"][tag]
      writer.writerow([tag, row["name"], row["kind"], row.get("detail") or "待核", row["basis"]])
  return "\ufeff" + buffer.getvalue()


def catalog_csv():
  buffer = io.StringIO()
  writer = csv.writer(buffer, lineterminator="\n")
  writer.writerow(
    ["符号", "名称", "族", "图块", "端口", "类别", "方向", "X 向右 mm", "Y 向下 mm", "可选", "画法参照", "版本"]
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
        ]
      )
  return "\ufeff" + buffer.getvalue()


def build(context):
  paths = read_inputs(context)
  book = json.loads(paths["source"].read_text())
  overlay = json.loads(paths["overlay"].read_text()) if "overlay" in paths else {}
  try:
    if "model" in paths:
      model = paths["model"].read_text()
      model = parse_sdl_text(model) if paths["model"].suffix == ".sdl" else json.loads(model)
      book = project_sdl(book, model)
    book, placement = paginate(book, overlay)
    pages = project(book, placement)
    report = review(book, pages)
    drawing = cad(pages)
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
  if any(p["profile"] == "LIST" for p in pages):
    save("equipment-list", "equipment.csv", equipment_csv(book))
  for i, page in enumerate(pages):
    save(f"diagram-{i}", page["id"] + ".svg", svg(page))
    if page["routes"]:
      save(f"evidence-{i}", page["id"] + ".basis.svg", svg(page, review=True), "diagnostic")
  save("cad", "plant.dxf", drawing)
  save("drawing-model", "drawing.json", dict(schema=1, source=book, medium=MEDIA, catalog=CATALOG, pages=pages))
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
