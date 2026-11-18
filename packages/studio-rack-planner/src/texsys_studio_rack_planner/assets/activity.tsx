import React, { useEffect, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { t, localizeError } from "../../../../../src/texsys/assets/studio/i18n";
import { Icon } from "../../../../../src/texsys/assets/studio/ui";
import manifest from "./manifest.json";
import {
  numericLimits,
  installationRecord,
  writeSource,
  sourcePath,
  type Check,
  type Device,
  type Inputs,
  type Issue,
  type Kind,
  type NumericKey,
  type Plan,
} from "./planner";
import { saveActivity, useSession, type ActivityProps, type Tab } from "./session";
import "./activity.css";

const kindNames: Record<Kind, string> = {
  server1: "1U 服务器",
  server2: "2U 服务器",
  data: "业务交换机",
  management: "管理交换机",
};
const checkNames: Record<Check, string> = {
  space: "机位与间距",
  network: "网络端口",
  power: "PDU 容量",
  redundancy: "供电冗余",
};
const tabs: Record<Tab, string> = { racks: "机柜立面", cables: "端口接线表", checks: "容量校核" };
const mediumNames = { om4: "OM4 光跳线", cat6a: "Cat 6A 网线", power: "电源线" };
const issueNames: Record<Issue["code"], string> = {
  head: "列头柜专供交换设备。增加一个机柜或切换到柜顶交换。",
  space: "有 {count} 台服务器无法上架。增加机柜或调整间距和预留比例。",
  "switch-space": "交换设备间距占用了预留机位。增加机柜高度或调整间距。",
  port: "需要 {count} 个端口，只有 {limit} 个。增加端口数或分散设备。",
  "port-reserve": "需要 {count} 个端口，保留余量后可用 {limit} 个。增加端口数或调整余量。",
  watts: "校核负载为 {count} W，保留余量后的上限为 {limit} W。提高单路容量或分散设备。",
  outlets: "需要 {count} 个插位，只有 {limit} 个。增加 PDU 插位或分散设备。",
  "outlet-reserve": "需要 {count} 个插位，保留余量后可用 {limit} 个。增加插位或调整余量。",
  feed: "{count} 台设备要求 A/B 冗余，当前只有一路 PDU。改用双路 PDU。",
  empty: "当前未配置服务器。录入至少一台服务器以检验安装方案。",
};

function RuleGroup({
  name,
  children,
  open = true,
}: {
  name: string;
  children: ReactNode;
  open?: boolean;
}) {
  return (
    <details className="rp-rule-group" open={open}>
      <summary>{t(name)}</summary>
      <div>{children}</div>
    </details>
  );
}
function NumberField({
  name,
  field,
  inputs,
  unit,
  pending,
  change,
}: {
  name: string;
  field: NumericKey;
  inputs: Inputs;
  unit?: string;
  pending?: string;
  change: (field: NumericKey, raw: string) => void;
}) {
  const [min, max] = numericLimits[field];
  const value = pending ?? inputs[field];
  const invalid = pending !== undefined;
  return (
    <label className="rp-number">
      <span>{t(name)}</span>
      <span className="rp-number-box">
        <input
          type="number"
          min={min}
          max={max}
          step={1}
          value={value}
          aria-invalid={invalid}
          aria-label={t(name)}
          onChange={(event) => change(field, event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Escape" && invalid) change(field, String(inputs[field]));
          }}
        />
        {unit && <small aria-hidden="true">{unit}</small>}
      </span>
      {invalid && (
        <small className="rp-field-hint">
          {t("输入 {min} 到 {max} 之间的整数。", { min, max })}
        </small>
      )}
    </label>
  );
}
function Sidebar(props: ActivityProps) {
  const s = useSession(props);
  const v = s.inputs;
  const number = (field: NumericKey, name: string, unit?: string) => (
    <NumberField
      {...{ field, name, unit, inputs: v, pending: s.invalidFields[field], change: s.changeNumber }}
    />
  );
  return (
    <fieldset className="rp-sidebar" disabled={s.status !== "ready"} aria-label={t("安装规则")}>
      <RuleGroup name="设备清单">
        {number("rackCount", "机柜数量")}
        {number("rackUnits", "机柜高度", "U")}
        {number("servers1U", "1U 服务器")}
        {number("servers2U", "2U 服务器")}
      </RuleGroup>
      <RuleGroup name="布局与网络">
        <label className="rp-select">
          {t("交换机位置")}
          <select
            value={v.topology}
            onChange={(e) => s.edit({ ...v, topology: e.target.value as Inputs["topology"] })}
          >
            <option value="tor">{t("柜顶交换（ToR）")}</option>
            <option value="row">{t("独立列头柜")}</option>
          </select>
        </label>
        {number("gapU", "最小设备间距", "U")}
        {number("switchPorts", "每台交换机端口数")}
        <label className="rp-select">
          {t("业务链路")}
          <select
            value={v.dataMedium}
            onChange={(e) => s.edit({ ...v, dataMedium: e.target.value as Inputs["dataMedium"] })}
          >
            <option value="om4">{t(mediumNames.om4)}</option>
            <option value="cat6a">{t(mediumNames.cat6a)}</option>
          </select>
        </label>
        <label className="rp-check">
          <input
            type="checkbox"
            checked={v.management}
            onChange={(e) => s.edit({ ...v, management: e.target.checked })}
          />
          {t("配置独立管理交换机")}
        </label>
      </RuleGroup>
      <RuleGroup name="配电与余量">
        <label className="rp-select">
          {t("PDU 配置")}
          <select
            value={v.feeds}
            onChange={(e) => s.edit({ ...v, feeds: Number(e.target.value) as 1 | 2 })}
          >
            <option value={2}>{t("双路 PDU（A/B）")}</option>
            <option value={1}>{t("单路 PDU（A）")}</option>
          </select>
        </label>
        <label className="rp-check">
          <input
            type="checkbox"
            checked={v.dualPower}
            onChange={(e) => s.edit({ ...v, dualPower: e.target.checked })}
          />
          {t("设备要求 A/B 冗余")}
        </label>
        {number("pduKW", "每路 PDU 容量", "kW")}
        {number("pduOutlets", "每路 PDU 插位")}
        {number("reservePct", "预留容量", "%")}
      </RuleGroup>
    </fieldset>
  );
}

function rackRange(d: Device) {
  return d.height > 1 ? `U${d.u}–U${d.u + d.height - 1}` : `U${d.u}`;
}
const unitValue = (value: number, unit: string) => value + " " + unit;
const pduName = (feed: number) => "PDU " + (feed ? "B" : "A");
const kw = (watts: number) => (watts / 1000).toFixed(2) + " kW";

type Selection = { rack: string; device?: string };
function Elevations({
  result,
  inputs,
  choice,
  setChoice,
}: {
  result: Plan;
  inputs: Inputs;
  choice: Selection;
  setChoice: (value: Selection) => void;
}) {
  const board = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const rack = board.current?.querySelector<HTMLElement>(`[data-rack="${choice.rack}"]`);
    if (!rack || !board.current) return;
    const rackBounds = rack.getBoundingClientRect(),
      bounds = board.current.getBoundingClientRect();
    if (rackBounds.left < bounds.left || rackBounds.right > bounds.right)
      board.current.scrollLeft += rackBounds.left - bounds.left - 12;
  }, [choice.rack]);
  const selectedRack = result.racks.find((r) => r.id === choice.rack) ?? result.racks[0];
  const device = selectedRack.devices.find((d) => d.id === choice.device);
  const linked = device
    ? result.cables.filter(
        (c) => c.from.startsWith(device.id + "/") || c.to.startsWith(device.id + "/"),
      )
    : [];
  return (
    <div className="rp-elevations">
      <div className="rp-board" ref={board}>
        <div className="rp-cabinets">
          {result.racks.map((rack) => (
            <div className="rp-cabinet" key={rack.id} data-rack={rack.id}>
              <button
                className="rp-cabinet-head"
                aria-pressed={selectedRack === rack && !device}
                onClick={() => setChoice({ rack: rack.id })}
              >
                <span>{rack.id}</span>
                <small>
                  {t(inputs.topology === "row" && rack === result.racks[0] ? "列头柜" : "设备柜")}
                </small>
              </button>
              <div
                className="rp-elevation"
                style={{ "--units": inputs.rackUnits } as CSSProperties}
              >
                {Array.from({ length: inputs.rackUnits }, (_, i) => inputs.rackUnits - i)
                  .filter((u) => u === 1 || u === inputs.rackUnits || u % 5 === 0)
                  .map((u) => (
                    <span key={u} className="rp-u" style={{ gridRow: inputs.rackUnits - u + 1 }}>
                      {u}
                    </span>
                  ))}
                {rack.reservedU > 0 && rack.reserveTopU > 0 && (
                  <span
                    className="rp-reserve"
                    style={{
                      gridRow: `${inputs.rackUnits - rack.reserveTopU + 1} / span ${Math.min(rack.reservedU, rack.reserveTopU)}`,
                    }}
                  >
                    {t("预留 {n} U", { n: Math.min(rack.reservedU, rack.reserveTopU) })}
                  </span>
                )}
                {rack.devices.map((d) => (
                  <button
                    key={d.id}
                    type="button"
                    className="rp-device"
                    data-kind={d.kind}
                    aria-label={t("{device}，{kind}，{units}", {
                      device: d.id,
                      kind: t(kindNames[d.kind]),
                      units: rackRange(d),
                    })}
                    title={d.id + " · " + t(kindNames[d.kind]) + " · " + rackRange(d)}
                    aria-pressed={choice.device === d.id}
                    style={{
                      gridRow: `${inputs.rackUnits - d.u - d.height + 2} / span ${d.height}`,
                    }}
                    onClick={() => setChoice({ rack: rack.id, device: d.id })}
                  >
                    <span className="rp-slots" aria-hidden="true" />
                    <span>{d.id}</span>
                  </button>
                ))}
              </div>
              <div className="rp-rack-foot">
                <span>
                  {t("占用 {used} / {total} U", { used: rack.usedU, total: inputs.rackUnits })}
                </span>
                <span>{kw(rack.watts)}</span>
              </div>
            </div>
          ))}
        </div>
      </div>
      <aside className="rp-detail" aria-label={t("安装明细")}>
        <div className="rp-detail-title">
          <Icon name={device ? "module" : "server"} size={16} />
          <h3>{device?.id ?? selectedRack.id}</h3>
        </div>
        {device ? (
          <>
            <dl>
              <dt>{t("设备模板")}</dt>
              <dd>{t(kindNames[device.kind])}</dd>
              <dt>{t("安装位置")}</dt>
              <dd>
                {selectedRack.id} / {rackRange(device)}
              </dd>
              <dt>{t("规划功率")}</dt>
              <dd>{unitValue(device.watts, "W")}</dd>
            </dl>
            <h4>{t("已接端口")}</h4>
            <ul className="rp-device-links">
              {linked.map((c) => (
                <li key={c.id}>
                  <span>
                    {c.from.startsWith(device.id + "/") ? c.from.split("/")[1] : c.to.split("/")[1]}
                  </span>
                  <span>{c.from.startsWith(device.id + "/") ? c.to : c.from}</span>
                </li>
              ))}
            </ul>
            <button className="rp-link" onClick={() => setChoice({ rack: selectedRack.id })}>
              {t("返回机柜明细")}
            </button>
          </>
        ) : (
          <>
            <dl>
              <dt>{t("已装服务器")}</dt>
              <dd>{selectedRack.serverCount}</dd>
              <dt>{t("预留机位")}</dt>
              <dd>{unitValue(selectedRack.reservedU, "U")}</dd>
              <dt>{t("设备总功率")}</dt>
              <dd>{kw(selectedRack.watts)}</dd>
            </dl>
            <h4>{t("PDU 负载")}</h4>
            {selectedRack.feedWatts.map((w, i) => (
              <div
                className="rp-feed"
                key={i}
                data-selected={choice.device === selectedRack.id + "-PDU-" + (i ? "B" : "A")}
                data-overload={w > inputs.pduKW * 1000 * (1 - inputs.reservePct / 100)}
              >
                <div>
                  <span>{pduName(i)}</span>
                  <span>{kw(w)}</span>
                </div>
                <meter min={0} max={inputs.pduKW * 1000} value={w} aria-label={t("PDU 校核负载")} />
                <small>
                  {t("{used} / {total} 个插位", {
                    used: selectedRack.outlets[i],
                    total: inputs.pduOutlets,
                  })}
                </small>
              </div>
            ))}
            <p>
              {t(
                inputs.dualPower
                  ? inputs.feeds === 1
                    ? "仅有一路供电，无法承担 A/B 切换。"
                    : "按失去一路供电后的负载校核。"
                  : "单电源设备按功率与插位余量分配到可用回路。",
              )}
            </p>
          </>
        )}
      </aside>
    </div>
  );
}

