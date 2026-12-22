"""从当前双柜工程及独立冻结的研究依据重建输入。现场证明、实物和可交付容量保持空缺。"""

from pathlib import Path
from copy import deepcopy

import numpy
import scipy

import verify_aidc_unit
from mdr.register import read, register, evidence
from texsys.evidence import canonical_digest, file_digest
from texsys.fsm import parse_fsm_spec, verify_fsm
from texsys.status import combine_statuses
from unit_design import basis as design
from unit_design.layout import positive

DEFAULT = design.DEFAULT
ROOT = design.ROOT
CRITERIA = "mdr/commissioning.json"
CONTRACT = "mdr/commissioning-items.json"
MODEL = "src/coupling.json"
SEQUENCE = "src/cooling-sequence.json"
PIN = {
  CRITERIA: "sha256:e503112bdfc237a93ea2d8b2c9ad9c32c239c6e06937f4d34b591b779840d4dc",
  CONTRACT: "sha256:be5ef686653e05d73dbb507b43a6e8e690285df38a34f6bf2f8f85acaf58c477",
}
FILES = (CRITERIA, CONTRACT, MODEL, SEQUENCE)


def snapshot(project):
  base = design.snapshot(project)[0]
  hashes = {}
  for name in FILES:
    path = project / name
    if path.resolve() != path:
      raise ValueError("控制文件不接受链接")
    hashes[name] = file_digest(path)
    if name in PIN and hashes[name] != PIN[name]:
      raise ValueError("独立判据或应交清单被改动 " + name)
  tools = [ROOT / "tools/study_aidc_unit.py", *sorted(Path(__file__).parent.glob("*.py"))]
  return {
    "base": base,
    "project": hashes,
    "tools": {f.relative_to(ROOT).as_posix(): file_digest(f) for f in tools},
    "versions": {"scipy": scipy.__version__, "numpy": numpy.__version__},
  }


def controller(project):
  payload = read(project / SEQUENCE)
  spec = parse_fsm_spec(payload)
  checks = verify_fsm(spec).as_dict()
  if (
    checks["status"] != "pass"
    or not spec.safety_critical
    or spec.state != "assumed"
    or spec.inputs.keys() != {"run", "power", "source", "flow", "ready", "stable", "reset"}
    or spec.outputs.keys() != {"pump", "cool", "store"}
    or spec.initial_state != "RUN"
    or any(p.data_type != "boolean" for p in [*spec.inputs.values(), *spec.outputs.values()])
  ):
    raise ValueError("控制器不满足运行接口或状态机静态检查")
  if any(tr.actions for tr in spec.transitions) or set(spec.parameters):
    raise ValueError("本次 SOO 只允许状态输出及显式时间常数")
  model = read(project / MODEL)
  if model.get("schema") != 1 or model["state"] != "assumed":
    raise ValueError("控制假设状态无效")
  for part, names in {
    "primary": ("mixed_water_kg", "recovery_time_s"),
    "store": ("stroke_s", "kw", "useful_kwh"),
    "backup": ("qualify_s", "restart_s", "ramp_s", "usable_ups_kwh", "rated_kw"),
    "secondary": ("rack_l_per_lane",),
    "control": ("alarm_c", "clear_c", "flow_proof_lpm"),
  }.items():
    for key in names:
      positive(model[part][key])
  for name in ("qualify_s", "restart_s"):
    if type(model["backup"][name]) is not int:
      raise ValueError("电源和启动事件须落在一秒扫描网格")
  if model["control"]["clear_c"] >= model["control"]["alarm_c"]:
    raise ValueError("报警滞回带为空")
  return {
    "model": model,
    "sequence": payload,
    "fsm": spec,
    "checks": checks,
    "e10": read(project / CRITERIA),
    "contract": read(project / CONTRACT),
  }


