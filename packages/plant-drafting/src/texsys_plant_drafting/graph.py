"""Graph contracts and review. No drawing or IO dependencies. Missing evidence is never a pass."""

from __future__ import annotations

from collections import defaultdict, Counter
from itertools import pairwise
import math
import re

from .catalog import ACTUATED, NON_RETURN, CATALOG, MEDIA, SIGNALS, WATER

PROCESS = {"PFD", "PID", "FIRE", "WATER"}
PROFILES = PROCESS | {"SLD", "CTRL", "BFD", "LIST", "LEGEND", "CEM", "LIQUID", "INTERFACE"}
ID = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,39}\Z")
IMPLICIT = {"bus", "header", "block", "grid", "boundary"}
RULES = {
  "BOOK.SECTION": "按总管和母线连续分幅，续页不能丢支路或重复统计",
  "BOOK.ID": "图号、位号与端口标识唯一，必填字段可读",
  "BOOK.REF": "跨页引用存在并包含对应对象",
  "BOOK.SOURCE": "引用的依据必须登记，未核实对象不得冒充实装",
  "BOOK.ZONE": "按最终图块或首个接点核实图号、目标位号与纸面分区",
  "BOOK.SERVICE": "布线实长、弯头与每相端子仅计一次，对齐参算模型和求解电流",
  "BOOK.SDL": "所选模型的连接和设备覆盖，图中新增候选不替换模型端口",
  "MAP.CUT": "开放边界、设备类型与假设路径分列，不据不完整拓扑签发施工图",
  "MAP.HEAT": "液冷双侧可传热，不能在跨侧连接中交换质量",
  "MAP.SENSE": "两根引压管按高低压分别落点，控制与反馈方向一致",
  "MAP.ALARM": "水路、监视和报警分区，不能从未知接口推导启泵",
  "MAP.RESERVE": "备用转换标为备选路径，不推导并列或互锁",
  "LINK.END": "每个连接两端可解，禁止自环、重边与孤点",
  "LINK.MEDIA": "连接介质与专业相符，水、电与信号分开",
  "LINK.PORT": "符号用途与端口的方向和介质一致",
  "BFD.FLOW": "输入与输出边界完整，功能链连通且不含设备级回流",
  "PFD.PATH": "每支路从一侧总管到另一侧，不丢失分支、循环或设备",
  "PFD.RETURN": "循环水系统保留供回方向",
  "PFD.HEAT": "按实际流向核对闭式水网的混合温度、能量及流股边界",
  "PFD.VALUE": "每支路有唯一工况编号、介质与流量或明确的未知值",
  "PID.TRAIN": "有隔离、过滤、泵出口止回与维护边界的典型泵组",
  "PID.TAP": "测点落在实际管段，测点位号与功能一致",
  "PID.DP": "差压两端分开取样，泵按设计升压、过滤按设计压降核对高低侧",
  "PID.ACT": "执行机构可追到控制图，不能只画无驱动阀体",
  "SLD.RADIAL": "进线、母线、出线、末端唯一可达，无环及悬空回路",
  "SLD.TRANSFER": "双电源在指定转换装置汇合，双输入身份、互锁依据及单输出分别核对",
  "SLD.PROTECT": "试算回路有上游保护接口，保护定值与容量待核不作合规结论",
  "SLD.TABLE": "回路表一线一列，电流、载流量、来源与单位可追溯",
  "CTRL.IO": "控制、输入、输出及反馈按信号类别接线并有点号",
  "CTRL.LOOP": "测量、控制器、执行器和反馈对象可辨",
  "LIQUID.PORT": "设施侧与技术冷却侧各自成对，机柜 A、B 回路不得串接",
  "LIQUID.SEPARATE": "两套设施侧接口、两台 CDU 与一台双回路机柜的端口投影一致",
  "CEM.IDENTITY": "报警或联动矩阵引用同册自控点号，输入、输出角色明确",
  "CEM.COVER": "每一行至少关联一个输出，每个输出可追到原因",
  "CEM.TIMING": "检查延时和复位字段，未知不得显示为零",
  "FIRE.WATER": "消防水与工艺水不混接，消防专用末端有来水路径",
  "WATER.BRANCH": "给水支路含隔离和防倒流位置，介质区分",
  "LIST.DUTY": "水泵、流股和馈线由同一实例连接，参数逐列可追溯",
  "LEGEND.MEDIA": "本册实际使用的介质与信号均有线型、线宽和代号",
  "LIST.COVER": "设备编号唯一，表图双向核对，无遗漏",
  "LEGEND.COVER": "图例覆盖使用的符号，端口与图块一致",
  "LAYOUT.PIN": "锁位可解且未修改工程连接，失效锁位不得静默丢失",
  "PAPER.CLASH": "图形与标注不压线、不越界，无不明交叉或重叠",
  "PAPER.FACE": "圈内功能代号、回路编号及其定位与设备实例对应",
  "PAPER.PORT": "端点落在符号端口或母线，正交且连续",
  "PAPER.DENSITY": "印迹密度与网格覆盖率在工程筛查范围内",
  "PAPER.TYPE": "按成图毫米控制字高及线宽分级",
  "CAD.MODEL": "模型空间、同名视图、锁定视口、图层、原始图元及端口属性一致",
  "CAD.REUSE": "可复用符号块、属性、介质分层、独立线型与纸空间",
}