function CableTable({ result, locate }: { result: Plan; locate: (selection: Selection) => void }) {
  const [filter, setFilter] = useState("");
  const [rack, setRack] = useState("");
  const chosenRack = result.racks.some((r) => r.id === rack) ? rack : "";
  const rows = result.cables.filter(
    (c) =>
      (!filter || c.medium === filter) &&
      (!chosenRack || c.fromRack === chosenRack || c.toRack === chosenRack),
  );
  return (
    <div className="rp-schedule">
      <div className="rp-filters">
        <label>
          {t("机柜")}
          <select value={chosenRack} onChange={(e) => setRack(e.target.value)}>
            <option value="">{t("全部机柜")}</option>
            {result.racks.map((r) => (
              <option key={r.id}>{r.id}</option>
            ))}
          </select>
        </label>
        <label>
          {t("线材")}
          <select value={filter} onChange={(e) => setFilter(e.target.value)}>
            <option value="">{t("全部线材")}</option>
            {Object.entries(mediumNames).map(([id, name]) => (
              <option key={id} value={id}>
                {t(name)}
              </option>
            ))}
          </select>
        </label>
        <small>{t("{count} 条接线", { count: rows.length })}</small>
      </div>
      <div className="rp-table-scroll">
        <table>
          <thead>
            <tr>
              {["线号", "起点端口", "终点端口", "线材"].map((h) => (
                <th key={h}>{t(h)}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((c) => (
              <tr key={c.id}>
                <td>{c.id}</td>
                <td>
                  <button
                    className="rp-link"
                    title={t("在机柜立面定位 {device}", { device: c.from.split("/")[0] })}
                    onClick={() => locate({ rack: c.fromRack, device: c.from.split("/")[0] })}
                  >
                    {c.from}
                  </button>
                  <small>{c.fromRack}</small>
                </td>
                <td>
                  <button
                    className="rp-link"
                    title={t("在机柜立面定位 {device}", { device: c.to.split("/")[0] })}
                    onClick={() => locate({ rack: c.toRack, device: c.to.split("/")[0] })}
                  >
                    {c.to}
                  </button>
                  <small>{c.toRack}</small>
                </td>
                <td>{t(mediumNames[c.medium])}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {!rows.length && <p>{t("当前筛选没有对应接线。")}</p>}
      </div>
    </div>
  );
}
function Checks({ inputs, result }: { inputs: Inputs; result: Plan }) {
  const details: Record<Check, string> = {
    space: t("上下相邻设备间隔 {gap} U，每柜预留 {reserve} U。", {
      gap: inputs.gapU,
      reserve: result.racks[0].reservedU,
    }),
    network: t("每台交换机有 {ports} 个端口，预留 {reserve}%。", {
      ports: inputs.switchPorts,
      reserve: inputs.reservePct,
    }),
    power: t("每路 PDU 为 {kw} kW、{n} 个插位，预留 {reserve}%。", {
      kw: inputs.pduKW,
      n: inputs.pduOutlets,
      reserve: inputs.reservePct,
    }),
    redundancy: t(
      inputs.dualPower ? "每台设备需要两个电源端口，分别接入 A、B。" : "本方案采用单电源连接。",
    ),
  };
  return (
    <div className="rp-checklist">
      {(Object.keys(checkNames) as Check[]).map((key) => {
        const problems = result.issues.filter((i) => i.category === key);
        return (
          <section key={key}>
            <div className="rp-check-heading">
              <Icon name={problems.length ? "issue" : "tick"} size={16} />
              <h3>{t(checkNames[key])}</h3>
              <span data-problem={!!problems.length}>
                {t(problems.length ? "待处理" : "已满足")}
              </span>
            </div>
            <p>{details[key]}</p>
            {problems.map((i, index) => (
              <p className="rp-issue" key={index}>
                {i.target && <strong>{i.target} </strong>}
                {t(issueNames[i.code], { count: i.count, limit: i.limit })}
              </p>
            ))}
          </section>
        );
      })}
    </div>
  );
}
function Editor(props: ActivityProps) {
  const s = useSession(props);
  const [choice, setChoice] = useState<Selection>({ rack: "R01" });
  const [exportStatus, setExportStatus] = useState<
    "idle" | "writing" | "done" | "draft-exported" | "error"
  >("idle");
  const [exportError, setExportError] = useState("");
  const exportLock = useRef(false);
  const exportedInputs = useRef<Inputs | undefined>(undefined);
  async function exportFile(kind: "installation" | "draft") {
    if (exportLock.current) return;
    exportLock.current = true;
    setExportStatus("writing");
    try {
      const contents =
        kind === "draft"
          ? writeSource(s.inputs)
          : JSON.stringify(installationRecord(s.inputs, s.result), null, 2) + "\n";
      const written = await props.exportText(
        kind === "draft" ? "rack-plan.local.json" : "rack-installation.json",
        contents,
      );
      if (written) exportedInputs.current = s.inputs;
      setExportStatus(written ? (kind === "draft" ? "draft-exported" : "done") : "idle");
    } catch (error) {
      setExportError(localizeError(error instanceof Error ? error.message : String(error)));
      setExportStatus("error");
    } finally {
      exportLock.current = false;
    }
  }
  if (["initial", "loading", "failed"].includes(s.status))
    return (
      <section className="rp-editor">
        <div className="rp-loading" role="status">
          {s.status === "failed" ? (
            <>
              <h2>{t("无法读取机柜方案")}</h2>
              <p>
                {s.error === "invalid-rack-source"
                  ? t("检查 rack-plan.json 的版本和输入范围，然后重试。")
                  : localizeError(s.error)}
                {s.errorDetail && <code>{s.errorDetail}</code>}
              </p>
              <button onClick={s.reload}>{t("重新读取")}</button>
            </>
          ) : (
            t("正在读取机柜方案…")
          )}
        </div>
      </section>
    );
  const { result, inputs } = s;
  const invalid = Object.keys(s.invalidFields).length > 0;
  return (
    <section className="rp-editor" aria-label={t("机柜安装规划")}>
      <header className="rp-heading">
        <div>
          <h2>{t("机柜安装规划")}</h2>
          <p>
            {t("{racks} 个机柜 · {used} / {total} 台服务器已上架", {
              racks: inputs.rackCount,
              used: result.installed,
              total: result.requested,
            })}
          </p>
        </div>
        <div className="rp-actions">
          <button
            className="rp-secondary"
            disabled={exportStatus === "writing" || invalid}
            onClick={() => exportFile("installation")}
          >
            <Icon name="download" size={14} />
            {t(exportStatus === "writing" ? "正在导出…" : "导出安装记录")}
          </button>
          <button
            className="rp-primary"
            disabled={
              s.status !== "ready" ||
              invalid ||
              s.conflict ||
              s.readFailed ||
              (!s.dirty && !!s.saved)
            }
            onClick={s.save}
          >
            {t(s.status === "saving" ? "正在保存…" : "保存方案")}
          </button>
        </div>
      </header>
      <div className="rp-file-state" role="status">
        <span>{sourcePath}</span>
        {(exportStatus === "done" || exportStatus === "draft-exported") &&
          exportedInputs.current === s.inputs && (
            <span>
              {t(exportStatus === "draft-exported" ? "本地方案已导出。" : "安装记录已导出。")}
            </span>
          )}
        <small>{t(s.dirty ? "有未保存修改" : s.saved ? "已保存" : "示例参数")}</small>
        {!s.dirty && s.saved && !s.error && (
          <button className="rp-link" onClick={s.reload}>
            {t("重新读取")}
          </button>
        )}
      </div>
      {exportStatus === "error" && (
        <div className="rp-error" role="alert">
          {t("导出文件失败：{reason}", { reason: exportError })}
        </div>
      )}
      {invalid && (
        <div className="rp-error" role="status">
          {t("修正标记的数值后即可保存或导出。当前显示上次有效的布局。")}
        </div>
      )}
      {s.error && (
        <div className="rp-error" role="alert">
          {s.error === "rack-source-conflict"
            ? t("磁盘方案已改变。可先导出本地记录，再重新读取磁盘方案。")
            : s.error === "missing-rack-version"
              ? t("保存后缺少文件版本，请重新读取。")
              : s.error === "invalid-rack-source"
                ? t("检查 rack-plan.json 的版本和输入范围，然后重试。")
                : localizeError(s.error)}
          {s.errorDetail && <code>{s.errorDetail}</code>}
          {s.readFailed && (
            <>
              <span>{t("重新读取磁盘版本后可继续保存，当前草稿将保留。")}</span>
              <button onClick={s.reload}>{t(s.dirty ? "保留草稿并重试" : "重新读取")}</button>
            </>
          )}
          {s.conflict && (
            <>
              <button
                disabled={exportStatus === "writing" || invalid}
                onClick={() => exportFile("draft")}
              >
                {t("导出本地方案")}
              </button>
              <button onClick={s.discardAndReload}>{t("放弃本地修改并重读")}</button>
            </>
          )}
          {!s.conflict && !s.readFailed && (
            <button onClick={s.reload}>{t(s.dirty ? "保留草稿并重试" : "重新读取")}</button>
          )}
        </div>
      )}
      <div className="rp-tabs" aria-label={t("方案视图")}>
        {(Object.keys(tabs) as Tab[]).map((tab) => (
          <button
            type="button"
            key={tab}
            aria-pressed={s.tab === tab}
            onClick={() => s.select(tab)}
          >
            {t(tabs[tab])}
            {tab === "checks" && result.issues.length > 0 && <span>{result.issues.length}</span>}
          </button>
        ))}
      </div>
      {s.tab === "racks" ? (
        <>
          <div className="rp-legend">
            {(["server1", "data", "management"] as const)
              .filter((k) => k !== "management" || inputs.management)
              .map((k) => (
                <span key={k} data-kind={k}>
                  {t(k === "server1" ? "服务器" : kindNames[k])}
                </span>
              ))}
          </div>
          <Elevations inputs={inputs} result={result} choice={choice} setChoice={setChoice} />
        </>
      ) : s.tab === "cables" ? (
        <CableTable
          result={result}
          locate={(target) => {
            setChoice(target);
            s.select("racks");
          }}
        />
      ) : (
        <Checks inputs={inputs} result={result} />
      )}
    </section>
  );
}
export default {
  manifest,
  activity: { label: "机柜规划", icon: "server", Sidebar, Editor, save: saveActivity },
};
