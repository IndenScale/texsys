import { type Row, s, fmt, icon, rules, units, options } from "./base";

export const variants: Record<string, string> = {
  best: "优选方案",
  initial: "初始缺陷",
  reference: "参考解",
  alternative: "替代方案",
  program: "旧程序",
};
export const slot = (idx: number) => "C" + String(idx).padStart(4, "0");
export const failure = (row: Row) =>
  rules[row.rule] + " · " + fmt(row.margin) + " " + units[row.unit];
export function scenario(raw: string): string {
  const hit = raw.match(/^(train|row|column|frame|pod|loss|leaf|spine) (\d+)( kW)?$/);
  if (hit)
    return (
      (
        {
          train: "路径 T",
          row: "行 R",
          column: "列 C",
          frame: "帧 ",
          pod: "组型 ",
          leaf: "叶交换机 ",
          spine: "脊交换机 ",
          loss: hit[3] ? "单台退出 " : "退出 T",
        } as Record<string, string>
      )[hit[1]] +
      hit[2] +
      (hit[3] ?? "")
    );
  return (
    (
      {
        plant: "全系统",
        normal: "正常",
        matrix: "全矩阵",
        cycle: "全周期",
        liquid: "液冷",
        air: "风冷",
        "all pods": "全部组型",
        "spine out": "单台脊交换机退出",
        "against healthy": "与健康态比较",
        "other endpoint faults": "其他端点故障",
      } as Record<string, string>
    )[raw] ?? (raw.startsWith("same as ") ? "与 " + scenario(raw.slice(8)) + " 相同" : raw)
  );
}
export const showNumber = (n: number) => (Number.isInteger(n) ? fmt(n) : fmt(n, 3));
export const mainKey = (status: Row) =>
  Math.max(
    0,
    status.checks.findIndex((item: Row) => item.status === "fail"),
  );
export const rowLabel = (obj: Row) => s(scenario(obj.target) + " · " + scenario(obj.case));

type Choice = { label: string; choices: Record<string, string>; start: string };
const ord = (size: number) => Array.from({ length: size }, (_, i) => i);
type Scene = { title: string; note: string; content: string };
const flags = (active: string, fill: string, off: string, fault = false) =>
  `<div class="legends"><span><i class="dot ready"></i>${s(active)}</span><span><i class="dot ${fault ? "danger" : "warm"}"></i>${s(fill)}</span><span><i class="dot idle"></i>${s(off)}</span></div>`;
export function selectState(c: Choice, v: string) {
  const names = Object.keys(c.choices);
  if (names.length < 2) return "";
  const idx = names.indexOf(v);
  return `<div class="state-buttons"><button class="square" aria-label="上一工况" data-step="${names[(idx + names.length - 1) % names.length]}">${icon("left", 15)}</button>
 <label class="filter"><span class="vh">${s(c.label)}</span><select aria-label="${s(c.label)}" id="condition">${options(c.choices, v)}</select>${icon("down", 14)}</label>
 <button class="square" aria-label="下一工况" data-step="${names[(idx + 1) % names.length]}">${icon("right", 15)}</button></div>`;
}
export function choices(packet: Row, variant: string): Choice {
  const recipe = packet.contract.recipe;
  const { family: f, observed: a, study: b } = recipe;
  const plan = packet.simulations[variant]?.plan;
  const rows: Row[] = packet.assessments[variant].checks;
  const make = (label: string, pairs: (string | number)[][], initial?: string) => ({
    label,
    choices: Object.fromEntries(pairs),
    start: initial ?? String(pairs[0]?.[0] ?? ""),
  });
  if (!rows.length || !plan || packet.assessments[variant].issue) return make("", [["", ""]]);
  if (f === "fixture") {
    const steps = [...new Set<number>(plan)].sort((x, y) => x - y);
    return make(
      "选择测试帧",
      steps.map((k) => [k, "测试帧 " + k]),
    );
  }
  if (f === "transfer")
    return make(
      "选择路径状态",
      [
        ["normal", "正常供电"],
        ...ord(a.active + a.reserve).map((k) => ["loss " + k, "T" + k + " 退出"]),
      ],
      rows.find((x) => x.status === "fail")?.case ?? "loss 0",
    );
  if (f === "fabric")
    return make(
      "选择组型",
      plan.map((v: number[], k: number) => [k, "组型 " + k + " × " + v[0]]),
      rows.find((x) => x.status === "fail")?.target.match(/\d+/)?.[0] ?? "0",
    );
  if (f === "thermal")
    return make("选择冷却方式", [
      ["liquid", "液冷回路"],
      ["air", "风冷回路"],
    ]);
  const missed = rows.find((x) => x.status === "fail")?.target;
  return make(
    "单端点故障",
    b.endpoints.map((e: string, i: number) => [i, scenario(e)]),
    String(Math.max(0, b.endpoints.indexOf(missed))),
  );
}
export function mapState(item: Row, packet: Row) {
  const r = packet.contract.recipe;
  if (r.family === "diagnose") return String(r.study.endpoints.indexOf(item.target));
  if (r.family === "thermal") return item.target;
  if (r.family === "fabric") return item.target.match(/\d+/)?.[0];
  if (r.family === "fixture") return item.case.match(/\d+/)?.[0];
  return item.case;
}
const indexOf = (rows: Row[], target: string, condition?: string, rule?: string) =>
  rows.findIndex(
    (x) =>
      x.target === target && (!condition || x.case === condition) && (!rule || x.rule === rule),
  );