class Invalid(ValueError):
  def __init__(self, rule, where, reason):
    self.rule = rule
    self.where = where
    self.reason = reason
    super().__init__(f"{rule} [{where}] {reason}")

  def finding(self):
    return dict(rule=self.rule, where=self.where, detail=self.reason, status="fail")


def require(ok, rule, where, reason):
  if not ok:
    raise Invalid(rule, where, reason)


def finite(x):
  return type(x) in (float, int) and math.isfinite(x)


def identifier(x):
  return isinstance(x, str) and ID.fullmatch(x)


def chain(tags, medium):
  return [[a, b, medium] for a, b in pairwise(tags)]


def family(kind):
  return CATALOG[kind]["family"] if kind in CATALOG else kind


def tag_of(sheet):
  tags = {v for a, b, _ in sheet.get("links", []) for v in (a, b)}
  return tags | {t[2] for t in sheet.get("taps", [])} | set(sheet.get("specimens", []))


def related_tags(sheet):
  return tag_of(sheet) | {tag for t in sheet.get("trace", []) for tag in t["endpoints"]}


def takeoffs(sheet, objects):
  """Resolve two independent physical pressure connections from one instrument tag.

  The positive differential follows the declared design duty. Do not guess polarity
  across a header, two different machines, or an arbitrary pair of taps.
  """
  sid = sheet["id"]
  edges = {(a, b) for a, b, _ in sheet.get("links", [])}
  result = {}
  groups = defaultdict(list)
  for tap in sheet.get("taps", []):
    require(
      sheet["profile"] == "PID" and isinstance(tap, list) and len(tap) == 3 and all(isinstance(t, str) for t in tap),
      "PID.TAP",
      sid,
      "invalid takeoff",
    )
    a, b, tag = tap
    span = (a, b)
    require(span in edges and span not in result and tag in objects, "PID.TAP", sid, str(tap))
    kind = objects[tag]["kind"]
    require(family(kind) == "instrument" and tag.startswith(kind + "-"), "PID.TAP", sid, tag)
    result[span] = (tag, "tap")
    groups[tag].append(span)
  for tag, spans in groups.items():
    if objects[tag]["kind"] != "PDT":
      require(len(spans) == 1, "PID.TAP", sid, tag)
      continue
    require(len(spans) == 2, "PID.DP", sid, tag + " requires two distinct takeoffs")
    upstream, downstream = spans
    if upstream[1] != downstream[0]:
      upstream, downstream = downstream, upstream
    center = objects[upstream[1]]["kind"]
    lift = center in {"pump", "inline-pump"}
    require(
      upstream[1] == downstream[0] and upstream[0] != downstream[1] and (lift or center in {"filter", "strainer"}),
      "PID.DP",
      sid,
      tag + " must straddle one pump or filter on a single branch",
    )
    result[upstream] = (tag, "low" if lift else "high")
    result[downstream] = (tag, "high" if lift else "low")
  return result


