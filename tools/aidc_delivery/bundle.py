"""Build an offline engineering handover from a verified TexSys project run."""

import csv
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import tomllib

from texsys.build_records import build_freshness
from texsys.evidence import canonical_digest, file_digest, write_json
from texsys.project_operations import run_project_operation

from .books import chapters, render_atlas, render_book
from .construction import construction, usd_projection
from .geometry import geometry
from .modules import collect
from .options import compare
from .phasing import phase
from .printed import printed_evidence
from .selection import assess, study
from .transient import inputs, simulate

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
REGISTRY = REPO / "spec/standards/invariants-registry.json"
MARKER = "texsys-aidc-delivery/1"
DEFAULT_PROJECT = REPO / "examples/datacenter-reference-design"
SPATIAL = """site site-grading site-storm-study architecture exit-access-study structure structure-gravity
roof-actions roof-assembly lateral-study equipment-foundations layout pod-layout fire-egress fire-systems-study
power-study power-installation power-routing facility-power-study generator-yard fuel-study fuel-system telecom telecom-study
fws-network fws-network-study fws-thermal-parameters fws-transient tcs-study air-study cw-study wet-utility-study
wet-utilities""".split()
FILES = {**{key: f"build/datacenter-reference/spatial/{key}.json" for key in SPATIAL},
         "review": "build/review/aidc-discipline-review.json", "bom": "build/datacenter-reference/bom.json",
         "design-checks": "build/datacenter-reference/design-checks.json",
         "ifc-validation": "build/ifc/aidc-coordination.validation.json",
         "ifc-map": "build/ifc/aidc-coordination.sources.json"}


def read(path):
  return json.loads(path.read_text(encoding="utf-8"))


def _ensure_current(root, report):
  if report["status"] != "pass" or report["requested_targets"] != ["review-package"]:
    raise ValueError("必须成功执行完整 review-package")
  state = build_freshness(root, report)
  if not state["current"] or read(root/"build/build.json")["record_digest"] != report["record_digest"]:
    raise ValueError(f"源输入、工具、锁或本次构建已变化，请重建。{state['freshness']}")


def _copy(root, path, digest, destination):
  raw = root/path
  if Path(path).is_absolute() or ".." in Path(path).parts or raw.resolve() != raw or file_digest(raw) != digest:
    raise ValueError(f"文件来源或摘要不匹配 {path}")
  target = destination/path
  target.parent.mkdir(parents=True, exist_ok=True)
  shutil.copyfile(raw, target)
  if file_digest(target) != digest:
    raise ValueError(f"复制期间文件已变化 {path}")


def snapshot(root, out, report):
  _ensure_current(root, report)
  declared = {}
  for row in report["artifacts"]:
    path = row["path"]
    if not (row["published"] and row["complete"]) or not path.startswith("build/") or path in declared:
      raise ValueError(f"产物未完整发布或重复 {path}")
    declared[path] = row["digest"]
    _copy(root, path, row["digest"], out)
  for record in report["inputs"]:
    _copy(root, record["path"], record["digest"], out)
  write_json(out/"build/build.json", report)
  models = {key: read(out/path) for key, path in FILES.items()}
  review = models["review"]
  if (not review["evidence_complete"] or review["dependencies_digest"] != file_digest(out/"texsys.lock")
      or review["input_digest"] != report["input_digest"]):
    raise ValueError("专业审查证据与输入不一致")
  for subject in review["disciplines"].values():
    for ref in subject["artifacts"]:
      if declared.get(ref["file"]) != ref["digest"]:
        raise ValueError(f"专业证据已过期 {ref['file']}")
  ifc = "build/ifc/aidc-coordination.ifc"
  if (models["ifc-validation"]["status"] != "pass"
      or any(models[key]["ifc_digest"] != declared[ifc] for key in ("ifc-map", "ifc-validation"))):
    raise ValueError("BIM 回读或来源映射不一致")
  targets = tomllib.loads((out/"texsys.toml").read_text())["build"]["targets"]
  sheets, cad, numbers = {}, {}, []
  # Optional detail targets in the manifest may belong to a different issue.
  for key in targets["review-package"]["dependencies"]:
    if key not in targets:
      continue
    target = targets[key]
    path = target.get("output", "")
    if path.endswith(".dxf"):
      cad[key] = path
    if target["using"] != "sheet:compose":
      continue
    info = read(out/(path.removesuffix(".svg")+"-sheet.json"))
    if path not in declared or info["composition"] != "valid":
      raise ValueError(f"图纸缺失或未通过版面检查 {key}")
    number, total = (int(part) for part in info["metadata"]["sheet"].split("/"))
    numbers.append((number, total))
    sheets[Path(path).stem] = {**info["metadata"], "file": path}
  if (not sheets or not cad or not set(cad.values()) <= declared.keys()
      or len({v["drawing_number"] for v in sheets.values()}) != len(sheets)):
    raise ValueError("缺少图纸、CAD 或图号重复")
  if sorted(numbers) != [(i+1, len(sheets)) for i in range(len(sheets))]:
    raise ValueError("图册页号、顺序或页数不一致")
  models["catalog"] = collect(root, out, models, _copy)
  return models, dict(sorted(sheets.items(), key=lambda item: int(item[1]["sheet"].split("/")[0]))), cad