def bind(ctx, data, project):
  e = ctx["e10"]
  case = data["trials"]["catalog"]
  loads = case["racks"]
  if (
    set(loads) != set(e["racks"])
    or any(load["kw"] != e["rack_kw"] for load in loads.values())
    or set(case["hydraulic"]) != set(e["cdus"])
    or set(case["power"]) != {"A", "B"}
    or data["verified_service_kw"] is not None
    or data["engineering_release"]
  ):
    raise ValueError("校审范围与柜号、负荷、电源或供冷列不符")
  lanes = {r + "/" + lane for r in e["racks"] for lane in e["lanes"]}
  cfg = read(project / "src/design.json")
  if cfg["water"]["rack_split"] != [0.5, 0.5]:
    raise ValueError("必须重建每柜两组等流量初态")
  for cdu in e["cdus"]:
    if set(case["hydraulic"][cdu]["lanes"]) != lanes:
      raise ValueError("供回支路集合不完整")
  points = data["assembly"]["points"]
  expected = {
    f"{leg}/{asset}/drop/{kind}"
    for leg in ("supply", "return")
    for asset in lanes | set(e["cdus"])
    for kind in (("TT", "PT", "FT") if leg == "supply" else ("TT", "PT"))
  }
  if points.keys() != expected:
    raise ValueError("测点覆盖不足或发生漂移")
  for key, item in points.items():
    if (
      item["asset"] != key.split("/")[1]
      or item["reference"] != key[:-2] + "V"
      or item["reference"] not in data["assembly"]["valves"]
    ):
      raise ValueError("测点与接管身份不一致")
  if data["screen"] != "pass" or data["electric"]["shared"]:
    raise ValueError("稳态或独立供电列未满足试验初态")
  names = [ctx["model"][part]["asset"] for part in ("primary", "store", "backup")] + [ctx["model"]["store"]["valve"]]
  if (
    len(set(names)) != len(names)
    or any(type(n) is not str or not n.strip() for n in names)
    or set(names) & (data["layout"]["objects"].keys() | data["assembly"]["valves"].keys())
  ):
    raise ValueError("假设设备不能冒用既有位号")
  return {**ctx, "cfg": cfg, "data": data, "catalog": read(project / "src/catalog.json")}


def prepare(project, root, inputs):
  control = controller(project)
  directory = root / "dc05"
  report = verify_aidc_unit.generate(project, directory)
  if report["inputs"] != inputs["base"] or report["ifc"] != "pass" or report["documents"] == "fail":
    raise ValueError("双柜证据的原件、输入或 IFC 重读不符")
  if report["status"] != "indeterminate":
    raise ValueError("未取得可复跑的双柜研究基线")
  ctx = bind(control, read(directory / "trial.json"), project)
  ctx["digest"] = canonical_digest(inputs)
  ctx["base_digest"] = report["input_digest"]
  ctx["input_hashes"] = inputs
  for name, digest in inputs["project"].items():
    target = root / "inputs" / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes((project / name).read_bytes())
    if file_digest(target) != digest:
      raise ValueError("研究输入变动")
  return ctx


def ledger(ctx, root, cases):
  contract = read(root / "dc05/inputs/mdr/unit.json")
  old = read(root / "dc05/mdr.json")
  sources = deepcopy(old["source_index"])
  if register(contract, sources)["items"] != old["items"]:
    raise ValueError("原交付主清单无法由同版依据重建")
  extra = ctx["contract"]
  contract["items"].extend(extra["items"])
  for item in contract["items"]:
    item.setdefault("depends", []).extend(extra["parents"].get(item["id"], []))
  for key, path in {
    "basis": "inputs/" + CRITERIA,
    "sequence": "inputs/" + SEQUENCE,
    "soo": "SOO.md",
    "transitions": "transitions.csv",
    "signals": "points.csv",
    "interlocks": "interlocks.csv",
    "script": "IST.md",
    "witness": "IST.csv",
    "plant": "inputs/" + MODEL,
  }.items():
    sources[key] = evidence("pass", path, file_digest(root / path))
  wanted = [s["id"] for s in ctx["e10"]["scenarios"]]
  if set(wanted) != set(cases) or len(wanted) != len(cases):
    raise ValueError("工况缺失、增加或重复")
  sources["coverage"] = evidence("pass", "inputs/" + CRITERIA + "#/scenarios", wanted)
  sources["series"] = evidence(
    "pass", "traces/", {name: file_digest(root / "traces" / (name + ".csv")) for name in wanted}
  )
  sources["verdict"] = evidence(
    combine_statuses(x["audit"]["status"] for x in cases.values()),
    "cases.json",
    {"digest": file_digest(root / "cases.json"), "tools": ctx["input_hashes"]["tools"], "inputs": ctx["digest"]},
  )
  result = register(contract, sources)
  return {
    **result,
    "source_index": sources,
    "scope": extra["scope"],
    "authority": ctx["e10"]["authority"],
    "base_digest": ctx["base_digest"],
    "note": extra["note"],
  }