def check_book(book):
  """No inference from drawing coordinates. Check book references before projecting."""
  require(isinstance(book, dict) and book.get("schema") == 1, "BOOK.ID", "book", "expected schema 1")
  require(type(book.get("grid_refs", False)) is bool, "BOOK.ZONE", "book", "grid_refs must be boolean")
  objects = book.get("objects", {})
  pages = book.get("sheets", [])
  require(
    isinstance(pages, list)
    and pages
    and isinstance(objects, dict)
    and (objects or all(p.get("profile") == "LEGEND" for p in pages)),
    "BOOK.ID",
    "book",
    "empty book",
  )
  for field in ["project", "revision", "date", "stage"]:
    require(isinstance(book.get(field), str) and book[field].strip(), "BOOK.ID", field, "missing book metadata")
  for tag, obj in objects.items():
    require(
      identifier(tag) and isinstance(obj, dict) and obj.get("name") and obj.get("kind") in (set(CATALOG) | IMPLICIT),
      "BOOK.ID",
      tag,
      "unknown equipment or blank name",
    )
    require(
      obj.get("basis") == "?" or obj.get("basis") in book.get("sources", {}),
      "BOOK.SOURCE",
      tag,
      "missing evidence code, use ? for assumption",
    )
    for field in ("name", "detail", "process"):
      code = obj.get(field + "_basis", "?")
      require(
        code == "?" or (code in book.get("sources", {}) and bool(obj.get(field))),
        "BOOK.SOURCE",
        tag,
        f"missing {field} or evidence for it",
      )
  require(
    not book.get("instances") and all("project" not in s for s in pages),
    "BOOK.SDL",
    "book",
    "unbound instance rules or projection",
  )
  require(
    isinstance(book.get("notes"), list) and 0 < len(book["notes"]) <= 3, "BOOK.ID", "notes", "one to three scope notes"
  )
  require(
    all(identifier(k) and isinstance(v, str) and v.strip() for k, v in book.get("sources", {}).items()),
    "BOOK.SOURCE",
    "sources",
    "unresolved evidence",
  )
  index = {}
  for s in pages:
    sid = s.get("id")
    require(
      identifier(sid)
      and sid.casefold() not in {k.casefold() for k in index}
      and len(sid) <= 31
      and sid.lower() not in {"model", "layout1"}
      and not sid.lower().endswith(".basis")
      and s.get("profile") in PROFILES
      and s.get("title"),
      "BOOK.ID",
      sid,
      "duplicate or unknown sheet",
    )
    index[sid] = s
    require(
      s.get("link_basis", "?") == "?" or s["link_basis"] in book.get("sources", {}),
      "BOOK.SOURCE",
      sid,
      "unknown relationship evidence",
    )
    if "edge_basis" in s:
      codes = s["edge_basis"]
      require(
        isinstance(codes, dict)
        and s.get("links")
        and s.get("link_basis", "?") == "?"
        and all(isinstance(v, str) and (v == "?" or v in book.get("sources", {})) for v in codes.values()),
        "BOOK.SOURCE",
        sid,
        "invalid per-link evidence or contradictory blanket source",
      )
    require(
      s["profile"] == "INTERFACE" or not any(k in s for k in ("specimens", "contracts", "discipline", "views")),
      "MAP.CUT",
      sid,
      "interface fields on closed sheet",
    )
    require(s.get("caption"), "BOOK.ID", sid, "missing scope")
    require(len(set(s.get("refs", []))) == len(s.get("refs", [])), "BOOK.REF", sid, "duplicate sheet link")
    if s["profile"] in ("LIST", "LEGEND", "CEM"):
      require(not (s.get("links") or s.get("taps")), "LINK.END", sid, "no networks on schedules")
      if s["profile"] == "CEM":
        continue
      if s["profile"] == "LEGEND":
        symbols = s.get("symbols", [])
        require(
          symbols and len(symbols) == len(set(symbols)) and set(symbols) <= set(CATALOG),
          "LEGEND.COVER",
          sid,
          "invalid symbols",
        )
      else:
        require(s.get("tags") and set(s["tags"]) <= set(objects), "LIST.COVER", sid, "missing equipment")
      continue
    edges = set()
    for link in s.get("links", []):
      require(isinstance(link, list) and len(link) == 3, "LINK.END", sid, "invalid edge")
      a, b, m = link
      require(a in objects and b in objects and a != b and (a, b) not in edges, "LINK.END", sid, f"{a} -> {b}")
      edges.add((a, b))
      require(m in MEDIA, "LINK.MEDIA", sid, m)
    require(edges, "LINK.END", sid, "empty drawing")
    takeoffs(s, objects)
    if "edge_basis" in s:
      required = {a + ">" + b for a, b in edges} | {a + ":" + b + ">" + t for a, b, t in s.get("taps", [])}
      require(set(s["edge_basis"]) == required, "BOOK.SOURCE", sid, "coverage of relationship evidence")
    require(set(s.get("specimens", [])) <= set(objects), "BOOK.ID", sid, "unknown type reference")
  for s in pages:
    for ref in s.get("refs", []):
      require(ref != s["id"] and ref in index, "BOOK.REF", s["id"], ref)
    for tag, (ref, device) in s.get("members", {}).items():
      require(
        s["profile"] == "BFD"
        and tag in tag_of(s)
        and ref in s.get("refs", [])
        and ref in index
        and device in tag_of(index[ref]),
        "BOOK.REF",
        s["id"],
        f"{tag} / {device}",
      )
    for tag, ref in s.get("cross", {}).items():
      require(
        ref in s.get("refs", []) and ref in index and ref != s["id"] and tag in tag_of(s) and tag in tag_of(index[ref]),
        "BOOK.REF",
        s["id"],
        f"{tag} / {ref}",
      )
  used = set().union(*(tag_of(s) for s in pages))
  require(used == set(objects), "LIST.COVER", "book", f"unprojected objects {sorted(set(objects) - used)}")
  views = {k for s in pages for k in s.get("views", {}).values()}
  illustrated = [kind for s in pages if s["profile"] == "LEGEND" for kind in s["symbols"]]
  require(
    len(illustrated) == len(set(illustrated))
    and (not illustrated or ({o["kind"] for o in objects.values()} | views) - IMPLICIT <= set(illustrated)),
    "LEGEND.COVER",
    "book",
    "missing or repeated legend",
  )
  return index


