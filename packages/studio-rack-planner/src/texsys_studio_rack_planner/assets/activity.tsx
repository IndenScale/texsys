import React, {
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type KeyboardEvent as ReactKeyboardEvent,
  type ReactNode,
} from "react";
import { t, localizeError } from "../../../../../src/texsys/assets/studio/i18n";
import { Icon } from "../../../../../src/texsys/assets/studio/ui";
import manifest from "./manifest.json";
import {
  defaults,
  endpointId,
  inputsEqual,
  installationRecord,
  numericLimits,
  pduIdFor,
  planSummary,
  resolveSelection,
  sourcePath,
  targetSelection,
  writeSource,
  type Cable,
  type Check,
  type Device,
  type Inputs,
  type Issue,
  type Kind,
  type MissingDeviceLink,
  type NumericKey,
  type Plan,
  type ResolvedSelection,
  type Selection,
} from "./planner";
import { defaultSceneViewState, RackSceneView, type SceneViewState } from "./RackSceneView";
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
const tabOrder: readonly Tab[] = ["racks", "scene", "cables", "checks"];
const tabs: Record<Tab, { label: string; icon: string }> = {
  racks: { label: "机柜立面", icon: "server" },
  scene: { label: "三维场景", icon: "cube" },
  cables: { label: "端口接线表", icon: "list" },
  checks: { label: "容量校核", icon: "check" },
};
const mediumNames: Record<Cable["medium"], string> = {
  om4: "OM4 光跳线",
  cat6a: "Cat 6A 网线",
  power: "电源线",
};
const cableKindNames: Record<Cable["kind"], string> = {
  data: "业务链路",
  management: "管理链路",
  power: "配电连接",
};
const missingLinkNames: Record<MissingDeviceLink, string> = {
  data: "业务端口不足，尚未分配业务上行链路。",
  management: "管理交换机端口不足，尚未分配带外管理链路。",
  power: "PDU 插位不足，尚未完成全部电源端口接线。",
};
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

function isEditableInput(target: EventTarget | null) {
  if (!(target instanceof HTMLElement)) return false;
  if (target.closest("textarea, [contenteditable]")) return true;
  const input = target.closest("input");
  if (!input) return false;
  return !["checkbox", "radio", "range", "button", "submit", "reset"].includes(input.type);
}

function handleHistoryShortcut(
  event: ReactKeyboardEvent<HTMLElement>,
  undo: () => void,
  redo: () => void,
) {
  if (event.defaultPrevented || event.altKey || isEditableInput(event.target)) return;
  const mod = event.metaKey || event.ctrlKey;
  if (!mod) return;
  const key = event.key.toLowerCase();
  if (key === "z" && !event.shiftKey) {
    event.preventDefault();
    undo();
  } else if ((key === "z" && event.shiftKey) || (event.ctrlKey && key === "y")) {
    event.preventDefault();
    redo();
  }
}