function rack(p: Row, plan: number[][], checks: Row[], state: string, focus: number): Scene {
  const v = p.observed;
  const list = v.distribution.flatMap((item: Row) => Array(item.count).fill(item.kw));
  const loss = Number(state.split(" ")[1] ?? -1);
  const cols = Math.max(1, v.active + v.reserve);
  const trains = ord(cols)
    .map((i) => {
      const idx = indexOf(checks, "train " + i, state, "train_capacity");
      const row = checks[idx];
      const power = row.value;
      const blocked = row.margin < 0;
      return `<button class="train ${i === loss ? "off" : blocked ? "bad" : ""} ${focus === idx ? "pointed" : ""}" data-focus="${idx}">
   <span>T${i}</span><span class="rail-bar"><i style="width:${Math.min(100, (power * 100) / v.ups_kw)}%"></i></span><strong>${i === loss ? "退出" : fmt(power) + " kW"}</strong>
   <span>${i === loss ? "—" : (blocked ? "超出 " : "剩余 ") + fmt(Math.abs(row.margin)) + " kW"}</span></button>`;
    })
    .join("");
  const changed = plan.filter((q) => q[0] === loss).length;
  const tiles = plan
    .map(([a, b], i) => {
      const current = a === loss ? b : a;
      const idx = indexOf(checks, "train " + current, state);
      const descr =
        "R" +
        String(i).padStart(3, "0") +
        " · " +
        list[i] +
        " kW · 常用 T" +
        a +
        " / 备用 T" +
        b +
        " · 当前 T" +
        current;
      return `<button class="rack-unit ${a === loss ? "shifted" : ""} ${idx === focus ? "watched" : ""}" data-rack="${i}" data-focus="${idx}" title="${descr}" aria-label="${descr}">${current}</button>`;
    })
    .join("");
  return {
    title: "整柜转供",
    note: `${plan.length} 个机柜共 ${fmt(v.it_kw)} kW，${changed} 柜切换到备用路径。方格中的数值为当前供电路径编号。`,
    content: `<div class="rack-plot"><div class="mini-head"><b>路径负荷</b><span>每路上限 ${fmt(v.ups_kw)} kW</span></div>
 ${trains}<div class="mini-head spaced"><b>机柜去向</b><span>按原始清单排序</span></div>
 <div class="rack-grid" style="--cols:${plan.length > 100 ? 20 : 14}">${tiles}</div>
 ${flags("当前判据", "发生转供", "其他路径")}</div>`,
  };
}