class Network:
  def __init__(self, book, sheet):
    self.sheet = sheet
    self.sid = sheet["id"]
    self.profile = sheet["profile"]
    self.objects = book["objects"]
    self.kinds = {tag: self.objects[tag]["kind"] for tag in tag_of(sheet)}
    self.links = {(a, b): m for a, b, m in sheet.get("links", [])}
    self.outs = defaultdict(list)
    self.ins = defaultdict(list)
    self.nodes = set()
    self.runs = []
    self.takeoffs = takeoffs(sheet, self.objects) if self.profile == "PID" else {}
    self.alerts = []
    self.rank = {}
    for (a, b), m in sorted(self.links.items()):
      self.outs[a].append(b)
      self.ins[b].append(a)
      self.nodes.update([a, b])
    if self.profile != "INTERFACE":
      self.ok(
        not any(CATALOG.get(k, {}).get("interface_only") for k in self.kinds.values()),
        "MAP.CUT",
        "interface-only symbol in a closed profile",
      )
    if self.profile == "INTERFACE":
      from .interfaces import validate_interfaces

      validate_interfaces(self)
    elif self.profile in PROCESS:
      self.process()
    elif self.profile == "SLD":
      self.electrical()
    elif self.profile in {"CTRL", "BFD"}:
      self.functional()
    elif self.profile == "CEM":
      self.matrix(book)
    elif self.profile == "LIQUID":
      self.liquid()

  def liquid(self):
    self.ok(self.sheet.get("origin", {}).get("medium") == "liquid", "LIQUID.PORT", "liquid sheets require source ports")
    self.ports = {tuple(row["endpoints"]): row["ports"] for row in self.sheet["trace"]}
    self.ok(set(self.ports) == set(self.links), "LIQUID.PORT", "no elided or added connections")
    used = []
    edges = []
    for rack in sorted(k for k in self.nodes if self.kinds[k] == "liquid-rack"):
      group = []
      for side in ("a", "b"):
        cdu = [t for t in self.ins[rack] if self.ports[t, rack][1] == "tcs_in_" + side]
        self.ok(len(cdu) == 1 and self.kinds[cdu[0]] == "cdu", "LIQUID.SEPARATE", rack + "." + side)
        c = cdu[0]
        fs = [t for t in self.ins[c] if self.kinds[t] == "fws"]
        self.ok(len(fs) == 1, "LIQUID.SEPARATE", c + " facility side")
        f = fs[0]
        for a, b, m, x, y in [
          (f, c, "FWS-S", "supply", "facility_in"),
          (c, f, "FWS-R", "facility_out", "return"),
          (c, rack, "TCS-S", "tcs_supply", "tcs_in_" + side),
          (rack, c, "TCS-R", "tcs_out_" + side, "tcs_return"),
        ]:
          self.ok(
            self.links.get((a, b)) == m and self.ports.get((a, b)) == [x, y],
            "LIQUID.PORT",
            a + "." + x + " to " + b + "." + y,
          )
          edges.append((a, b))
        group.append((f, c))
        used.extend([f, c])
      self.runs.append((rack, group))
      used.append(rack)
    self.ok(
      Counter(used) == Counter(self.nodes) and Counter(edges) == Counter(self.links.keys()),
      "LIQUID.SEPARATE",
      "one terminal per physical port",
    )
    self.pending("LIQUID.SEPARATE", "仅校核接口。热工、压降及双路失效容量未核定")

  def matrix(self, book):
    s = self.sheet
    source = s.get("control")
    ctrl = next((p for p in book["sheets"] if p["id"] == source and p["profile"] == "CTRL"), None)
    self.ok(ctrl and source in s.get("refs", []), "CEM.IDENTITY", "link a control schedule")
    self.points = {
      ctrl["points"][a + ">" + b]["id"]: (m, ctrl["points"][a + ">" + b]["name"], b if m in ("AI", "DI") else a)
      for a, b, m in ctrl["links"]
    }
    rows = s.get("causes", [])
    columns = s.get("effects", [])
    self.ok(
      rows
      and columns
      and len(set(columns)) == len(columns)
      and all(t in self.points and self.points[t][0] in ("AO", "DO") for t in columns),
      "CEM.IDENTITY",
      "output point",
    )
    used = set()
    causes = set()
    for row in rows:
      key = row.get("input")
      self.ok(
        key in self.points and self.points[key][0] in ("AI", "DI") and row.get("condition"), "CEM.IDENTITY", str(key)
      )
      item = (key, row["condition"])
      self.ok(item not in causes, "CEM.IDENTITY", "duplicate cause")
      causes.add(item)
      cells = row.get("actions", {})
      self.ok(
        cells
        and set(cells) <= set(columns)
        and all(isinstance(a, str) and a.strip() and a != "—" for a in cells.values()),
        "CEM.COVER",
        key,
      )
      self.ok(
        all(self.points[tag][2] == self.points[key][2] for tag in cells),
        "CEM.IDENTITY",
        "cross-controller action needs an explicit interface",
      )
      used.update(cells)
      delay = row.get("delay_s")
      self.ok(delay is None or finite(delay) and delay >= 0, "CEM.TIMING", key)
      if delay is None or not row.get("reset"):
        self.pending("CEM.TIMING", key + " 延时或复位方式未定")
    self.ok(used == set(columns), "CEM.COVER", "unused output")

  def ok(self, condition, code, reason):
    require(condition, code, self.sid, reason)

  def pending(self, code, reason):
    self.alerts.append(dict(rule=code, status="indeterminate", where=self.sid, detail=reason))

  def trace(self, start, neighbor, stop, rule):
    run = [start, neighbor]
    while not stop(run[-1]):
      tag = run[-1]
      self.ok(len(self.ins[tag]) == len(self.outs[tag]) == 1, rule, f"{tag} is not a two-port component")
      nxt = self.outs[tag][0]
      self.ok(nxt not in run, rule, f"unresolved cycle {tag}")
      run.append(nxt)
    return run

  def process(self):
    headers = sorted(t for t in self.nodes if self.kinds[t] == "header")
    self.ok(len(headers) == 2, "PFD.PATH", "a sheet section requires two explicitly tagged manifolds")
    self.headers = self.sheet.get("headers", headers)
    self.ok(sorted(self.headers) == headers, "PFD.PATH", "unknown manifold")
    used = []
    for h in self.headers:
      for n in self.outs[h]:
        run = self.trace(h, n, lambda t: t in headers, "PFD.PATH")
        self.ok(len(run) > 2 and run[-1] != h, "PFD.PATH", str(run))
        used.extend(pairwise(run))
        self.runs.append(run)
    self.ok(Counter(used) == Counter(self.links.keys()), "PFD.PATH", "unreachable cycle or repeated edge")
    self.ok(all(m in WATER for m in self.links.values()), "LINK.MEDIA", "expected water circuit")
    table = self.sheet.get("streams", {})
    ids = set()
    for run in self.runs:
      kinds = [self.kinds[t] for t in run[1:-1]]
      self.ok(all(family(k) == "water" for k in kinds), "LINK.PORT", str(run))
      media = {self.links[e] for e in pairwise(run)}
      for left, device, right in zip(run, run[1:], run[2:]):
        m0 = self.links[left, device]
        m1 = self.links[device, right]
        if m0 != m1:
          allowed = {"evaporator": ("CHWR", "CHWS"), "coil": ("CHWS", "CHWR")}
          self.ok(allowed.get(self.kinds[device]) == (m0, m1), "LINK.MEDIA", f"unmarked media change at {device}")
        elif self.kinds[device] in {"evaporator", "coil"} and m0 in {"CHWS", "CHWR"}:
          self.ok(False, "LINK.MEDIA", f"missing supply/return change at {device}")
      stream = table.get(run[1], {})
      self.ok(
        identifier(stream.get("id")) and stream["id"] not in ids, "PFD.VALUE", f"missing or repeated stream ID {run[1]}"
      )
      ids.add(stream["id"])
      self.ok(
        "head" not in stream or stream["head"] is None or finite(stream["head"]) and stream["head"] >= 0,
        "PFD.VALUE",
        "head",
      )
      if stream.get("flow") is None:
        self.pending("PFD.VALUE", run[1] + " 流量待核")
      else:
        self.ok(
          finite(stream["flow"]) and (stream["flow"] >= 0 or media == {"BP"} and kinds == ["bypass"]),
          "PFD.VALUE",
          run[1],
        )
      if self.profile in ("PID", "FIRE"):
        for j, k in enumerate(kinds):
          if k not in ("pump", "inline-pump"):
            continue
          isol = {"gate", "ball", "butterfly"}
          before, after = kinds[:j], kinds[j + 1 :]
          self.ok(
            bool(set(before) & isol)
            and any(kind in NON_RETURN and set(after[i + 1 :]) & isol for i, kind in enumerate(after))
            and (
              self.profile == "FIRE" or "strainer" in before and bool(set(before[: before.index("strainer")]) & isol)
            ),
            "PID.TRAIN",
            run[j + 1] + " pump train incomplete",
          )
        for tag in run:
          if self.kinds[tag] in ACTUATED:
            self.ok(tag in self.sheet.get("cross", {}), "PID.ACT", tag + " actuator reference missing")
      if self.profile == "WATER":
        self.ok(
          media == {"W"} and bool(set(kinds) & NON_RETURN) and bool({"gate", "ball", "butterfly"} & set(kinds)),
          "WATER.BRANCH",
          str(run),
        )
      if self.profile == "FIRE":
        self.ok(media == {"FH"} and "hydrant" in kinds, "FIRE.WATER", str(run))
    self.ok(set(table) == {r[1] for r in self.runs}, "PFD.VALUE", "orphan stream metadata")
    if self.sheet.get("closed", False):
      self.ok(
        {r[0] for r in self.runs if self.links[r[0], r[1]] != "BP"} == set(headers), "PFD.RETURN", "missing return path"
      )
      if all(finite(x.get("flow")) for x in table.values()):
        drift = sum((1 if r[0] == self.headers[0] else -1) * table[r[1]]["flow"] for r in self.runs)
        self.ok(abs(drift) < 0.01, "PFD.RETURN", f"net flow {drift:.2f} m3/h")
      else:
        self.pending("PFD.RETURN", "缺少闭合校核所需流量")
    if self.profile == "FIRE":
      self.pending("FIRE.WATER", "水力、覆盖与联动待核")
    if self.profile == "PID":
      self.ok(self.sheet.get("taps"), "PID.TAP", "no measurement takeoffs")
    self.runs.sort(key=lambda r: (table[r[1]].get("order", 0), table[r[1]]["id"]))

  def electrical(self):
    bus = [t for t in self.nodes if self.kinds[t] == "bus"]
    self.ok(len(bus) == 1, "SLD.RADIAL", "one bus section per sheet required")
    self.bus = bus[0]
    self.ok(all(m == "AC" for m in self.links.values()), "LINK.MEDIA", "AC branches required")
    base = [t for t in self.nodes if not self.ins[t]]
    self.ok(
      base and all(self.kinds[t] in {"grid", "gen"} and len(self.outs[t]) == 1 for t in base),
      "SLD.RADIAL",
      "source or incoming path",
    )
    self.ok(len(self.ins[self.bus]) == 1 and self.outs[self.bus], "SLD.RADIAL", "bus ties require another projection")
    self.transfer = []
    switch = self.sheet.get("transfer")
    incomer = {"breaker", "fuse", "isolator", "transformer", "transformer-dy", "ct"}
    if switch:
      tag = switch["id"]
      roles = switch["inputs"]
      self.ok(
        len(roles) == 2
        and sorted(roles) == sorted(base)
        and self.kinds.get(tag) == "ats"
        and len(self.ins[tag]) == 2
        and self.outs[tag] == [self.bus],
        "SLD.TRANSFER",
        "two independent inputs and one switched output",
      )
      self.incoming = [tag, self.bus]
      used = list(pairwise(self.incoming))
      for root in roles:
        path = self.trace(root, self.outs[root][0], lambda t: t == tag, "SLD.TRANSFER")
        self.ok(len(path) <= 3 and all(self.kinds[v] in incomer for v in path[1:-1]), "SLD.TRANSFER", str(path))
        self.transfer.append(path)
        used.extend(pairwise(path))
        if not any(self.kinds[v] in {"breaker", "fuse"} for v in path[1:-1]):
          self.pending("SLD.PROTECT", root + " 进线保护待核")
      if not switch.get("interlock"):
        self.pending("SLD.TRANSFER", tag + " 互锁与切换条件待核")
    else:
      self.ok(
        len(base) == 1 and "ats" not in self.kinds.values(),
        "SLD.RADIAL",
        "one source, or declare a two-input transfer device",
      )
      self.incoming = self.trace(base[0], self.outs[base[0]][0], lambda t: t == self.bus, "SLD.RADIAL")
      self.ok(all(self.kinds[t] in incomer for t in self.incoming[1:-1]), "LINK.PORT", "unexpected incomer device")
      used = list(pairwise(self.incoming))
    for n in self.outs[self.bus]:
      run = self.trace(self.bus, n, lambda t: not self.outs[t], "SLD.RADIAL")
      self.ok(len(self.ins[run[-1]]) == 1 and self.kinds[run[-1]] in {"load", "motor"}, "SLD.RADIAL", str(run))
      self.ok(
        all(
          family(self.kinds[t]) == "power"
          and "out" in CATALOG[self.kinds[t]]["ports"]
          and "in" in CATALOG[self.kinds[t]]["ports"]
          for t in run[1:-1]
        ),
        "LINK.PORT",
        str(run),
      )
      self.ok(self.kinds[n] in {"breaker", "fuse"}, "SLD.PROTECT", n)
      used.extend(pairwise(run))
      self.runs.append(run)
    self.ok(Counter(used) == Counter(self.links.keys()), "SLD.RADIAL", "disconnected or shared branch")
    table = self.sheet.get("feeders", {})
    self.ok(
      set(table) == {r[1] for r in self.runs} and len({f.get("id") for f in table.values()}) == len(table),
      "SLD.TABLE",
      "stale or duplicate feeder labels",
    )
    for key, f in table.items():
      self.ok(identifier(f.get("id")), "SLD.TABLE", key)
      amp, limit = f.get("current"), f.get("limit")
      self.ok(
        (amp is None or finite(amp) and amp >= 0)
        and (limit is None or finite(limit) and limit > 0)
        and (f.get("kw") is None or finite(f["kw"]) and f["kw"] >= 0),
        "SLD.TABLE",
        key + " invalid rating",
      )
      if f.get("loading_pct") is not None:
        self.ok(
          finite(f["loading_pct"])
          and amp is not None
          and limit is not None
          and abs(f["loading_pct"] - 100 * amp / limit) < 0.01,
          "SLD.TABLE",
          key + " load factor",
        )
      if f.get("loss_w") is not None:
        self.ok(finite(f["loss_w"]) and f["loss_w"] >= 0, "SLD.TABLE", key + " loss")
      if f.get("r_ohm") is not None or f.get("x_ohm") is not None:
        self.ok(finite(f.get("r_ohm")) and f["r_ohm"] >= 0 and finite(f.get("x_ohm")), "SLD.TABLE", key + " R/X")
      if any(k in f for k in ("voltage_v", "drop_pct", "nominal_v")):
        v, u, pct = (f.get(k) for k in ("voltage_v", "nominal_v", "drop_pct"))
        self.ok(
          finite(v) and v >= 0 and finite(u) and u > 0 and finite(pct) and abs(100 * (1 - v / u) - pct) < 0.005,
          "SLD.TABLE",
          key + " inconsistent voltage drop",
        )
      if not f.get("cable"):
        self.pending("SLD.TABLE", key + " 导线规格待核")
      if amp is None or limit is None:
        self.pending("SLD.TABLE", key + " 电流或载流量缺失")
      else:
        self.ok(
          finite(amp) and finite(limit) and limit > 0 and 0 <= amp <= limit, "SLD.TABLE", key + " invalid loading"
        )
      if not f.get("trip"):
        self.pending("SLD.PROTECT", key + " 保护整定待核")
    self.runs.sort(key=lambda r: table[r[1]]["id"])

  def functional(self):
    ctrl = self.profile == "CTRL"
    code = "CTRL.LOOP" if ctrl else "BFD.FLOW"
    allowed = SIGNALS if ctrl else {"ENERGY", "HEAT", "FLOW"}
    self.ok(all(m in allowed for m in self.links.values()), "LINK.MEDIA", str(allowed))
    if not ctrl:
      self.ok(all(k == "block" for k in self.kinds.values()), "BFD.FLOW", "show functional blocks only")
    self.ok(all(len(self.ins[n]) + len(self.outs[n]) for n in self.nodes), code, "empty node")
    remaining = set(self.nodes)
    while remaining:
      ready = sorted(n for n in remaining if not set(self.ins[n]) & remaining)
      self.ok(ready, code, "explicit feedback terminal needed for cycle")
      for n in ready:
        self.rank[n] = max((self.rank[k] + 1 for k in self.ins[n]), default=0)
        remaining.remove(n)
    if ctrl:
      for a in self.nodes:
        self.ok(len(self.ins[a]) <= 3 and len(self.outs[a]) <= 3, "CTRL.IO", a + " card capacity exceeded")
        if self.kinds[a] not in {"plc", "controller"}:
          self.ok(len(self.ins[a]) + len(self.outs[a]) == 1, "CTRL.IO", a + " signal fanout needs a controller")
      for (a, b), m in self.links.items():
        A, B = self.kinds[a], self.kinds[b]
        inputs = A in {"sensor", "PT", "PDT", "TT", "FT", "LT", "PS", "FS", "feedback", "io"}
        controllers = {"controller", "plc"}
        good = (
          (m in ("AI", "DI") and inputs and B in controllers)
          or (
            m in ("AO", "DO")
            and A in controllers
            and B in ACTUATED | {"drive", "vfd", "alarm", "io"}
            and (B != "solenoid-valve" or m == "DO")
          )
          or (m == "NET" and A in controllers and B in controllers)
        )
        self.ok(good, "CTRL.IO", f"{a} {m} {b}")
        self.ok(
          not (A in {"PT", "PDT", "TT", "FT", "LT"} and m != "AI")
          and not (A in {"PS", "FS", "feedback"} and m != "DI"),
          "CTRL.IO",
          a,
        )
      self.ok(
        all(self.ins[t] and self.outs[t] for t in self.nodes if self.kinds[t] in {"controller", "plc"}),
        code,
        "open controller",
      )
      self.ok(
        self.sheet.get("points") and set(self.sheet["points"]) == {a + ">" + b for a, b in self.links},
        "CTRL.IO",
        "unbound point table",
      )
      point_ids = [p["id"] for p in self.sheet["points"].values()]
      self.ok(
        all(identifier(k) for k in point_ids) and len(point_ids) == len(set(point_ids)), "CTRL.IO", "point identity"
      )
      for k in sorted(self.nodes):
        if self.kinds[k] in {"controller", "plc"} and not any(self.kinds[t] == "feedback" for t in self.ins[k]):
          self.pending(code, k + " 未提供状态反馈")
      if any(not p.get("range") for p in self.sheet["points"].values()):
        self.pending("CTRL.IO", "点表信号范围或触点定义待核")
    else:
      self.ok(
        sum(not self.ins[t] for t in self.nodes) == 1 and any(not self.outs[t] for t in self.nodes),
        code,
        "one source and at least one sink",
      )
