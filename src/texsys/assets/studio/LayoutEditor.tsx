import React, { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { resolveDesign, type DesignIndex, type DesignSelection } from "./DesignNavigation";
import { t, useLocale } from "./i18n";
import {
  LAYOUT_OCCURRENCE_DRAG,
  detach,
  moveTo,
  ownership,
  parseLayout,
  placeAt,
  removePlacement,
  resolvePoses,
  serializeLayout,
  snap,
  updatePlacement,
  type Freedom,
  type LayoutDocument,
  type LayoutState,
  type Placement,
  type Pose,
} from "./layout-model";
import { Empty, Icon } from "./ui";
import "./layout-editor.css";

const DEFAULT_SIZE = 0.6;
const GRID = 0.05;
type View = { scale: number; x: number; y: number };
type Drag =
  | { kind: "item"; name: string; start: [number, number]; pose: Pose; moved: boolean }
  | { kind: "pan"; start: [number, number]; view: View; moved: boolean };

const stateLabels: Record<LayoutState, string> = {
  fixed: "固定",
  partial: "部分定位",
  unplaced: "未放置",
};
const ownershipLabels = { manual: "手工", generated: "生成", detached: "已脱离" } as const;
const freedoms: Freedom[] = ["x", "y", "z", "rotation"];

function NumberField({
  label,
  value,
  step,
  disabled,
  onCommit,
}: {
  label: string;
  value: number;
  step: number;
  disabled?: boolean;
  onCommit: (value: number) => void;
}) {
  const [text, setText] = useState(String(value));
  useEffect(() => setText(String(value)), [value]);
  const commit = () => {
    const parsed = Number(text);
    if (text.trim() !== "" && Number.isFinite(parsed) && parsed !== value) onCommit(parsed);
    else setText(String(value));
  };
  return (
    <label className="layout-editor-field">
      <span>{label}</span>
      <input
        type="number"
        step={step}
        value={text}
        disabled={disabled}
        onChange={(event) => setText(event.target.value)}
        onBlur={commit}
        onKeyDown={(event) => {
          if (event.key === "Enter") commit();
          if (event.key === "Escape") setText(String(value));
        }}
      />
    </label>
  );
}

export function LayoutEditor({
  path,
  value,
  onChange,
  onFocus,
  index,
  openDesign,
  openSource,
}: {
  path: string;
  value: string;
  onChange: (content: string) => void;
  onFocus?: () => void;
  index?: DesignIndex;
  openDesign?: (selection: DesignSelection) => void;
  openSource?: () => void;
}) {
  useLocale();
  const parsed = useMemo(() => parseLayout(value), [value]);
  const document = parsed.document;
  const surface = useRef<HTMLDivElement>(null);
  const svg = useRef<SVGSVGElement>(null);
  const [size, setSize] = useState({ width: 640, height: 420 });
  const [view, setView] = useState<View>();
  const [selected, setSelected] = useState("");
  const [drag, setDrag] = useState<Drag>();
  const [preview, setPreview] = useState<{ name: string; x: number; y: number }>();
  const [message, setMessage] = useState("");

  const componentKey = useMemo(() => {
    if (!document) return "";
    const listed = index?.layouts?.find((item) => item.file === path)?.component;
    if (listed) return listed;
    const root = index?.root ?? "";
    const prefix = root.includes("/")
      ? root.slice(0, root.lastIndexOf("/", root.indexOf("#")))
      : "";
    return (prefix ? prefix + "/" : "") + document.component;
  }, [document, index, path]);
  const owner = index?.definitions[componentKey];
  const instanceNames = owner?.instances.map((item) => item.name) ?? [];
  const names = [...new Set([...instanceNames, ...Object.keys(document?.placements ?? {})])].sort(
    (left, right) => left.localeCompare(right, undefined, { numeric: true }),
  );
  const info = (name: string) => {
    const instance = owner?.instances.find((item) => item.name === name);
    const definition = instance?.definition ? index?.definitions[instance.definition] : undefined;
    const envelope = definition?.envelope_m;
    return {
      known: !!instance || !owner,
      label: definition?.module_package?.name ?? definition?.name ?? instance?.type,
      footprint: envelope ? ([envelope[0], envelope[1]] as const) : undefined,
    };
  };
  const poses = useMemo(
    () => (document ? resolvePoses(document) : new Map<string, Pose>()),
    [document],
  );
  const poseOf = (name: string) => {
    const pose = poses.get(name);
    if (!pose || preview?.name !== name) return pose;
    return { ...pose, x: preview.x, y: preview.y };
  };

  useLayoutEffect(() => {
    const element = surface.current;
    if (!element) return;
    const measure = () => {
      const width = element.clientWidth || 640;
      const height = element.clientHeight || 420;
      setSize((previous) =>
        previous.width === width && previous.height === height ? previous : { width, height },
      );
    };
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, [document !== undefined]);

  const corners = (name: string, pose: Pose) => {
    const [dx, dy] = info(name).footprint ?? [DEFAULT_SIZE, DEFAULT_SIZE];
    const angle = (pose.rotation * Math.PI) / 180;
    return [
      [0, 0],
      [dx, 0],
      [dx, dy],
      [0, dy],
    ].map(([x, y]) => [
      pose.x + x * Math.cos(angle) - y * Math.sin(angle),
      pose.y + x * Math.sin(angle) + y * Math.cos(angle),
    ]);
  };
  const fit = () => {
    const points: number[][] = [[0, 0]];
    for (const [name, pose] of poses) points.push(...corners(name, pose));
    const xs = points.map(([x]) => x),
      ys = points.map(([, y]) => y);
    const minX = Math.min(...xs) - 1,
      maxX = Math.max(...xs) + 1,
      minY = Math.min(...ys) - 1,
      maxY = Math.max(...ys) + 1;
    const scale = Math.max(
      4,
      Math.min(400, Math.min(size.width / (maxX - minX), size.height / (maxY - minY))),
    );
    setView({
      scale,
      x: (minX + maxX) / 2 - size.width / scale / 2,
      y: (minY + maxY) / 2 + size.height / scale / 2,
    });
  };
  useEffect(() => {
    if (!view && document) fit();
  });

  useEffect(() => {
    const element = svg.current;
    if (!element) return;
    const wheel = (event: WheelEvent) => {
      event.preventDefault();
      setView((current) => {
        if (!current) return current;
        const rect = element.getBoundingClientRect();
        const px = event.clientX - rect.left,
          py = event.clientY - rect.top;
        const worldX = current.x + px / current.scale,
          worldY = current.y - py / current.scale;
        const scale = Math.max(4, Math.min(800, current.scale * Math.exp(-event.deltaY * 0.0015)));
        return { scale, x: worldX - px / scale, y: worldY + py / scale };
      });
    };
    element.addEventListener("wheel", wheel, { passive: false });
    return () => element.removeEventListener("wheel", wheel);
  }, [document !== undefined]);

  if (!document)
    return (
      <Empty
        title={t("无法以布局编辑器显示此文件")}
        action={
          openSource ? (
            <button type="button" className="core-design-source" onClick={openSource}>
              {t("使用文本编辑器")}
            </button>
          ) : undefined
        }
      >
        {t("布局源需要有效的 JSON 和 schema_version 1 的字段。")}
      </Empty>
    );

  const current = view ?? { scale: 40, x: -1, y: size.height / 40 - 1 };
  const toScreen = (x: number, y: number) =>
    [(x - current.x) * current.scale, (current.y - y) * current.scale] as const;
  const toWorld = (clientX: number, clientY: number) => {
    const rect = svg.current?.getBoundingClientRect();
    const px = clientX - (rect?.left ?? 0),
      py = clientY - (rect?.top ?? 0);
    return [current.x + px / current.scale, current.y - py / current.scale] as [number, number];
  };
  const commit = (next: LayoutDocument) => {
    const text = serializeLayout(next);
    if (text !== value) onChange(text);
  };
  const record = selected ? document.placements[selected] : undefined;
  const selectedPose = selected ? poseOf(selected) : undefined;
  const nudge = (dx: number, dy: number) => {
    if (!selected || !selectedPose) return;
    commit(moveTo(document, selected, selectedPose.x + dx, selectedPose.y + dy));
  };
  const viewCenter = () =>
    [
      current.x + size.width / current.scale / 2,
      current.y - size.height / current.scale / 2,
    ] as const;
  const placeName = (name: string, x: number, y: number) => {
    commit(placeAt(document, name, x, y));
    setSelected(name);
    setMessage("");
  };

  const gridStep = current.scale >= 60 ? 0.5 : current.scale >= 15 ? 1 : 5;
  const visible = {
    minX: current.x,
    maxX: current.x + size.width / current.scale,
    minY: current.y - size.height / current.scale,
    maxY: current.y,
  };
  const lines: React.ReactNode[] = [];
  for (
    let x = Math.ceil(visible.minX / gridStep) * gridStep;
    x <= visible.maxX && lines.length < 400;
    x += gridStep
  ) {
    const [sx] = toScreen(x, 0);
    lines.push(
      <line
        key={"x" + x.toFixed(3)}
        x1={sx}
        x2={sx}
        y1={0}
        y2={size.height}
        className={Math.abs(x) < 1e-9 ? "axis" : undefined}
      />,
    );
  }
  for (
    let y = Math.ceil(visible.minY / gridStep) * gridStep;
    y <= visible.maxY && lines.length < 800;
    y += gridStep
  ) {
    const [, sy] = toScreen(0, y);
    lines.push(
      <line
        key={"y" + y.toFixed(3)}
        x1={0}
        x2={size.width}
        y1={sy}
        y2={sy}
        className={Math.abs(y) < 1e-9 ? "axis" : undefined}
      />,
    );
  }

  const placed = names.filter((name) => poses.has(name));
  const unplaced = names.filter((name) => !poses.has(name));
  const occurrenceOf = (name: string) =>
    index && componentKey === index.root ? { occurrence: [name] } : undefined;

  const rows = (items: string[]) =>
    items.map((name) => {
      const placement = document.placements[name];
      const kind = placement ? ownership(placement) : undefined;
      const details = info(name);
      return (
        <li key={name}>
          <button
            type="button"
            className={`layout-editor-row${selected === name ? " selected" : ""}`}
            aria-pressed={selected === name}
            onClick={() => setSelected(name)}
          >
            <span className="layout-editor-row-name">{name}</span>
            {details.label && <span className="layout-editor-row-detail">{details.label}</span>}
            {!details.known && <span className="layout-editor-badge bad">{t("未知实例")}</span>}
            {kind && kind !== "manual" && (
              <span className={`layout-editor-badge ${kind}`}>{t(ownershipLabels[kind])}</span>
            )}
          </button>
          {!poses.has(name) && details.known && (
            <button
              type="button"
              className="layout-editor-row-action"
              title={t("放置到视图中心")}
              onClick={() => placeName(name, ...viewCenter())}
            >
              {t("放置")}
            </button>
          )}
        </li>
      );
    });

  const change = (update: Partial<Placement>) => {
    if (!selected) return;
    commit(updatePlacement(document, selected, update));
  };

  return (
    <section className="layout-editor" aria-label={t("布局编辑器")} onFocus={onFocus}>
      <div className="layout-editor-toolbar">
        <span className="layout-editor-frame" title={document.component}>
          {t("参考坐标系 {0} · {1}", { 0: document.frame.reference, 1: document.component })}
        </span>
        <span className="layout-editor-hint">
          {t("拖动摆放，方向键微调，按住 Alt 关闭 {0} m 吸附", { 0: GRID })}
        </span>
        <button type="button" className="core-design-source" onClick={fit}>
          <Icon name="fit" size={14} /> {t("适合窗口")}
        </button>
      </div>
      <div className="layout-editor-body">
        <div
          className="layout-editor-canvas"
          ref={surface}
          onDragOver={(event) => {
            if (!event.dataTransfer.types.includes(LAYOUT_OCCURRENCE_DRAG)) return;
            event.preventDefault();
            event.dataTransfer.dropEffect = "copy";
          }}
          onDrop={(event) => {
            const occurrence = event.dataTransfer.getData(LAYOUT_OCCURRENCE_DRAG);
            if (!occurrence) return;
            event.preventDefault();
            const parts = occurrence.split(".");
            const parent =
              parts.length === 1
                ? index?.root
                : index && resolveDesign(index, { occurrence: parts.slice(0, -1) })?.key;
            const name = parts.at(-1) ?? "";
            if (parent !== componentKey || !instanceNames.includes(name)) {
              setMessage(t("只能放置 {0} 的直接实例。", { 0: owner?.name ?? document.component }));
              return;
            }
            placeName(name, ...toWorld(event.clientX, event.clientY));
          }}
        >
          <svg
            ref={svg}
            className="layout-editor-svg"
            width={size.width}
            height={size.height}
            tabIndex={0}
            role="application"
            aria-label={t("布局平面")}
            onPointerDown={(event) => {
              if (event.button !== 0) return;
              event.currentTarget.setPointerCapture?.(event.pointerId);
              setDrag({
                kind: "pan",
                start: [event.clientX, event.clientY],
                view: current,
                moved: false,
              });
            }}
            onPointerMove={(event) => {
              if (!drag) return;
              if (drag.kind === "pan") {
                const dx = event.clientX - drag.start[0],
                  dy = event.clientY - drag.start[1];
                if (!drag.moved && Math.hypot(dx, dy) < 3) return;
                setDrag({ ...drag, moved: true });
                setView({
                  ...drag.view,
                  x: drag.view.x - dx / drag.view.scale,
                  y: drag.view.y + dy / drag.view.scale,
                });
                return;
              }
              const [wx, wy] = toWorld(event.clientX, event.clientY);
              const step = event.altKey ? 0.001 : GRID;
              const x = snap(drag.pose.x + wx - drag.start[0], step);
              const y = snap(drag.pose.y + wy - drag.start[1], step);
              if (!drag.moved && x === drag.pose.x && y === drag.pose.y) return;
              setDrag({ ...drag, moved: true });
              setPreview({ name: drag.name, x, y });
            }}
            onPointerUp={() => {
              if (drag?.kind === "item" && drag.moved && preview) {
                commit(moveTo(document, drag.name, preview.x, preview.y));
                if (document.placements[drag.name]?.origin)
                  setMessage(t("{0} 已脱离生成器，此后由手工维护。", { 0: drag.name }));
              }
              if (drag?.kind === "pan" && !drag.moved) setSelected("");
              setDrag(undefined);
              setPreview(undefined);
            }}
            onKeyDown={(event) => {
              const step = event.shiftKey ? 1 : 0.1;
              const moves: Record<string, [number, number]> = {
                ArrowLeft: [-step, 0],
                ArrowRight: [step, 0],
                ArrowUp: [0, step],
                ArrowDown: [0, -step],
              };
              if (moves[event.key] && selected) {
                event.preventDefault();
                nudge(...moves[event.key]);
              } else if ((event.key === "Delete" || event.key === "Backspace") && record) {
                event.preventDefault();
                change({ state: "unplaced" });
              } else if (event.key === "Escape") setSelected("");
            }}
          >
            <g className="layout-editor-grid">{lines}</g>
            {placed.map((name) => {
              const pose = poseOf(name);
              if (!pose) return null;
              const placement = document.placements[name];
              const [dx, dy] = info(name).footprint ?? [DEFAULT_SIZE, DEFAULT_SIZE];
              const [sx, sy] = toScreen(pose.x, pose.y);
              const width = dx * current.scale,
                height = dy * current.scale;
              const label = info(name).label;
              return (
                <g
                  key={name}
                  className={[
                    "layout-editor-item",
                    ownership(placement),
                    placement.state,
                    selected === name ? "selected" : "",
                    info(name).footprint ? "" : "nominal",
                  ].join(" ")}
                  transform={`translate(${sx} ${sy}) rotate(${-pose.rotation})`}
                  onPointerDown={(event) => {
                    if (event.button !== 0) return;
                    event.stopPropagation();
                    svg.current?.setPointerCapture?.(event.pointerId);
                    svg.current?.focus();
                    setSelected(name);
                    setDrag({
                      kind: "item",
                      name,
                      start: toWorld(event.clientX, event.clientY),
                      pose,
                      moved: false,
                    });
                  }}
                >
                  <title>{label ? `${name} · ${label}` : name}</title>
                  <rect x={0} y={-height} width={width} height={height} />
                  <circle r={2.5} />
                  {width > 28 && (
                    <text x={4} y={-height + 13}>
                      {name}
                    </text>
                  )}
                </g>
              );
            })}
          </svg>
          {message && (
            <p className="layout-editor-message" role="status">
              {message}
            </p>
          )}
        </div>
        <aside className="layout-editor-inspector" aria-label={t("布局实例")}>
          <h3>{t("已放置 · {0}", { 0: placed.length })}</h3>
          <ul>{rows(placed)}</ul>
          <h3>{t("未放置 · {0}", { 0: unplaced.length })}</h3>
          {unplaced.length ? (
            <ul>{rows(unplaced)}</ul>
          ) : (
            <p className="layout-editor-note">{t("全部实例均已放置。")}</p>
          )}
          {selected && (
            <div className="layout-editor-details">
              <h3>{selected}</h3>
              {info(selected).label && <p className="layout-editor-note">{info(selected).label}</p>}
              {record ? (
                <>
                  <label className="layout-editor-field">
                    <span>{t("定位状态")}</span>
                    <select
                      value={record.state}
                      onChange={(event) => change({ state: event.target.value as LayoutState })}
                    >
                      {(Object.keys(stateLabels) as LayoutState[]).map((state) => (
                        <option key={state} value={state}>
                          {t(stateLabels[state])}
                        </option>
                      ))}
                    </select>
                  </label>
                  {record.state !== "unplaced" && record.position && (
                    <>
                      <div className="layout-editor-grid-fields">
                        {(["X", "Y", "Z"] as const).map((axis, axisIndex) => (
                          <NumberField
                            key={axis}
                            label={t("{0} 坐标 (m)", { 0: axis })}
                            step={GRID}
                            value={record.position![axisIndex]}
                            onCommit={(next) => {
                              const position = [...record.position!] as [number, number, number];
                              position[axisIndex] = snap(next);
                              change({ position });
                            }}
                          />
                        ))}
                        <NumberField
                          label={t("旋转 (°)")}
                          step={15}
                          value={record.rotation_deg ?? 0}
                          onCommit={(rotation) => change({ rotation_deg: rotation })}
                        />
                      </div>
                      {record.relative_to && (
                        <p className="layout-editor-note">
                          {t("坐标相对于 {0}。", { 0: record.relative_to })}
                        </p>
                      )}
                      {record.state === "partial" && (
                        <fieldset className="layout-editor-free">
                          <legend>{t("开放自由度")}</legend>
                          {freedoms.map((freedom) => (
                            <label key={freedom}>
                              <input
                                type="checkbox"
                                checked={record.free?.includes(freedom) ?? false}
                                onChange={(event) => {
                                  const free = new Set(record.free ?? []);
                                  if (event.target.checked) free.add(freedom);
                                  else free.delete(freedom);
                                  if (free.size)
                                    change({
                                      free: freedoms.filter((item) => free.has(item)),
                                    });
                                }}
                              />
                              {freedom === "rotation" ? t("旋转") : freedom.toUpperCase()}
                            </label>
                          ))}
                        </fieldset>
                      )}
                    </>
                  )}
                  <p className="layout-editor-note">
                    {record.origin
                      ? t("由 {0} 生成。修改会同时脱离生成器。", { 0: record.origin.generator })
                      : record.detached_from
                        ? t("已脱离 {0}，生成器不再改写此记录。", {
                            0: record.detached_from.generator,
                          })
                        : t("手工记录，生成器不会改写。")}
                  </p>
                  <div className="layout-editor-actions">
                    {record.origin && (
                      <button
                        type="button"
                        className="core-design-source"
                        onClick={() => commit(detach(document, selected))}
                      >
                        {t("脱离生成器")}
                      </button>
                    )}
                    {record.state !== "unplaced" && (
                      <button
                        type="button"
                        className="core-design-source"
                        onClick={() => change({ state: "unplaced" })}
                      >
                        {t("设为未放置")}
                      </button>
                    )}
                    {!record.origin && (
                      <button
                        type="button"
                        className="core-design-source"
                        onClick={() => {
                          commit(removePlacement(document, selected));
                          if (!info(selected).known) setSelected("");
                        }}
                      >
                        {t("删除记录")}
                      </button>
                    )}
                    {openDesign && occurrenceOf(selected) && (
                      <button
                        type="button"
                        className="core-design-source"
                        onClick={() => openDesign(occurrenceOf(selected)!)}
                      >
                        {t("打开实例")}
                      </button>
                    )}
                  </div>
                </>
              ) : (
                <p className="layout-editor-note">{t("此布局尚无该实例的记录。")}</p>
              )}
            </div>
          )}
        </aside>
      </div>
    </section>
  );
}