function fixture(p: Row, plan: number[], checks: Row[], state: string, focus: number): Scene {
  const { rows, columns, sites } = p.observed;
  const n = Number(state);
  const byrc = new Map(sites.map(([r, c]: number[], i: number) => [r + ":" + c, i]));
  let cells = `<i></i>${ord(columns)
    .map((j) => `<small>C${j}</small>`)
    .join("")}`;
  for (let i = 0; i < rows; i++) {
    cells += `<small>R${i}</small>`;
    for (let j = 0; j < columns; j++) {
      const id = byrc.get(i + ":" + j) as number | undefined;
      if (id === undefined) {
        cells += '<i class="hole"></i>';
        continue;
      }
      const step = plan[id];
      const x = indexOf(checks, "row " + i, "frame " + step),
        y = indexOf(checks, "column " + j, "frame " + step);
      const bad = checks[x].status === "fail" || checks[y].status === "fail";
      const chosen = focus === x || focus === y;
      const desc = "接点 " + id + " · R" + i + " / C" + j + " · 第 " + step + " 帧";
      cells += `<button title="${desc}" aria-label="${desc}" data-keypoint="${id}" data-focus="${checks[y].status === "fail" && checks[x].status !== "fail" ? y : x}" class="contact ${step === n ? "on" : ""} ${bad ? "fault" : ""} ${chosen ? "pointed" : ""}">${step}</button>`;
    }
  }
  return {
    title: "接点测试",
    note: `第 ${n} 帧测试 ${plan.filter((x) => x === n).length} 个接点。每帧同一行和同一列各只能占用一次。`,
    content: `<div class="mini-head"><b>逻辑行列</b><span>${rows} 行 × ${columns} 列 · ${sites.length} 个接点</span></div>
 <div class="scroll grid-scroll" tabindex="0" role="region" aria-label="行列接点表"><div class="contacts" style="--cols:${columns};min-width:${columns * 37 + 42}px;max-width:${columns * 64 + 44}px">${cells}</div></div>
 ${flags("当前帧", "端点争用", "其他帧", true)}`,
  };
}

function net(p: Row, plan: number[][], checks: Row[], state: string, focus: number): Scene {
  const [copies, n, l, h] = plan[Number(state)];
  const o = p.study;
  const per = p.observed.packages_per_node * o.links_per_package;
  const max = Math.ceil((n * per) / l);
  const port = indexOf(checks, "pod " + state, "normal", "leaf_ports");
  const lost = indexOf(checks, "pod " + state, "spine out", "surviving_cut");
  const separate = indexOf(checks, "pod " + state, "normal", "package_separation");
  const column = (title: string, text: string, idx: number) =>
    `<button class="net-box ${idx === focus ? "pointed" : ""} ${checks[idx].status === "fail" ? "fault" : ""}" data-focus="${idx}"><span>${s(title)}</span><b>${s(text)}</b></button>`;
  const link = (caption: string) =>
    `<span class="network-link"><span>${s(caption)}</span><i></i></span>`;
  const items = ord(l)
    .map((id) => {
      const incoming = Math.floor((n * per) / l) + Number(id < (n * per) % l);
      const used = incoming + h;
      const hint =
        "叶 " + id + " · 接入 " + incoming + " · 上行 " + h + " · 已用 " + used + " / " + o.ports;
      return `<button class="lane ${used > o.ports ? "fault" : ""}" aria-label="${hint}" title="${hint}" data-focus="${port}" data-lane="${id}"><i style="height:${Math.min(100, (h * 100) / o.ports)}%"></i><b style="height:${Math.min(100, (incoming * 100) / o.ports)}%"></b></button>`;
    })
    .join("");
  return {
    title: "组内网络",
    note: `每组按叶序轮转接入。最忙叶有 ${max} 条下行，单台脊交换机退出后余 ${h - 1} 条上行。`,
    content: `<div class="mini-head"><b>组型 ${state} · 单组连接</b><span>重复 ${fmt(copies)} 组</span></div>
 <div class="topology">${column("节点", fmt(n) + " 台", separate)}${link(fmt(n * per) + " 条")}${column("叶交换机", l + " 台", port)}${link(fmt(l * h) + " 条")}${column("脊交换机", h + " 台", lost)}</div>
 <div class="mini-head spaced"><b>叶端口占用</b><span>每台 ${o.ports} 个端口</span></div>
 <div class="lane-group">${items}</div><div class="legends"><span><i class="dot ready"></i>接入</span><span><i class="dot navy"></i>上行</span><span><i class="dot idle"></i>空闲</span></div>
 <button class="line-check ${checks[lost].status}" data-focus="${lost}"><span>最忙叶 · 失去一台脊交换机</span><b>${checks[lost].margin < 0 ? "缺少" : "余量"} ${Math.abs(checks[lost].margin)} 条链路 ${icon("right", 16)}</b></button>`,
  };
}