function RuleGroup({
  name,
  meta,
  children,
  open = true,
}: {
  name: string;
  meta?: string;
  children: ReactNode;
  open?: boolean;
}) {
  return (
    <details className="rp-rule-group" open={open}>
      <summary>
        <span>{t(name)}</span>
        {meta && <small className="rp-group-summary">{meta}</small>}
      </summary>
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
  const uid = useId();
  const inputId = `${uid}-${field}`;
  const hintId = `${uid}-${field}-hint`;
  const [min, max] = numericLimits[field];
  const value = pending ?? inputs[field];
  const invalid = pending !== undefined;
  const label = t(name);
  const stepBy = (delta: number) => {
    const base = invalid ? inputs[field] : Number(value);
    const next = Math.max(min, Math.min(max, base + delta));
    change(field, String(next));
  };
  return (
    <div className="rp-number">
      <label className="rp-field-label" htmlFor={inputId}>
        {label}
      </label>
      <span className="rp-number-box" data-invalid={invalid || undefined}>
        <button
          type="button"
          className="rp-step"
          tabIndex={-1}
          disabled={!invalid && inputs[field] <= min}
          aria-label={t("减少 {name}", { name: label })}
          onClick={() => stepBy(-1)}
        >
          −
        </button>
        <input
          id={inputId}
          type="number"
          min={min}
          max={max}
          step={1}
          value={value}
          aria-invalid={invalid}
          aria-describedby={invalid ? hintId : undefined}
          title={t("范围 {min}–{max}", { min, max })}
          onChange={(event) => change(field, event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Escape" && invalid) change(field, String(inputs[field]));
          }}
        />
        {unit && <small aria-hidden="true">{unit}</small>}
        <button
          type="button"
          className="rp-step"
          tabIndex={-1}
          disabled={!invalid && inputs[field] >= max}
          aria-label={t("增加 {name}", { name: label })}
          onClick={() => stepBy(1)}
        >
          +
        </button>
      </span>
      {invalid && (
        <small id={hintId} className="rp-field-hint">
          {t("输入 {min} 到 {max} 之间的整数。", { min, max })}
        </small>
      )}
    </div>
  );
}

function SelectField({
  label,
  value,
  onChange,
  children,
}: {
  label: string;
  value: string | number;
  onChange: (value: string) => void;
  children: ReactNode;
}) {
  return (
    <label className="rp-select">
      <span className="rp-field-label">{label}</span>
      <span className="rp-select-box">
        <select value={value} onChange={(e) => onChange(e.target.value)}>
          {children}
        </select>
        <Icon name="chevron-down" size={13} />
      </span>
    </label>
  );
}

function Sidebar(props: ActivityProps) {
  const s = useSession(props);
  const v = s.inputs;
  const ready = s.status === "ready";
  const hasInvalid = Object.keys(s.invalidFields).length > 0;
  const canRevertSaved = ready && !!s.saved && s.dirty && !s.conflict && !s.readFailed;
  const canClearInvalidOnly = ready && hasInvalid && !!s.saved && !s.dirty;
  const canResetExample =
    ready && !s.readFailed && (!inputsEqual(v, defaults) || (hasInvalid && !s.saved));
  const number = (field: NumericKey, name: string, unit?: string) => (
    <NumberField
      {...{ field, name, unit, inputs: v, pending: s.invalidFields[field], change: s.changeNumber }}
    />
  );
  const totalServers = v.servers1U + v.servers2U;
  return (
    <div className="rp-sidebar-shell" onKeyDown={(e) => handleHistoryShortcut(e, s.undo, s.redo)}>
      <div className="rp-sidebar-bar" role="toolbar" aria-label={t("参数编辑操作")}>
        <button
          type="button"
          className="rp-icon-btn"
          disabled={!ready || !s.canUndo}
          aria-label={t("撤销参数修改")}
          title={t("撤销参数修改")}
          onClick={s.undo}
        >
          <Icon name="undo" size={14} />
        </button>
        <button
          type="button"
          className="rp-icon-btn"
          disabled={!ready || !s.canRedo}
          aria-label={t("重做参数修改")}
          title={t("重做参数修改")}
          onClick={s.redo}
        >
          <span className="rp-flip-x">
            <Icon name="undo" size={14} />
          </span>
        </button>
        {canRevertSaved ? (
          <button
            type="button"
            className="rp-text-btn"
            onClick={() => {
              s.clearInvalidFields();
              s.revertToSaved();
            }}
          >
            {t("还原已保存")}
          </button>
        ) : canClearInvalidOnly ? (
          <button type="button" className="rp-text-btn" onClick={s.clearInvalidFields}>
            {t("恢复有效数值")}
          </button>
        ) : (
          <button
            type="button"
            className="rp-text-btn"
            disabled={!canResetExample}
            onClick={() => {
              s.clearInvalidFields();
              s.resetDefaults();
            }}
          >
            {t("恢复示例")}
          </button>
        )}
      </div>

      <fieldset className="rp-sidebar" disabled={!ready} aria-label={t("安装规则")}>
        <RuleGroup
          name="设备清单"
          meta={t("{racks} 柜 · {servers} 台", { racks: v.rackCount, servers: totalServers })}
        >
          {number("rackCount", "机柜数量")}
          {number("rackUnits", "机柜高度", "U")}
          {number("servers1U", "1U 服务器")}
          {number("servers2U", "2U 服务器")}
        </RuleGroup>
        <RuleGroup name="布局与网络" meta={topologyMeta(v)}>
          <SelectField
            label={t("交换机位置")}
            value={v.topology}
            onChange={(val) => s.edit({ ...v, topology: val as Inputs["topology"] })}
          >
            <option value="tor">{t("柜顶交换（ToR）")}</option>
            <option value="row">{t("独立列头柜")}</option>
          </SelectField>
          {number("gapU", "最小设备间距", "U")}
          {number("switchPorts", "每台交换机端口数")}
          <SelectField
            label={t("业务链路")}
            value={v.dataMedium}
            onChange={(val) => s.edit({ ...v, dataMedium: val as Inputs["dataMedium"] })}
          >
            <option value="om4">{t(mediumNames.om4)}</option>
            <option value="cat6a">{t(mediumNames.cat6a)}</option>
          </SelectField>
          <label className="rp-check">
            <input
              type="checkbox"
              checked={v.management}
              onChange={(e) => s.edit({ ...v, management: e.target.checked })}
            />
            <span>{t("配置独立管理交换机")}</span>
          </label>
        </RuleGroup>
        <RuleGroup name="配电与余量" meta={feedMeta(v)}>
          <SelectField
            label={t("PDU 配置")}
            value={v.feeds}
            onChange={(val) => s.edit({ ...v, feeds: Number(val) as 1 | 2 })}
          >
            <option value={2}>{t("双路 PDU（A/B）")}</option>
            <option value={1}>{t("单路 PDU（A）")}</option>
          </SelectField>
          <label className="rp-check">
            <input
              type="checkbox"
              checked={v.dualPower}
              onChange={(e) => s.edit({ ...v, dualPower: e.target.checked })}
            />
            <span>{t("设备要求 A/B 冗余")}</span>
          </label>
          {v.dualPower && v.feeds === 1 && (
            <div className="rp-inline-warn" role="status">
              <span>{t("单路 PDU 无法满足 A/B 独立冗余。")}</span>
              <button type="button" className="rp-link" onClick={() => s.edit({ ...v, feeds: 2 })}>
                {t("改为双路")}
              </button>
            </div>
          )}
          {number("pduKW", "每路 PDU 容量", "kW")}
          {number("pduOutlets", "每路 PDU 插位")}
          {number("reservePct", "预留容量", "%")}
        </RuleGroup>
      </fieldset>
    </div>
  );
}

function rackRange(d: Device) {
  return d.height > 1 ? `U${d.u}–U${d.u + d.height - 1}` : `U${d.u}`;
}
function topologyMeta(v: Inputs) {
  return (
    (v.topology === "tor" ? "ToR" : t("列头柜")) +
    " · " +
    (v.dataMedium === "om4" ? "OM4" : "Cat 6A")
  );
}
function feedMeta(v: Inputs) {
  return (v.feeds === 2 ? "A/B" : "A") + " · " + v.pduKW + " kW";
}
const feedCode = (feed: number) => (feed ? "B" : "A");
const shortKw = (watts: number) => (watts / 1000).toFixed(1) + "kW";
const unitValue = (value: number, unit: string) => value + " " + unit;
const uRatio = (used: number, total: number) => `${used} / ${total} U`;
const pduName = (feed: number) => "PDU " + (feed ? "B" : "A");
const kw = (watts: number) => (watts / 1000).toFixed(2) + " kW";

function CapacityBar({
  value,
  allowance,
  max,
  label,
  decorative = false,
  forceOverload = false,
}: {
  value: number;
  allowance: number;
  max: number;
  label?: string;
  decorative?: boolean;
  forceOverload?: boolean;
}) {
  const safeMax = Math.max(1, max);
  const fillPct = Math.min(100, Math.max(0, (value / safeMax) * 100));
  const markPct = Math.min(100, Math.max(0, (allowance / safeMax) * 100));
  const overload = forceOverload || value > allowance;
  if (decorative) {
    return (
      <span className="rp-meter" data-overload={overload || undefined} aria-hidden="true">
        <span className="rp-meter-fill" style={{ width: `${fillPct}%` }} />
        {allowance < safeMax && <span className="rp-meter-limit" style={{ left: `${markPct}%` }} />}
      </span>
    );
  }
  return (
    <div
      className="rp-meter"
      data-overload={overload || undefined}
      role="meter"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={safeMax}
      aria-valuenow={Math.min(safeMax, value)}
    >
      <span className="rp-meter-fill" style={{ width: `${fillPct}%` }} />
      {allowance < safeMax && (
        <span
          className="rp-meter-limit"
          style={{ left: `${markPct}%` }}
          title={t("预留余量安全上限")}
        />
      )}
    </div>
  );
}

function ElevationsCanvas({
  result,
  inputs,
  resolved,
  issueTargets,
  issuesByRack,
  setChoice,
}: {
  result: Plan;
  inputs: Inputs;
  resolved: ResolvedSelection;
  issueTargets: ReadonlySet<string>;
  issuesByRack: ReadonlyMap<string, Issue[]>;
  setChoice: (value: Selection) => void;
}) {
  const board = useRef<HTMLDivElement>(null);
  const selectedRack = resolved.rack;
  const activeDeviceId =
    resolved.kind === "device"
      ? resolved.device.id
      : resolved.kind === "pdu"
        ? resolved.pduId
        : undefined;

  useEffect(() => {
    const container = board.current;
    if (!container) return;
    const rack = container.querySelector<HTMLElement>(`[data-rack="${selectedRack.id}"]`);
    if (rack) {
      const rackBounds = rack.getBoundingClientRect();
      const bounds = container.getBoundingClientRect();
      if (rackBounds.left < bounds.left || rackBounds.right > bounds.right) {
        container.scrollLeft += rackBounds.left - bounds.left - 16;
      }
    }
    if (activeDeviceId) {
      const targetEl =
        container.querySelector<HTMLElement>(`[data-device-id="${activeDeviceId}"]`) ??
        container.querySelector<HTMLElement>(`[data-pdu-id="${activeDeviceId}"]`);
      if (targetEl) {
        const targetBounds = targetEl.getBoundingClientRect();
        const bounds = container.getBoundingClientRect();
        if (targetBounds.top < bounds.top + 12 || targetBounds.bottom > bounds.bottom - 12) {
          container.scrollTop +=
            targetBounds.top - bounds.top - bounds.height / 2 + targetBounds.height / 2;
        }
      }
    }
  }, [selectedRack.id, activeDeviceId]);

  const focusDeviceButton = (deviceId: string) => {
    requestAnimationFrame(() => {
      board.current
        ?.querySelector<HTMLButtonElement>(`[data-device-id="${deviceId}"]`)
        ?.focus({ preventScroll: false });
    });
  };

  const focusRackHead = (rackId: string) => {
    requestAnimationFrame(() => {
      board.current
        ?.querySelector<HTMLButtonElement>(`[data-rack-head="${rackId}"]`)
        ?.focus({ preventScroll: false });
    });
  };

  return (
    <div className="rp-stage-panel">
      <div className="rp-stage-bar">
        <div className="rp-legend">
          {inputs.servers2U > 0 && <span data-kind="server2">{t("2U 服务器")}</span>}
          {(inputs.servers1U > 0 || inputs.servers2U === 0) && (
            <span data-kind="server1">{t(inputs.servers2U > 0 ? "1U 服务器" : "服务器")}</span>
          )}
          <span data-kind="data">{t("业务交换机")}</span>
          {inputs.management && <span data-kind="management">{t("管理交换机")}</span>}
          {inputs.reservePct > 0 && <span data-kind="reserve">{t("预留机位")}</span>}
        </div>
        {result.racks.length > 2 && (
          <div className="rp-rack-pills" role="group" aria-label={t("快速定位机柜")}>
            {result.racks.map((r) => (
              <button
                key={r.id}
                type="button"
                className="rp-chip"
                aria-pressed={selectedRack.id === r.id}
                data-issue={(issuesByRack.get(r.id)?.length ?? 0) > 0 || undefined}
                onClick={() => setChoice({ rack: r.id })}
              >
                {r.id}
              </button>
            ))}
          </div>
        )}
      </div>

      <div className="rp-board" ref={board}>
        <div className="rp-cabinets">
          {result.racks.map((rack, rackIndex) => {
            const rackIssues = issuesByRack.get(rack.id) ?? [];
            const sortedDevices = [...rack.devices].sort((a, b) => a.u - b.u);
            return (
              <div
                className="rp-cabinet"
                key={rack.id}
                data-rack={rack.id}
                data-selected={selectedRack.id === rack.id || undefined}
                data-issue={rackIssues.length > 0 || undefined}
              >
                <button
                  type="button"
                  className="rp-cabinet-head"
                  data-rack-head={rack.id}
                  aria-pressed={selectedRack.id === rack.id && resolved.kind === "rack"}
                  onClick={() => setChoice({ rack: rack.id })}
                  onKeyDown={(event) => {
                    if (
                      (event.key === "ArrowLeft" || event.key === "ArrowRight") &&
                      result.racks.length > 1
                    ) {
                      event.preventDefault();
                      const nextRack =
                        result.racks[
                          (rackIndex + (event.key === "ArrowRight" ? 1 : result.racks.length - 1)) %
                            result.racks.length
                        ];
                      setChoice({ rack: nextRack.id });
                      focusRackHead(nextRack.id);
                    } else if (event.key === "ArrowDown" && sortedDevices.length > 0) {
                      event.preventDefault();
                      const topDevice = sortedDevices[sortedDevices.length - 1];
                      setChoice({ rack: rack.id, device: topDevice.id });
                      focusDeviceButton(topDevice.id);
                    }
                  }}
                >
                  <span>{rack.id}</span>
                  <small>
                    {t(inputs.topology === "row" && rackIndex === 0 ? "列头柜" : "设备柜")}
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
                  {rack.devices.map((d) => {
                    const selected = activeDeviceId === d.id;
                    const linked = !selected && !!activeDeviceId && resolved.linkedIds.has(d.id);
                    const hasIssue = issueTargets.has(d.id);
                    return (
                      <button
                        key={d.id}
                        type="button"
                        className="rp-device"
                        data-device-id={d.id}
                        data-kind={d.kind}
                        data-linked={linked || undefined}
                        data-issue={hasIssue || undefined}
                        aria-label={t("{device}，{kind}，{units}", {
                          device: d.id,
                          kind: t(kindNames[d.kind]),
                          units: rackRange(d),
                        })}
                        title={
                          d.id +
                          " · " +
                          t(kindNames[d.kind]) +
                          " · " +
                          rackRange(d) +
                          " · " +
                          unitValue(d.watts, "W")
                        }
                        aria-pressed={selected}
                        style={{
                          gridRow: `${inputs.rackUnits - d.u - d.height + 2} / span ${d.height}`,
                        }}
                        onClick={() => setChoice({ rack: rack.id, device: d.id })}
                        onKeyDown={(event) => {
                          const pos = sortedDevices.findIndex((item) => item.id === d.id);
                          if (event.key === "ArrowUp" && pos < sortedDevices.length - 1) {
                            event.preventDefault();
                            const target = sortedDevices[pos + 1];
                            setChoice({ rack: rack.id, device: target.id });
                            focusDeviceButton(target.id);
                          } else if (event.key === "ArrowDown" && pos > 0) {
                            event.preventDefault();
                            const target = sortedDevices[pos - 1];
                            setChoice({ rack: rack.id, device: target.id });
                            focusDeviceButton(target.id);
                          } else if (
                            (event.key === "ArrowLeft" || event.key === "ArrowRight") &&
                            result.racks.length > 1
                          ) {
                            event.preventDefault();
                            const nextRack =
                              result.racks[
                                (rackIndex +
                                  (event.key === "ArrowRight" ? 1 : result.racks.length - 1)) %
                                  result.racks.length
                              ];
                            const peer = nextRack.devices.reduce<Device | undefined>(
                              (best, cand) =>
                                !best || Math.abs(cand.u - d.u) < Math.abs(best.u - d.u)
                                  ? cand
                                  : best,
                              undefined,
                            );
                            setChoice({ rack: nextRack.id, device: peer?.id });
                            if (peer) focusDeviceButton(peer.id);
                            else focusRackHead(nextRack.id);
                          } else if (event.key === "Escape") {
                            event.preventDefault();
                            setChoice({ rack: rack.id });
                            focusRackHead(rack.id);
                          }
                        }}
                      >
                        <span className="rp-slots" aria-hidden="true" />
                        <span className="rp-device-id">{d.id}</span>
                      </button>
                    );
                  })}
                </div>
                <div className="rp-rack-foot">
                  <span>
                    {t("占用 {used} / {total} U", { used: rack.usedU, total: inputs.rackUnits })}
                  </span>
                  <span>{kw(rack.watts)}</span>
                </div>
                <div className="rp-cabinet-pdus" role="group" aria-label={t("机柜配电回路")}>
                  {rack.feedWatts.map((w, feed) => {
                    const id = pduIdFor(rack.id, feed);
                    const safeWatts = Math.floor(
                      inputs.pduKW * 1000 * ((100 - inputs.reservePct) / 100),
                    );
                    const safeOutlets = Math.floor(
                      inputs.pduOutlets * ((100 - inputs.reservePct) / 100),
                    );
                    const overloaded =
                      w > safeWatts || rack.outlets[feed] > safeOutlets || issueTargets.has(id);
                    const pct = Math.min(100, Math.round((w / (inputs.pduKW * 1000)) * 100));
                    return (
                      <button
                        key={id}
                        type="button"
                        className="rp-mini-pdu"
                        data-pdu-id={id}
                        aria-pressed={activeDeviceId === id}
                        data-overload={overloaded || undefined}
                        aria-label={t("{pdu}，{power}，{used} / {total} 个插位", {
                          pdu: id,
                          power: kw(w),
                          used: rack.outlets[feed],
                          total: inputs.pduOutlets,
                        })}
                        title={
                          id +
                          " · " +
                          kw(w) +
                          " · " +
                          t("{used} / {total} 个插位", {
                            used: rack.outlets[feed],
                            total: inputs.pduOutlets,
                          })
                        }
                        onClick={() => setChoice({ rack: rack.id, device: id })}
                      >
                        <span className="rp-mini-pdu-label">{feedCode(feed)}</span>
                        <span className="rp-mini-pdu-track">
                          <span style={{ width: `${pct}%` }} />
                        </span>
                        <span className="rp-mini-pdu-val">{shortKw(w)}</span>
                      </button>
                    );
                  })}
                </div>
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}

function Inspector({
  inputs,
  result,
  resolved,
  activeTab,
  setChoice,
  onLocateIn,
  onOpenCablesFor,
}: {
  inputs: Inputs;
  result: Plan;
  resolved: ResolvedSelection;
  activeTab: "racks" | "scene";
  setChoice: (selection: Selection) => void;
  onLocateIn: (tab: "racks" | "scene", selection: Selection) => void;
  onOpenCablesFor: (rackId: string, queryText?: string) => void;
}) {
  const selectedRack = resolved.rack;
  const rackIndex = result.racks.findIndex((r) => r.id === selectedRack.id);
  const safeWatts = Math.floor(inputs.pduKW * 1000 * ((100 - inputs.reservePct) / 100));
  const safeOutlets = Math.floor(inputs.pduOutlets * ((100 - inputs.reservePct) / 100));
  const currentSelection: Selection =
    resolved.kind === "device"
      ? { rack: selectedRack.id, device: resolved.device.id }
      : resolved.kind === "pdu"
        ? { rack: selectedRack.id, device: resolved.pduId }
        : { rack: selectedRack.id };

  const renderIssueList = (issues: Issue[]) =>
    issues.length > 0 && (
      <div className="rp-detail-issues" role="status">
        {issues.map((item, idx) => (
          <p key={idx} className="rp-detail-issue">
            <Icon name="issue" size={13} />
            <span>{t(issueNames[item.code], { count: item.count, limit: item.limit })}</span>
          </p>
        ))}
      </div>
    );

  return (
    <aside className="rp-detail" aria-label={t("安装明细")}>
      <div className="rp-detail-head">
        <div className="rp-detail-title">
          <Icon
            name={
              resolved.kind === "rack" ? "server" : resolved.kind === "pdu" ? "sliders" : "module"
            }
            size={15}
          />
          {resolved.kind === "rack" ? (
            <h3>{selectedRack.id}</h3>
          ) : (
            <div className="rp-breadcrumb">
              <button
                type="button"
                className="rp-link"
                onClick={() => setChoice({ rack: selectedRack.id })}
              >
                {selectedRack.id}
              </button>
              <span aria-hidden="true">/</span>
              <h3>
                {resolved.kind === "device" ? resolved.device.id : pduName(resolved.feedIndex)}
              </h3>
            </div>
          )}
        </div>
        {resolved.kind === "rack" && result.racks.length > 1 && (
          <div className="rp-stepper">
            <button
              type="button"
              className="rp-icon-btn"
              aria-label={t("上一机柜")}
              title={t("上一机柜")}
              onClick={() => {
                const prev =
                  result.racks[(rackIndex + result.racks.length - 1) % result.racks.length];
                setChoice({ rack: prev.id });
              }}
            >
              <Icon name="chevron-left" size={14} />
            </button>
            <button
              type="button"
              className="rp-icon-btn"
              aria-label={t("下一机柜")}
              title={t("下一机柜")}
              onClick={() => {
                const next = result.racks[(rackIndex + 1) % result.racks.length];
                setChoice({ rack: next.id });
              }}
            >
              <Icon name="chevron-right" size={14} />
            </button>
          </div>
        )}
      </div>

      <div className="rp-detail-tools">
        <button
          type="button"
          className="rp-chip"
          onClick={() => onLocateIn(activeTab === "racks" ? "scene" : "racks", currentSelection)}
        >
          <Icon name={activeTab === "racks" ? "cube" : "server"} size={13} />
          {t(activeTab === "racks" ? "三维查看" : "立面查看")}
        </button>
        <button
          type="button"
          className="rp-chip"
          onClick={() =>
            onOpenCablesFor(
              selectedRack.id,
              resolved.kind === "device"
                ? resolved.device.id
                : resolved.kind === "pdu"
                  ? resolved.pduId
                  : undefined,
            )
          }
        >
          <Icon name="list" size={13} />
          {t("查看接线")}
        </button>
      </div>

      {resolved.kind === "device" ? (
        <>
          <dl>
            <dt>{t("设备模板")}</dt>
            <dd>{t(kindNames[resolved.device.kind])}</dd>
            <dt>{t("安装位置")}</dt>
            <dd>
              {selectedRack.id} / {rackRange(resolved.device)}
            </dd>
            <dt>{t("规划功率")}</dt>
            <dd>{unitValue(resolved.device.watts, "W")}</dd>
            <dt>{t("供电方式")}</dt>
            <dd>{t(inputs.dualPower ? "双电源（PSU1 + PSU2）" : "单电源（PSU1）")}</dd>
          </dl>
          {renderIssueList(resolved.issues)}
          {resolved.missingLinks.length > 0 && (
            <div className="rp-detail-issues" role="status">
              {resolved.missingLinks.map((m) => (
                <p key={m} className="rp-detail-issue">
                  <Icon name="warning" size={13} />
                  <span>{t(missingLinkNames[m])}</span>
                </p>
              ))}
            </div>
          )}
          <h4>
            {t("已接端口")}
            <small>{resolved.ports.length}</small>
          </h4>
          {resolved.ports.length > 0 ? (
            <ul className="rp-device-links">
              {resolved.ports.map((p) => (
                <li key={p.cable.id}>
                  <span className="rp-port-local">
                    <code>{p.localPort}</code>
                    <small>{t(cableKindNames[p.cable.kind])}</small>
                  </span>
                  <button
                    type="button"
                    className="rp-link"
                    title={t("查看 {target}", { target: p.peerId })}
                    onClick={() => setChoice(targetSelection(result, p.peerEndpoint))}
                  >
                    {p.peerEndpoint}
                  </button>
                </li>
              ))}
            </ul>
          ) : (
            <p className="rp-muted-note">{t("当前设备暂无可用端口连接。")}</p>
          )}
          <button
            type="button"
            className="rp-link rp-back-link"
            onClick={() => setChoice({ rack: selectedRack.id })}
          >
            {t("返回机柜明细")}
          </button>
        </>
      ) : resolved.kind === "pdu" ? (
        <>
          <dl>
            <dt>{t("所属机柜")}</dt>
            <dd>{selectedRack.id}</dd>
            <dt>{t("校核负载")}</dt>
            <dd>{kw(resolved.watts)}</dd>
            <dt>{t("余量上限")}</dt>
            <dd>
              {kw(resolved.safeWatts)} / {kw(resolved.maxWatts)}
            </dd>
            <dt>{t("已用插位")}</dt>
            <dd>
              {t("{used} / {total} 个插位", {
                used: resolved.outletsUsed,
                total: resolved.maxOutlets,
              })}
            </dd>
          </dl>
          <CapacityBar
            value={resolved.watts}
            allowance={resolved.safeWatts}
            max={resolved.maxWatts}
            forceOverload={resolved.outletsUsed > resolved.safeOutlets}
            label={t("PDU 校核负载")}
          />
          {renderIssueList(resolved.issues)}
          {inputs.feeds === 2 && (
            <button
              type="button"
              className="rp-link rp-switch-pdu"
              onClick={() =>
                setChoice({
                  rack: selectedRack.id,
                  device: pduIdFor(selectedRack.id, resolved.feedIndex === 0 ? 1 : 0),
                })
              }
            >
              {t("切换到另一路 PDU")}
            </button>
          )}
          <h4>
            {t("插位分配")}
            <small>{resolved.ports.length}</small>
          </h4>
          {resolved.ports.length > 0 ? (
            <ul className="rp-device-links">
              {resolved.ports.map((p) => (
                <li key={p.cable.id}>
                  <span className="rp-port-local">
                    <code>{p.localPort}</code>
                  </span>
                  <button
                    type="button"
                    className="rp-link"
                    title={t("查看 {target}", { target: p.peerId })}
                    onClick={() => setChoice(targetSelection(result, p.peerEndpoint))}
                  >
                    {p.peerEndpoint}
                  </button>
                </li>
              ))}
            </ul>
          ) : (
            <p className="rp-muted-note">{t("当前回路尚未接入设备。")}</p>
          )}
          <button
            type="button"
            className="rp-link rp-back-link"
            onClick={() => setChoice({ rack: selectedRack.id })}
          >
            {t("返回机柜明细")}
          </button>
        </>
      ) : (
        <>
          <dl>
            <dt>{t("机柜角色")}</dt>
            <dd>
              {t(
                inputs.topology === "row" && result.racks[0] === selectedRack ? "列头柜" : "设备柜",
              )}
            </dd>
            <dt>{t("已装服务器")}</dt>
            <dd>{selectedRack.serverCount}</dd>
            <dt>{t("占用机位")}</dt>
            <dd>{uRatio(selectedRack.usedU, inputs.rackUnits)}</dd>
            <dt>{t("预留机位")}</dt>
            <dd>{unitValue(selectedRack.reservedU, "U")}</dd>
            <dt>{t("设备总功率")}</dt>
            <dd>{kw(selectedRack.watts)}</dd>
          </dl>
          <CapacityBar
            value={selectedRack.usedU}
            allowance={Math.max(1, inputs.rackUnits - selectedRack.reservedU)}
            max={inputs.rackUnits}
            forceOverload={resolved.issues.some((i) => i.category === "space")}
            label={t("机柜机位占用")}
          />
          {renderIssueList(resolved.issues)}
          <h4>{t("PDU 负载")}</h4>
          {selectedRack.feedWatts.map((w, i) => {
            const pduId = pduIdFor(selectedRack.id, i);
            const overload = w > safeWatts || selectedRack.outlets[i] > safeOutlets;
            return (
              <button
                type="button"
                className="rp-feed"
                key={pduId}
                data-overload={overload || undefined}
                onClick={() => setChoice({ rack: selectedRack.id, device: pduId })}
              >
                <div className="rp-feed-head">
                  <span>{pduName(i)}</span>
                  <span>{kw(w)}</span>
                </div>
                <CapacityBar
                  decorative
                  value={w}
                  allowance={safeWatts}
                  max={inputs.pduKW * 1000}
                  forceOverload={overload}
                />
                <small>
                  {t("{used} / {total} 个插位", {
                    used: selectedRack.outlets[i],
                    total: inputs.pduOutlets,
                  })}
                  {" · "}
                  {t("上限 {kw}", { kw: kw(safeWatts) })}
                </small>
              </button>
            );
          })}
          <p className="rp-muted-note">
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
  );
}

type CableFilters = {
  rack: string;
  kind: string;
  medium: string;
  query: string;
  crossRackOnly: boolean;
};

function CableTable({
  result,
  filters,
  setFilters,
  locateIn,
}: {
  result: Plan;
  filters: CableFilters;
  setFilters: (patch: Partial<CableFilters>) => void;
  locateIn: (tab: "racks" | "scene", selection: Selection) => void;
}) {
  const chosenRack = result.racks.some((r) => r.id === filters.rack) ? filters.rack : "";
  const term = filters.query.trim().toLowerCase();
  const hasActiveFilter = !!(
    chosenRack ||
    filters.kind ||
    filters.medium ||
    term ||
    filters.crossRackOnly
  );
  const rows = result.cables.filter((c) => {
    if (chosenRack && c.fromRack !== chosenRack && c.toRack !== chosenRack) return false;
    if (filters.kind && c.kind !== filters.kind) return false;
    if (filters.medium && c.medium !== filters.medium) return false;
    if (filters.crossRackOnly && c.fromRack === c.toRack) return false;
    if (
      term &&
      ![c.id, c.from, c.to, c.fromRack, c.toRack].some((field) =>
        field.toLowerCase().includes(term),
      )
    )
      return false;
    return true;
  });

  return (
    <div className="rp-schedule">
      <div className="rp-filters">
        <label>
          <span>{t("机柜")}</span>
          <span className="rp-select-box rp-select-filter">
            <select value={chosenRack} onChange={(e) => setFilters({ rack: e.target.value })}>
              <option value="">{t("全部机柜")}</option>
              {result.racks.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.id}
                </option>
              ))}
            </select>
            <Icon name="chevron-down" size={12} />
          </span>
        </label>
        <label>
          <span>{t("用途")}</span>
          <span className="rp-select-box rp-select-filter">
            <select value={filters.kind} onChange={(e) => setFilters({ kind: e.target.value })}>
              <option value="">{t("全部用途")}</option>
              {(Object.entries(cableKindNames) as [Cable["kind"], string][]).map(([id, name]) => (
                <option key={id} value={id}>
                  {t(name)}
                </option>
              ))}
            </select>
            <Icon name="chevron-down" size={12} />
          </span>
        </label>
        <label>
          <span>{t("线材")}</span>
          <span className="rp-select-box rp-select-filter">
            <select value={filters.medium} onChange={(e) => setFilters({ medium: e.target.value })}>
              <option value="">{t("全部线材")}</option>
              {(Object.entries(mediumNames) as [Cable["medium"], string][]).map(([id, name]) => (
                <option key={id} value={id}>
                  {t(name)}
                </option>
              ))}
            </select>
            <Icon name="chevron-down" size={12} />
          </span>
        </label>
        <input
          type="search"
          className="rp-search-input"
          value={filters.query}
          placeholder={t("搜索设备、端口或线号…")}
          aria-label={t("搜索接线")}
          onChange={(e) => setFilters({ query: e.target.value })}
        />
        <label className="rp-check">
          <input
            type="checkbox"
            checked={filters.crossRackOnly}
            onChange={(e) => setFilters({ crossRackOnly: e.target.checked })}
          />
          <span>{t("仅跨柜")}</span>
        </label>
        {hasActiveFilter && (
          <button
            type="button"
            className="rp-link"
            onClick={() =>
              setFilters({
                rack: "",
                kind: "",
                medium: "",
                query: "",
                crossRackOnly: false,
              })
            }
          >
            {t("清除筛选")}
          </button>
        )}
        <small className="rp-filter-count">{t("{count} 条接线", { count: rows.length })}</small>
      </div>
      <div className="rp-table-scroll">
        <table>
          <thead>
            <tr>
              {["线号", "用途", "起点端口", "终点端口", "线材"].map((h) => (
                <th key={h}>{t(h)}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((c) => {
              const fromDev = endpointId(c.from);
              const toDev = endpointId(c.to);
              const crossRack = c.fromRack !== c.toRack;
              return (
                <tr key={c.id}>
                  <td className="rp-mono">{c.id}</td>
                  <td>
                    <span className="rp-kind-pill" data-kind={c.kind}>
                      {t(cableKindNames[c.kind])}
                    </span>
                  </td>
                  <td>
                    <div className="rp-endpoint-cell">
                      <button
                        type="button"
                        className="rp-link rp-mono"
                        title={t("在机柜立面定位 {device}", { device: fromDev })}
                        onClick={() => locateIn("racks", targetSelection(result, c.from))}
                      >
                        {c.from}
                      </button>
                      <small>{c.fromRack}</small>
                      <button
                        type="button"
                        className="rp-icon-btn rp-locate-inline"
                        aria-label={t("在三维场景定位 {device}", { device: fromDev })}
                        title={t("在三维场景定位 {device}", { device: fromDev })}
                        onClick={() => locateIn("scene", targetSelection(result, c.from))}
                      >
                        <Icon name="cube" size={12} />
                      </button>
                    </div>
                  </td>
                  <td>
                    <div className="rp-endpoint-cell">
                      <button
                        type="button"
                        className="rp-link rp-mono"
                        title={t("在机柜立面定位 {device}", { device: toDev })}
                        onClick={() => locateIn("racks", targetSelection(result, c.to))}
                      >
                        {c.to}
                      </button>
                      <small>{c.toRack}</small>
                      {crossRack && <span className="rp-cross-tag">{t("跨柜")}</span>}
                      <button
                        type="button"
                        className="rp-icon-btn rp-locate-inline"
                        aria-label={t("在三维场景定位 {device}", { device: toDev })}
                        title={t("在三维场景定位 {device}", { device: toDev })}
                        onClick={() => locateIn("scene", targetSelection(result, c.to))}
                      >
                        <Icon name="cube" size={12} />
                      </button>
                    </div>
                  </td>
                  <td>{t(mediumNames[c.medium])}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
        {!rows.length && <p className="rp-empty-table">{t("当前筛选没有对应接线。")}</p>}
      </div>
    </div>
  );
}

function Checks({
  inputs,
  result,
  summary,
  locateIn,
}: {
  inputs: Inputs;
  result: Plan;
  summary: ReturnType<typeof planSummary>;
  locateIn: (tab: "racks" | "scene", selection: Selection) => void;
}) {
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
  const redundancyCaption = inputs.dualPower
    ? inputs.feeds === 2
      ? t("已配置 2 / 2 路独立供电（A + B）")
      : t("当前仅配置 1 / 2 路供电（缺少 B 路）")
    : inputs.feeds === 2
      ? t("已配置 2 路供电（单电源分路均衡）")
      : t("已配置 1 / 1 路供电（单电源方案）");

  return (
    <div className="rp-checklist-wrap">
      <div
        className="rp-check-banner"
        data-problem={result.issues.length > 0 || undefined}
        role="status"
      >
        <Icon name={result.issues.length ? "issue" : "tick"} size={16} />
        <span>
          {result.issues.length
            ? t("共有 {count} 项安装或容量约束待处理，点击目标编号可定位到立面或三维场景。", {
                count: result.issues.length,
              })
            : t("全部 4 类工程容量与冗余校核均已满足。")}
        </span>
      </div>

      <div className="rp-checklist">
        {(Object.keys(checkNames) as Check[]).map((key) => {
          const checkInfo = summary.checks[key];
          const problems = checkInfo.issues;
          const requiredFeeds = inputs.dualPower ? 2 : 1;
          const feedCap = Math.max(requiredFeeds, inputs.feeds);
          return (
            <section
              key={key}
              className="rp-check-card"
              data-problem={!!problems.length || undefined}
            >
              <div className="rp-check-heading">
                <Icon name={problems.length ? "issue" : "tick"} size={16} />
                <h3>{t(checkNames[key])}</h3>
                <span className="rp-status-pill" data-problem={!!problems.length}>
                  {t(problems.length ? "待处理" : "已满足")}
                </span>
              </div>
              {key === "power" ? (
                <div className="rp-check-metric">
                  <CapacityBar
                    value={summary.peakFeedWatts}
                    allowance={Math.max(1, summary.safeWatts)}
                    max={Math.max(1, summary.maxWatts)}
                    forceOverload={problems.some((p) => p.code === "watts")}
                    label={t("PDU 功率负载")}
                  />
                  <small>
                    {t("单路最高功率 {used} / 余量上限 {limit}", {
                      used: kw(summary.peakFeedWatts),
                      limit: kw(summary.safeWatts),
                    })}
                  </small>
                  <CapacityBar
                    value={summary.peakFeedOutlets}
                    allowance={Math.max(1, summary.safeOutlets)}
                    max={Math.max(1, inputs.pduOutlets)}
                    forceOverload={problems.some(
                      (p) => p.code === "outlets" || p.code === "outlet-reserve",
                    )}
                    label={t("PDU 插位占用")}
                  />
                  <small>
                    {t("单路最高插位 {used} / 余量上限 {limit} 个", {
                      used: summary.peakFeedOutlets,
                      limit: summary.safeOutlets,
                    })}
                  </small>
                </div>
              ) : key === "redundancy" ? (
                <div className="rp-check-metric">
                  <CapacityBar
                    value={inputs.feeds}
                    allowance={feedCap}
                    max={feedCap}
                    forceOverload={!checkInfo.passed}
                    label={t(checkNames.redundancy)}
                  />
                  <small>{redundancyCaption}</small>
                </div>
              ) : (
                <div className="rp-check-metric">
                  <CapacityBar
                    value={
                      !checkInfo.passed && checkInfo.used === 0
                        ? Math.max(1, checkInfo.maximum)
                        : checkInfo.used
                    }
                    allowance={Math.max(1, checkInfo.allowance)}
                    max={Math.max(1, checkInfo.maximum)}
                    forceOverload={!checkInfo.passed}
                    label={t(checkNames[key])}
                  />
                  <small>
                    {key === "space"
                      ? t("单柜最高占用 {used} U / 可用上限 {limit} U", {
                          used: summary.checks.space.used,
                          limit: summary.checks.space.allowance,
                        })
                      : t("单台交换机最高占用 {used} 口 / 余量上限 {limit} 口", {
                          used: summary.checks.network.used,
                          limit: summary.checks.network.allowance,
                        })}
                  </small>
                </div>
              )}
              <p className="rp-check-desc">{details[key]}</p>
              {problems.length > 0 && (
                <div className="rp-issue-list">
                  {problems.map((i, index) => (
                    <div className="rp-issue-row" key={index}>
                      {i.target && (
                        <span className="rp-issue-targets">
                          <button
                            type="button"
                            className="rp-target-chip"
                            title={t("在机柜立面定位 {device}", { device: i.target })}
                            onClick={() => locateIn("racks", targetSelection(result, i.target))}
                          >
                            {i.target}
                          </button>
                          <button
                            type="button"
                            className="rp-icon-btn"
                            aria-label={t("在三维场景定位 {device}", { device: i.target })}
                            title={t("在三维场景定位 {device}", { device: i.target })}
                            onClick={() => locateIn("scene", targetSelection(result, i.target))}
                          >
                            <Icon name="cube" size={12} />
                          </button>
                        </span>
                      )}
                      <span className="rp-issue">
                        {t(issueNames[i.code], { count: i.count, limit: i.limit })}
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </section>
          );
        })}
      </div>
    </div>
  );
}

function Editor(props: ActivityProps) {
  const s = useSession(props);
  const [choice, setChoice] = useState<Selection>({ rack: "R01" });
  const [sceneViewState, setSceneViewState] = useState<SceneViewState>(defaultSceneViewState);
  const [sceneFocusRequest, setSceneFocusRequest] = useState<{
    targetId: string;
    token: number;
  }>();
  const focusTokenRef = useRef(0);
  const [cableFilters, setCableFilters] = useState<CableFilters>({
    rack: "",
    kind: "",
    medium: "",
    query: "",
    crossRackOnly: false,
  });
  const [exportState, setExportState] = useState<{
    status: "idle" | "writing" | "done" | "draft-exported" | "error";
    epoch: number;
    error: string;
  }>({ status: "idle", epoch: -1, error: "" });
  const exportLock = useRef(false);
  const tabRefs = useRef<(HTMLButtonElement | null)[]>([]);

  const updateSceneViewState = useCallback((patch: Partial<SceneViewState>) => {
    setSceneViewState((prev) => ({ ...prev, ...patch }));
  }, []);

  const handleSceneFocusConsumed = useCallback((token: number) => {
    setSceneFocusRequest((prev) => (prev?.token === token ? undefined : prev));
  }, []);

  const exportStatus =
    exportState.status === "writing" ||
    exportState.status === "error" ||
    exportState.epoch === s.editEpoch
      ? exportState.status
      : "idle";
  const exportError = exportState.error;

  const summary = useMemo(() => planSummary(s.inputs, s.result), [s.inputs, s.result]);
  const resolved = useMemo(
    () => resolveSelection(s.result, s.inputs, choice),
    [s.result, s.inputs, choice],
  );
  const issueTargets = useMemo(
    () => new Set(summary.issuesByTarget.keys()),
    [summary.issuesByTarget],
  );

  async function exportFile(kind: "installation" | "draft") {
    if (exportLock.current) return;
    exportLock.current = true;
    const startEpoch = s.editEpoch;
    setExportState({ status: "writing", epoch: startEpoch, error: "" });
    try {
      const contents =
        kind === "draft"
          ? writeSource(s.inputs)
          : JSON.stringify(installationRecord(s.inputs, s.result), null, 2) + "\n";
      const written = await props.exportText(
        kind === "draft" ? "rack-plan.local.json" : "rack-installation.json",
        contents,
      );
      setExportState({
        status: written ? (kind === "draft" ? "draft-exported" : "done") : "idle",
        epoch: startEpoch,
        error: "",
      });
    } catch (error) {
      setExportState({
        status: "error",
        epoch: startEpoch,
        error: localizeError(error instanceof Error ? error.message : String(error)),
      });
    } finally {
      exportLock.current = false;
    }
  }

  if (["initial", "loading", "failed"].includes(s.status))
    return (
      <section className="rp-editor">
        <div className="rp-editor-inner">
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
                <button type="button" onClick={s.reload}>
                  {t("重新读取")}
                </button>
              </>
            ) : (
              t("正在读取机柜方案…")
            )}
          </div>
        </div>
      </section>
    );

  const { result, inputs } = s;
  const invalid = Object.keys(s.invalidFields).length > 0;
  const locateIn = (targetTab: "racks" | "scene", target: Selection) => {
    setChoice(target);
    if (targetTab === "scene") {
      const resolvedTarget = resolveSelection(result, inputs, target);
      const targetId =
        resolvedTarget.kind === "device"
          ? resolvedTarget.device.id
          : resolvedTarget.kind === "pdu"
            ? resolvedTarget.pduId
            : resolvedTarget.rack.id;
      focusTokenRef.current += 1;
      setSceneFocusRequest({ targetId, token: focusTokenRef.current });
    }
    s.select(targetTab);
  };

  return (
    <section
      className="rp-editor"
      aria-label={t("机柜安装规划")}
      onKeyDown={(e) => handleHistoryShortcut(e, s.undo, s.redo)}
    >
      <div className="rp-editor-inner">
        <div className="rp-top-chrome">
          <header className="rp-heading">
            <div className="rp-heading-main">
              <div className="rp-title-row">
                <h2>{t("机柜安装规划")}</h2>
                {(exportStatus === "done" || exportStatus === "draft-exported") && (
                  <span className="rp-export-ok" role="status">
                    <Icon name="tick" size={12} />
                    {t(exportStatus === "draft-exported" ? "本地方案已导出。" : "安装记录已导出。")}
                  </span>
                )}
              </div>
              <div className="rp-meta-row">
                <span>
                  {t("{racks} 个机柜 · {used} / {total} 台服务器已上架", {
                    racks: inputs.rackCount,
                    used: result.installed,
                    total: result.requested,
                  })}
                </span>
                <span className="rp-file-badge" data-dirty={s.dirty || undefined}>
                  <code>{sourcePath}</code>
                  <small>{t(s.dirty ? "有未保存修改" : s.saved ? "已保存" : "示例参数")}</small>
                </span>
                {!s.dirty && s.saved && !s.error && (
                  <button type="button" className="rp-link rp-reload-inline" onClick={s.reload}>
                    {t("重新读取")}
                  </button>
                )}
              </div>
            </div>
            <div className="rp-actions">
              <button
                type="button"
                className="rp-secondary"
                disabled={exportStatus === "writing" || invalid}
                onClick={() => void exportFile("installation")}
              >
                <Icon name="download" size={14} />
                {t(exportStatus === "writing" ? "正在导出…" : "导出安装记录")}
              </button>
              <button
                type="button"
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

          <div className="rp-kpi-strip" role="region" aria-label={t("方案关键指标")}>
            <div
              className="rp-kpi"
              data-warn={result.missing.length > 0 || result.requested === 0 || undefined}
            >
              <small>{t("上架进度")}</small>
              <strong>
                {t("{used} / {total} 台", { used: result.installed, total: result.requested })}
              </strong>
              <span>
                {t("1U {s1} 台 · 2U {s2} 台", { s1: inputs.servers1U, s2: inputs.servers2U })}
              </span>
            </div>
            <div className="rp-kpi">
              <small>{t("机位占用")}</small>
              <strong>{uRatio(summary.totalUsedU, summary.totalCapacityU)}</strong>
              <span>
                {t("预留 {reserve} U · 间距 {gap} U", {
                  reserve: summary.totalReservedU,
                  gap: inputs.gapU,
                })}
              </span>
            </div>
            <div className="rp-kpi">
              <small>{t("规划总功率")}</small>
              <strong>{kw(summary.totalWatts)}</strong>
              <span>
                {t("单柜峰值 {peak} · {cables} 条接线", {
                  peak: kw(summary.peakRackWatts),
                  cables: result.cables.length,
                })}
              </span>
            </div>
            <button
              type="button"
              className="rp-kpi rp-kpi-action"
              data-pass={result.issues.length === 0 || undefined}
              data-warn={result.issues.length > 0 || undefined}
              onClick={() => s.select("checks")}
            >
              <small>{t("容量与冗余校核")}</small>
              <strong>
                <Icon name={result.issues.length ? "issue" : "tick"} size={14} />
                {result.issues.length
                  ? t("{count} 项待处理", { count: result.issues.length })
                  : t("全部已满足")}
              </strong>
              <span>
                {t(
                  inputs.topology === "row" ? "独立列头柜 · 查看校核" : "柜顶交换（ToR）· 查看校核",
                )}
              </span>
            </button>
          </div>

          {exportStatus === "error" && (
            <div className="rp-error" role="alert">
              <span>{t("导出文件失败：{reason}", { reason: exportError })}</span>
              <button
                type="button"
                onClick={() => setExportState({ status: "idle", epoch: -1, error: "" })}
              >
                {t("关闭提示")}
              </button>
            </div>
          )}
          {invalid && (
            <div className="rp-error" role="status">
              <span>{t("修正标记的数值后即可保存或导出。当前显示上次有效的布局。")}</span>
              <button type="button" onClick={s.clearInvalidFields}>
                {t("恢复有效数值")}
              </button>
            </div>
          )}
          {result.missing.length > 0 && (
            <div className="rp-error rp-unplaced-banner" role="status">
              <Icon name="warning" size={14} />
              <span>
                {t("有 {count} 台服务器因容量或结构约束尚未上架：{list}", {
                  count: result.missing.length,
                  list:
                    result.missing.slice(0, 6).join(", ") + (result.missing.length > 6 ? "…" : ""),
                })}
              </span>
              <button type="button" onClick={() => s.select("checks")}>
                {t("查看原因")}
              </button>
            </div>
          )}
          {s.error && (
            <div className="rp-error" role="alert">
              <span>
                {s.error === "rack-source-conflict"
                  ? t("磁盘方案已改变。可先导出本地记录，再重新读取磁盘方案。")
                  : s.error === "missing-rack-version"
                    ? t("保存后缺少文件版本，请重新读取。")
                    : s.error === "invalid-rack-source"
                      ? t("检查 rack-plan.json 的版本和输入范围，然后重试。")
                      : localizeError(s.error)}
              </span>
              {s.errorDetail && <code>{s.errorDetail}</code>}
              {s.readFailed && (
                <>
                  <span>{t("重新读取磁盘版本后可继续保存，当前草稿将保留。")}</span>
                  <button type="button" onClick={s.reload}>
                    {t(s.dirty ? "保留草稿并重试" : "重新读取")}
                  </button>
                </>
              )}
              {s.conflict && (
                <>
                  <button
                    type="button"
                    disabled={exportStatus === "writing" || invalid}
                    onClick={() => void exportFile("draft")}
                  >
                    {t("导出本地方案")}
                  </button>
                  <button type="button" onClick={s.discardAndReload}>
                    {t("放弃本地修改并重读")}
                  </button>
                </>
              )}
              {!s.conflict && !s.readFailed && (
                <>
                  {s.error === "missing-rack-version" || s.error === "invalid-rack-source" ? (
                    <button type="button" onClick={s.reload}>
                      {t("重新读取")}
                    </button>
                  ) : (
                    <button type="button" disabled={invalid} onClick={s.save}>
                      {t("重试保存")}
                    </button>
                  )}
                  <button type="button" onClick={s.dismissError}>
                    {t("关闭提示")}
                  </button>
                </>
              )}
            </div>
          )}

          <div className="rp-tabs" role="tablist" aria-label={t("方案视图")}>
            {tabOrder.map((tab, idx) => {
              const active = s.tab === tab;
              return (
                <button
                  ref={(el) => {
                    tabRefs.current[idx] = el;
                  }}
                  id={`rp-tab-${tab}`}
                  type="button"
                  role="tab"
                  key={tab}
                  aria-selected={active}
                  aria-controls={`rp-panel-${tab}`}
                  tabIndex={active ? 0 : -1}
                  onClick={() => s.select(tab)}
                  onKeyDown={(e) => {
                    let nextIdx = -1;
                    if (e.key === "ArrowRight") nextIdx = (idx + 1) % tabOrder.length;
                    else if (e.key === "ArrowLeft")
                      nextIdx = (idx + tabOrder.length - 1) % tabOrder.length;
                    else if (e.key === "Home") nextIdx = 0;
                    else if (e.key === "End") nextIdx = tabOrder.length - 1;
                    if (nextIdx >= 0) {
                      e.preventDefault();
                      s.select(tabOrder[nextIdx]);
                      tabRefs.current[nextIdx]?.focus();
                    }
                  }}
                >
                  <Icon name={tabs[tab].icon} size={14} />
                  <span>{t(tabs[tab].label)}</span>
                  {tab === "cables" && (
                    <small className="rp-tab-count">{result.cables.length}</small>
                  )}
                  {tab === "checks" && result.issues.length > 0 && (
                    <small className="rp-tab-warn">{result.issues.length}</small>
                  )}
                </button>
              );
            })}
          </div>
        </div>

        <div
          className="rp-view-body"
          id={`rp-panel-${s.tab}`}
          role="tabpanel"
          aria-labelledby={`rp-tab-${s.tab}`}
        >
          {s.tab === "racks" || s.tab === "scene" ? (
            <div className="rp-workspace-split">
              {s.tab === "racks" ? (
                <ElevationsCanvas
                  inputs={inputs}
                  result={result}
                  resolved={resolved}
                  issueTargets={issueTargets}
                  issuesByRack={summary.issuesByRack}
                  setChoice={setChoice}
                />
              ) : (
                <RackSceneView
                  inputs={inputs}
                  result={result}
                  resolved={resolved}
                  issueTargets={issueTargets}
                  viewState={sceneViewState}
                  onViewStateChange={updateSceneViewState}
                  focusRequest={sceneFocusRequest}
                  onFocusHandled={handleSceneFocusConsumed}
                  onSelect={setChoice}
                  onSwitchTo2D={() => s.select("racks")}
                />
              )}
              <Inspector
                inputs={inputs}
                result={result}
                resolved={resolved}
                activeTab={s.tab}
                setChoice={setChoice}
                onLocateIn={locateIn}
                onOpenCablesFor={(rackId, queryText) => {
                  setCableFilters({
                    rack: rackId,
                    kind: "",
                    medium: "",
                    query: queryText ?? "",
                    crossRackOnly: false,
                  });
                  s.select("cables");
                }}
              />
            </div>
          ) : s.tab === "cables" ? (
            <CableTable
              result={result}
              filters={cableFilters}
              setFilters={(patch) => setCableFilters((prev) => ({ ...prev, ...patch }))}
              locateIn={locateIn}
            />
          ) : (
            <Checks inputs={inputs} result={result} summary={summary} locateIn={locateIn} />
          )}
        </div>
      </div>
    </section>
  );
}

export default {
  manifest,
  activity: { label: "机柜规划", icon: "server", Sidebar, Editor, save: saveActivity },
};