def _csv(path, data):
  rows = list(data)
  if not rows:
    raise ValueError(f"缺少清单数据 {path.name}")
  with path.open("w", encoding="utf-8-sig", newline="") as stream:
    table = csv.DictWriter(stream, fieldnames=list(rows[0]))
    table.writeheader()
    for row in rows:
      values = {}
      for key, value in row.items():
        if isinstance(value, (dict, list)):
          value = json.dumps(value, ensure_ascii=False)
        if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
          value = "'"+value
        values[key] = value
      table.writerow(values)


def _print(out, file):
  chrome = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
  if not chrome.is_file():
    raise ValueError("打印需要已安装的 Google Chrome")
  with tempfile.TemporaryDirectory(prefix="texsys-print-") as profile:
    pdf = out/(file+".pdf")
    run = subprocess.run([str(chrome), "--headless=new", "--no-first-run", "--disable-background-networking",
                          "--user-data-dir="+profile, "--no-pdf-header-footer", "--print-to-pdf="+str(pdf),
                          "--virtual-time-budget=15000", (out/(file+".html")).as_uri()],
                         capture_output=True, timeout=180)
    if run.returncode or not pdf.is_file() or not pdf.read_bytes().startswith(b"%PDF-"):
      raise ValueError(f"Chrome 未能打印 {file}。{run.stderr.decode(errors='replace')[-800:]}")


def _print_atlas(out, sheets, *, batch_size=54):
  # Chrome can abort a large single print job even when it exits with status zero.
  # Keep the drawing references relative to their original root. No raster conversion.
  ordered = list(sheets.items())
  if len(ordered) <= batch_size:
    _print(out, "drawings")
    return
  merge = shutil.which("pdfunite")
  if not merge:
    raise ValueError("分册印刷后合并 A3 图册需要 Poppler 的 pdfunite")
  with tempfile.TemporaryDirectory(dir=out, prefix=".press-") as temp:
    work = Path(temp)
    volumes = []
    for i in range(0, len(ordered), batch_size):
      rows = {k: {**v, "file": (out/v["file"]).as_uri()} for k, v in ordered[i:i+batch_size]}
      name = f"volume-{i+1}"
      (work/(name+".html")).write_text(render_atlas(rows))
      _print(work, name)
      volumes.append(work/(name+".pdf"))
    subprocess.run([merge, *volumes, out/"drawings.pdf"], check=True, timeout=120)


def tool_inputs():
  paths = [REGISTRY, REPO/"tools/deliver_aidc.py", REPO/"uv.lock",
           *sorted(p for p in HERE.rglob("*") if p.suffix in {".py", ".html", ".css", ".js", ".mjs"})]
  return {str(p.relative_to(REPO)): file_digest(p) for p in paths}


def _inventory(directory):
  entries = sorted(directory.rglob("*"))
  if any(p.is_symlink() for p in entries):
    raise ValueError("证据目录不能包含符号链接")
  return {str(p.relative_to(directory)): file_digest(p) for p in entries
          if p.is_file() and p != directory/"manifest.json" and p.name != ".DS_Store"}