function thermal(p: Row, plan: number[][], checks: Row[], state: string, focus: number): Scene {
  const group = state === "liquid" ? 0 : 1;
  const q = plan[group];
  const sizes = p.study[state + "_kw"];
  const rows = checks
    .map((x, i) => ({ ...x, idx: i }))
    .filter((x: any) => x.target === state && x.rule === "heat_duty") as Row[];
  const bound = Math.max(...rows.map((x) => Math.max(x.value, x.limit)));
  const bars = rows
    .map(
      (
        x,
      ) => `<button class="train heat ${x.status === "fail" ? "bad" : ""} ${focus === x.idx ? "pointed" : ""}" data-focus="${x.idx}">
 <span>${s(scenario(x.case))}</span><span class="rail-bar"><i style="width:${(x.limit * 100) / bound}%"></i>
 <b style="left:${(x.value * 100) / bound}%"></b></span><strong>${fmt(x.limit / 1000)} kW</strong></button>`,
    )
    .join("");
  return {
    title: "容量与退出工况",
    note: `${scenario(state)}需求为 IT 负荷的 ${p.observed[state + "_pct"]}%。单台模块失效时，剩余铭牌容量仍须覆盖全部需求。`,
    content: `<div class="mini-head"><b>${scenario(state)}模块配置</b><span>共 ${q.reduce((a, b) => a + b, 0)} 台</span></div>
 <div class="modules">${q
   .map(
     (n, i) =>
       `<div class="module"><span>${sizes[i]} kW</span><strong>${n} 台</strong><div>${ord(n)
         .map(() => "<i></i>")
         .join("")}</div></div>`,
   )
   .join("")}</div>
 <div class="mini-head spaced"><b>可用容量</b><span>需求 ${fmt(rows[0].value / 1000)} kW</span></div>${bars}
 <div class="legends"><span><i class="dot ready"></i>可用容量</span><span><i class="dot warm"></i>需求线或容量不足</span></div>`,
  };
}

function locate(p: Row, plan: number[], checks: Row[], state: string, focus: number): Scene {
  const idx = Number(state);
  const names: string[] = p.study.endpoints;
  const signatures = names.map(() => [] as number[]);
  for (const i of plan) for (const end of p.study.probes[i]) signatures[end].push(i);
  const alternatives = names.filter(
    (_, i) => i !== idx && signatures[i].join(",") === signatures[idx].join(","),
  );
  const code = signatures[idx];
  const notes = code.length
    ? alternatives.length
      ? "与 " + alternatives.length + " 个端点的报警集相同。"
      : "报警集与其他单点故障均不同。"
    : "没有任何报警，与健康态无法区分。";
  const related = code.map((k) => p.study.probes[k].find((v: number) => v !== idx));
  const buttons = names
    .map((v, i) => {
      const hit = checks.findIndex((r) => r.target === v && r.status === "fail");
      const select = hit >= 0 ? hit : indexOf(checks, v);
      return `<button class="end-point ${i === idx ? "on" : related.includes(i) ? "coupled" : ""} ${hit >= 0 ? "fault" : ""} ${checks[focus]?.target === v ? "pointed" : ""}" data-focus="${select}" title="${s(scenario(v))} · ${signatures[i].length} 个报警">
   <span>${s(scenario(v))}</span><strong>${signatures[i].length}</strong></button>`;
    })
    .join("");
  return {
    title: "报警集与失效端点",
    note: scenario(names[idx]) + " 失效时有 " + code.length + " 个测点报警。" + notes,
    content: `<div class="mini-head"><b>报警测点</b><span>选中 ${fmt(plan.length)} / ${fmt(p.study.probes.length)}</span></div>
 <div class="alarm-ids">${code.length ? code.map((k) => `<code>P${String(k).padStart(4, "0")}</code>`).join("") : "无报警"}</div>
 <div class="mini-head spaced"><b>注入一次单点故障</b><span>数字为报警数量</span></div><div class="end-grid">${buttons}</div>
 ${flags("当前故障", "未检出或混淆", "其他端点", true)}`,
  };
}
export function drawDiagram(data: Row, version: string, state: string, focus: number): Scene {
  const r = data.contract.recipe;
  const spec = data.assessments[version];
  if (!spec || !data.simulations[version] || spec.issue)
    return {
      title: "方案不可计算",
      note: spec?.issue || "冻结程序未生成有效方案。",
      content: '<div class="blank">缺少可复核的数字设计</div>',
    };
  const fun: Record<string, any> = {
    fixture,
    transfer: rack,
    fabric: net,
    thermal,
    diagnose: locate,
  };
  return fun[r.family](r, data.simulations[version].plan, spec.checks, state, focus);
}