def _compile(out, models, sheets, cad, stamp, pdf):
  source = {key: read(out/"src"/(key+".json")) for key in (
    "delivery", "selection-library", "assurance-library", "design-basis", "electrical-study", "generator-yard")}
  for k, data in source.items():
    if data["schema_version"] != (2 if k == "design-basis" else 1):
      raise ValueError(f"{k} 输入版本不受支持")
  cfg = source["delivery"]
  programme = construction(models, models["ifc-map"], cfg["construction"])
  install = phase(out, models, cfg["construction"], programme, stamp)
  _csv(out/"installation.csv", install)
  cae = simulate(inputs(models, source["generator-yard"]["electrical"]), cfg["transient"])
  selection = study(models, source["selection-library"], cfg["candidate_studies"], programme)
  cae["options"] = compare(cae, models["generator-yard"], models["fuel-system"], source["generator-yard"]["electrical"],
                           selection["parts"], cfg["resilience"])
  review = assess(models, source, read(REGISTRY), selection, programme, cae)
  pages = chapters(models, source, programme, selection, cae)
  files = {**FILES, "construction": "construction.json", "transient": "transient.json",
           "installation": "installation.csv"}
  for key, result in (("construction", programme), ("transient", cae), ("selection", selection),
                      ("assurance", review), ("calculations", pages), ("sheets", sheets)):
    write_json(out/(key+".json"), {"snapshot": stamp, "data": result})
  (out/"construction.usda").write_text(usd_projection(programme))
  _csv(out/"construction.csv", programme["activities"].values())
  _csv(out/"lifts.csv", programme["lifts"].values())
  _csv(out/"assets.csv", ({"asset": name, **asset} for name, asset in selection["assets"].items()))
  _csv(out/"families.csv", ({"document": key, **module} for key, module in selection["modules"].items()))
  _csv(out/"equipment.csv", ({"id": row["id"], "family": row["family"], "quantity": row["quantity"],
                            "unit": row["unit"], "wbs": row["wbs"], "specifications": row["specifications"],
                            **selection["item_index"][row["id"]]}
                           for row in selection["items"]))
  _csv(out/"substitutions.csv", selection["substitutions"])
  _csv(out/"couplings.csv", selection["coupling_study"])
  _csv(out/"replacement.csv", ({"asset": name, "door": door, **limits, "asset_upright_status": row["upright"]}
                               for name, row in selection["replacement"].items() for door, limits in row["doors"].items()))
  _csv(out/"valves.csv", ({"id": k, **v} for k, v in selection["valves"].items()))
  _csv(out/"materials.csv", ({"section": k, "material": selection["material"], **v} for k, v in selection["pipes"].items()))
  _csv(out/"standards.csv", review["standards"])
  _csv(out/"practice.csv", review["practice"])
  _csv(out/"alternatives.csv", cae["options"]["trials"])
  _csv(out/"sizing.csv", ({"case": key, "blackout_s": case["blackout_s"], "derate": case["derate"],
                          **case["sizing"]} for key, case in cae["cases"].items()))
  _csv(out/"transient.csv", ({"case": key, **dict(zip(cae["trace_columns"], row, strict=True))}
                            for key, case in cae["cases"].items() for row in case["trace"]))
  _csv(out/"catalog.csv", ({"model": key, "kind": kind, "parameters": val, "basis": scope,
                            "source": selection["sources"][ref][0], "url": selection["sources"][ref][1]}
                          for key, (ref, kind, val, scope) in selection["parts"].items()))
  status = "fail" if any(item["base_status"] == "fail" for item in review["practice"]) else cae["cases"]["transfer"]["status"]
  data = {"plan": programme, "mesh": geometry(out, programme), "cae": cae, "review": review, "sheets": sheets, "cad": cad, "pages": pages,
          "snapshot": stamp, "status": status, "files": files, "ifc": models["ifc-validation"],
          "printed": pdf, "selection": {k: v for k, v in selection.items() if k != "item_index"}}
  inline = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).replace("<", r"\u003c")
  template = (HERE/"view/index.html").read_text()
  script = "\n".join((HERE/"view"/name).read_text() for name in ("scene.js", "view.js"))
  (out/"index.html").write_text(template.replace("/*STYLE*/", (HERE/"view/style.css").read_text())
                              .replace("/*SCRIPT*/", script).replace("/*DATA*/", inline))
  (out/"calculations.html").write_text(render_book(pages, sheets, files, stamp[:23]))
  (out/"drawings.html").write_text(render_atlas(sheets))
  return {"status": status, "drawings": len(sheets), "cad": len(cad), "families": len(selection["families"]),
          "assets": len(selection["assets"]), "items": len(selection["items"]), "modules": len(selection["modules"]),
          "models": len(selection["parts"]), "chapters": len(pages), "days": programme["duration_days"],
          "ifc_solids": models["ifc-validation"]["geometry_checked"], "phased_primitives": len(install),
          "engineering_acceptance": review["decision"]}


def location(root):
  if (root/"build").is_symlink() or (root/"build/delivery").is_symlink():
    raise ValueError("交付路径不可经符号链接")
  return root/"build/delivery"


def _receipt(path):
  receipt = read(path/"manifest.json")
  if (receipt.get("schema") != MARKER or receipt.get("files") != _inventory(path)
      or receipt.get("digest") != canonical_digest({k: v for k, v in receipt.items() if k != "digest"})):
    raise ValueError("交付清单或目录已变化，原目录已保留")
  actual = {"drawings.pdf", "calculations.pdf"}.intersection(receipt["files"])
  if actual != set(receipt.get("printing", {})) or len(actual) == 1:
    raise ValueError("打印图册与计算书必须同时提供并登记回读记录")
  return receipt


def verify(root):
  root = root.resolve()
  path = location(root)
  receipt = _receipt(path)
  if receipt["tools"] != tool_inputs():
    raise ValueError("交付工具已变化，必须重建")
  report = read(path/"build/build.json")
  if receipt["snapshot"] != canonical_digest([report["input_digest"], report["toolchain_digest"], receipt["tools"]]):
    raise ValueError("输入版本失配")
  # Recompute rather than trusting a rehashed engineering result.
  with tempfile.TemporaryDirectory(dir=path.parent, prefix=".replay-") as work:
    replay = Path(work).resolve()
    models, sheets, cad = snapshot(root, replay, report)
    printing = receipt.get("printing", {})
    result = _compile(replay, models, sheets, cad, receipt["snapshot"], bool(printing))
    expected = {k: v for k, v in receipt["files"].items() if k not in ("drawings.pdf", "calculations.pdf")}
    if result != receipt["summary"] or expected != _inventory(replay):
      raise ValueError("计算结果、工程证据或离线视图与独立重放不一致")
    if printing and printed_evidence(path, result) != printing:
      raise ValueError("PDF 页数、纸幅或回读记录不一致")
    _ensure_current(root, report)
  return receipt["summary"]


def deliver(root, pdf=False):
  root = root.resolve()
  path = location(root)
  tools = tool_inputs()
  result = run_project_operation(root, "build", {"targets": ["review-package"]}, timeout=1200)
  if result["status"] != "pass":
    raise ValueError(f"上游构建未通过 {result['report']}")
  report = read(Path(result["report"]))
  stamp = canonical_digest([report["input_digest"], report["toolchain_digest"], tools])
  with tempfile.TemporaryDirectory(dir=path.parent, prefix=".delivery-") as work:
    out = Path(work)/"result"
    out.mkdir()
    models, sheets, cad = snapshot(root, out, report)
    summary = _compile(out, models, sheets, cad, stamp, pdf)
    printing = {}
    if pdf:
      _print(out, "calculations")
      _print_atlas(out, sheets)
      printing = printed_evidence(out, summary)
    if tools != tool_inputs():
      raise ValueError("生成期间复核程序或依据发生变化")
    _ensure_current(root, report)
    manifest = {"schema": MARKER, "summary": summary, "snapshot": stamp, "tools": tools,
                "printing": printing, "files": _inventory(out)}
    write_json(out/"manifest.json", {**manifest, "digest": canonical_digest(manifest)})
    old = Path(work)/"previous"
    if path.exists():
      _receipt(path)
      path.rename(old)
    try:
      out.rename(path)
      return verify(root)
    except BaseException:
      if path.exists():
        path.rename(out)
      if old.exists():
        old.rename(path)
      raise


def reset(root):
  path = location(root)
  if path.exists():
    _receipt(path)
    shutil.rmtree(path)

