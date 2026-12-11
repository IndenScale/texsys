import React, {
  useId,
  useImperativeHandle,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { t } from "./i18n";
import {
  LAYOUT_DEFINITION_DRAG,
  LAYOUT_OCCURRENCE_DRAG,
  moveTo,
  ownership,
  resolvePoses,
  snap,
  type LayoutDocument,
  type Pose,
} from "./layout-model";
import { Icon } from "./ui";

export const GRID = 0.05;
export const LAYOUT_ROW_DRAG = "application/x-texsys-layout-row";
type Point = [number, number];
type View = { x: number; y: number; scale: number };
type Drag = {
  pointer: number;
  pixel: Point;
  view: View;
  item?: { name: string; pose: Pose };
  moved: boolean;
};
type Info = { label?: string; footprint?: readonly [number, number]; known: boolean };
export type CanvasActions = { center: () => Point; locate: (name: string) => void };
const defaultFootprint = [0.6, 0.6] as const;

export function CanvasButton({
  label,
  icon,
  onClick,
  pressed,
  disabled,
}: {
  label: string;
  icon: string;
  onClick: () => void;
  pressed?: boolean;
  disabled?: boolean;
}) {
  return (
    <button
      type="button"
      className="layout-editor-tool"
      title={label}
      aria-label={label}
      aria-pressed={pressed}
      disabled={disabled}
      onClick={onClick}
    >
      <Icon name={icon} size={16} />
    </button>
  );
}

function fitView(
  poses: Map<string, Pose>,
  info: (name: string) => Info,
  width: number,
  height: number,
): View {
  let minX = Infinity,
    minY = Infinity,
    maxX = -Infinity,
    maxY = -Infinity;
  for (const [name, pose] of poses) {
    const [w, h] = info(name).footprint ?? defaultFootprint;
    const angle = (pose.rotation * Math.PI) / 180;
    for (const [dx, dy] of [
      [0, 0],
      [w, 0],
      [w, h],
      [0, h],
    ]) {
      const x = pose.x + dx * Math.cos(angle) - dy * Math.sin(angle);
      const y = pose.y + dx * Math.sin(angle) + dy * Math.cos(angle);
      minX = Math.min(minX, x);
      maxX = Math.max(maxX, x);
      minY = Math.min(minY, y);
      maxY = Math.max(maxY, y);
    }
  }
  if (!poses.size) {
    minX = minY = 0;
    maxX = 6;
    maxY = 4;
  }
  const scale = Math.max(
    0.01,
    Math.min(
      300,
      Math.max(50, width - 96) / Math.max(1.6, maxX - minX),
      Math.max(50, height - 136) / Math.max(1.6, maxY - minY),
    ),
  );
  return {
    x: (maxX + minX) / 2 - width / scale / 2,
    y: (maxY + minY) / 2 + height / scale / 2,
    scale,
  };
}

function rulerStep(scale: number) {
  const magnitude = 10 ** Math.floor(Math.log10(65 / scale));
  return [1, 2, 5, 10].map((n) => n * magnitude).find((n) => n * scale >= 52) ?? magnitude * 10;
}
function shorten(text: string, width: number) {
  let used = 0,
    index = 0;
  for (const ch of text) {
    used += ch.charCodeAt(0) > 255 ? 11 : 6.5;
    if (used > width) return text.slice(0, Math.max(0, index - 1)) + "…";
    index += ch.length;
  }
  return text;
}

export function LayoutCanvas({
  actions,
  document,
  poses,
  info,
  selected,
  select,
  commitMove,
  keyboard,
  drop,
  snapOn,
  target,
  emptyHint,
}: {
  actions: React.Ref<CanvasActions>;
  document: LayoutDocument;
  poses: Map<string, Pose>;
  info: (name: string) => Info;
  selected: string;
  select: (name: string) => void;
  commitMove: (name: string, x: number, y: number) => void;
  keyboard: (event: React.KeyboardEvent<SVGSVGElement>) => void;
  drop: (transfer: DataTransfer, point: Point) => void;
  snapOn: boolean;
  target?: Point;
  emptyHint: string;
}) {
  const canvas = useRef<HTMLDivElement>(null);
  const svg = useRef<SVGSVGElement>(null);
  const pattern = useId();
  const [size, setSize] = useState({ width: 640, height: 420 });
  const [manualView, setManualView] = useState<View>();
  const drag = useRef<Drag | undefined>(undefined);
  const [preview, setPreview] = useState<{ name: string; point: Point }>();
  const [pointer, setPointer] = useState<Point>();
  const [dropPoint, setDropPoint] = useState<Point>();
  const [panning, setPanning] = useState(false);

  useLayoutEffect(() => {
    const el = canvas.current;
    if (!el) return;
    const resize = () => {
      const width = el.clientWidth || 640,
        height = el.clientHeight || 420;
      setSize((prev) =>
        prev.width === width && prev.height === height ? prev : { width, height },
      );
    };
    resize();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(resize);
    observer.observe(el);
    return () => observer.disconnect();
  }, []);
  const { width, height } = size;
  const fitted = useMemo(() => fitView(poses, info, width, height), [poses, info, width, height]);
  const view = manualView ?? fitted;
  const latestView = useRef(view);
  latestView.current = view;
  function scaleAt(factor: number, px: number, py: number) {
    const base = latestView.current;
    const scale = Math.max(0.01, Math.min(1200, base.scale * factor));
    setManualView({
      scale,
      x: base.x + px / base.scale - px / scale,
      y: base.y - py / base.scale + py / scale,
    });
  }
  useLayoutEffect(() => {
    const el = svg.current;
    if (!el) return;
    const wheel = (event: WheelEvent) => {
      event.preventDefault();
      if (drag.current) return;
      const box = el.getBoundingClientRect();
      scaleAt(Math.exp(-event.deltaY * 0.0015), event.clientX - box.left, event.clientY - box.top);
    };
    el.addEventListener("wheel", wheel, { passive: false });
    return () => el.removeEventListener("wheel", wheel);
  }, []);
  const screen = ([x, y]: Point): Point => [(x - view.x) * view.scale, (view.y - y) * view.scale];
  const world = (clientX: number, clientY: number): Point => {
    const box = svg.current?.getBoundingClientRect();
    return [
      view.x + (clientX - (box?.left ?? 0)) / view.scale,
      view.y - (clientY - (box?.top ?? 0)) / view.scale,
    ];
  };
  const snapPoint = ([x, y]: Point, bypass = false): Point => {
    const step = snapOn && !bypass ? GRID : 0.001;
    return [snap(x, step), snap(y, step)];
  };
  useImperativeHandle(actions, () => ({
    center: () => snapPoint([view.x + width / view.scale / 2, view.y - height / view.scale / 2]),
    locate: (name) => {
      const pose = poses.get(name);
      if (!pose) return;
      const [w, h] = info(name).footprint ?? defaultFootprint;
      const angle = (pose.rotation * Math.PI) / 180;
      const cx = pose.x + (w * Math.cos(angle) - h * Math.sin(angle)) / 2;
      const cy = pose.y + (w * Math.sin(angle) + h * Math.cos(angle)) / 2;
      setManualView({ ...view, x: cx - width / view.scale / 2, y: cy + height / view.scale / 2 });
      svg.current?.focus();
    },
  }));
  // Preview descendants in the same reference frame as the final move.
  const drawingPoses = useMemo(
    () => (preview ? resolvePoses(moveTo(document, preview.name, ...preview.point)) : poses),
    [document, poses, preview],
  );
  const step = rulerStep(view.scale);
  const pitch = step * view.scale;
  const origin = screen([0, 0]);
  const xTicks: { value: number; px: number }[] = [],
    yTicks: { value: number; px: number }[] = [];
  for (let i = 0, n = Math.ceil(view.x / step); i < width / pitch + 1; i++) {
    const value = snap((n + i) * step);
    xTicks.push({ value, px: screen([value, 0])[0] });
  }
  for (let i = 0, n = Math.floor(view.y / step); i < height / pitch + 1; i++) {
    const value = snap((n - i) * step);
    yTicks.push({ value, px: screen([0, value])[1] });
  }
  function begin(event: React.PointerEvent<SVGElement>, name?: string) {
    if (event.button !== 0 || drag.current) return;
    event.stopPropagation();
    svg.current?.focus();
    svg.current?.setPointerCapture?.(event.pointerId);
    const pose = name && poses.get(name);
    if (name) select(name);
    setManualView(view);
    drag.current = {
      pointer: event.pointerId,
      pixel: [event.clientX, event.clientY],
      view,
      moved: false,
      item: name && pose ? { name, pose } : undefined,
    };
  }
  function finalPoint(session: Drag, clientX: number, clientY: number, alt: boolean): Point {
    const pose = session.item!.pose;
    return snapPoint(
      [
        pose.x + (clientX - session.pixel[0]) / session.view.scale,
        pose.y - (clientY - session.pixel[1]) / session.view.scale,
      ],
      alt,
    );
  }
  function cancelDrag() {
    const session = drag.current;
    drag.current = undefined;
    setPreview(undefined);
    setPanning(false);
    if (session && svg.current?.hasPointerCapture?.(session.pointer))
      svg.current.releasePointerCapture(session.pointer);
  }
  const handles = (data: DataTransfer) =>
    [LAYOUT_OCCURRENCE_DRAG, LAYOUT_DEFINITION_DRAG, LAYOUT_ROW_DRAG].some((kind) =>
      data.types.includes(kind),
    );
  const marker = preview?.point ?? dropPoint ?? target;
  const at = marker && screen(marker);
  const readout = marker ?? pointer;
  return (
    <div
      className={"layout-editor-canvas" + (dropPoint ? " accepting" : "")}
      ref={canvas}
      onDragOver={(event) => {
        if (!handles(event.dataTransfer)) return;
        event.preventDefault();
        event.stopPropagation();
        event.dataTransfer.dropEffect = "copy";
        setDropPoint(snapPoint(world(event.clientX, event.clientY), event.altKey));
      }}
      onDragLeave={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget as Node | null))
          setDropPoint(undefined);
      }}
      onDrop={(event) => {
        if (!handles(event.dataTransfer)) return;
        event.preventDefault();
        event.stopPropagation();
        setManualView(view);
        setDropPoint(undefined);
        drop(event.dataTransfer, snapPoint(world(event.clientX, event.clientY), event.altKey));
      }}
    >
      <svg
        ref={svg}
        className={"layout-editor-svg" + (panning ? " panning" : "")}
        width={width}
        height={height}
        tabIndex={0}
        role="application"
        aria-label={t("布局平面")}
        aria-description={t("拖动摆放，方向键微调，按住 Alt 关闭 {0} m 吸附", { 0: GRID })}
        onPointerDown={(event) => begin(event)}
        onPointerMove={(event) => {
          const session = drag.current;
          if (!session) {
            setPointer(world(event.clientX, event.clientY));
            return;
          }
          if (event.pointerId !== session.pointer) return;
          const dx = event.clientX - session.pixel[0],
            dy = event.clientY - session.pixel[1];
          if (!session.moved && Math.hypot(dx, dy) < 3) return;
          session.moved = true;
          if (session.item)
            setPreview({
              name: session.item.name,
              point: finalPoint(session, event.clientX, event.clientY, event.altKey),
            });
          else {
            setPanning(true);
            setManualView({
              ...session.view,
              x: session.view.x - dx / session.view.scale,
              y: session.view.y + dy / session.view.scale,
            });
          }
        }}
        onPointerLeave={() => setPointer(undefined)}
        onPointerUp={(event) => {
          const session = drag.current;
          if (!session || session.pointer !== event.pointerId) return;
          if (session.item && session.moved) {
            const [x, y] = finalPoint(session, event.clientX, event.clientY, event.altKey);
            if (x !== session.item.pose.x || y !== session.item.pose.y)
              commitMove(session.item.name, x, y);
          }
          if (!session.item && !session.moved) select("");
          cancelDrag();
        }}
        onLostPointerCapture={cancelDrag}
        onPointerCancel={cancelDrag}
        onKeyDown={(event) => {
          if (event.key === "Escape" && drag.current) {
            event.preventDefault();
            cancelDrag();
            return;
          }
          keyboard(event);
        }}
      >
        <defs>
          <pattern
            id={pattern}
            patternUnits="userSpaceOnUse"
            x={origin[0] % pitch}
            y={origin[1] % pitch}
            width={pitch}
            height={pitch}
          >
            <path className="layout-major-grid" d={`M 0 ${pitch} V 0 H ${pitch}`} />
            {[1, 2, 3].flatMap((i) =>
              [1, 2, 3].map((j) => (
                <circle
                  key={i + "-" + j}
                  className="layout-grid-point"
                  r={0.9}
                  cx={(pitch * i) / 4}
                  cy={(pitch * j) / 4}
                />
              )),
            )}
          </pattern>
        </defs>
        <rect width={width} height={height} fill={`url(#${pattern})`} />
        <path
          className="layout-main-axes"
          d={`M ${origin[0]} 0 V ${height} M 0 ${origin[1]} H ${width}`}
        />
        {[...drawingPoses]
          .sort(([a], [b]) => Number(a === selected) - Number(b === selected))
          .map(([name, pose]) => {
            const details = info(name),
              placement = document.placements[name];
            const [w, h] = details.footprint ?? defaultFootprint;
            const [sx, sy] = screen([pose.x, pose.y]);
            const fw = w * view.scale,
              fh = h * view.scale;
            const showDetails = fw > 82 && fh > 48;
            const dimensionText = details.footprint
              ? t("{0} × {1} 米", { 0: w, 1: h })
              : t("尺寸待定");
            const labelWidth = Math.max(0, fw - 15);
            const label = shorten(name, labelWidth);
            return (
              <g
                key={name}
                className={[
                  "layout-editor-item",
                  ownership(placement),
                  placement.state,
                  name === selected ? "selected" : "",
                  details.footprint ? "" : "nominal",
                ].join(" ")}
                transform={`translate(${sx} ${sy}) rotate(${-pose.rotation})`}
                onPointerDown={(event) => begin(event, name)}
                data-instance={name}
              >
                <title>
                  {[name, details.label, details.footprint ? w + " × " + h + " m" : t("尺寸待定")]
                    .filter(Boolean)
                    .join(" · ")}
                </title>
                <rect className="layout-footprint" x={0} y={-fh} width={fw} height={fh} rx={1} />
                {fw > 18 && fh > 18 && (
                  <path className="layout-footprint-edge" d={`M 4 ${-fh + 4} V -4`} />
                )}
                {fw > 26 && fh > 15 && (
                  <text x={8} y={-fh / 2 - (showDetails ? 8 : 0)} dominantBaseline="central">
                    {label}
                  </text>
                )}
                {showDetails && details.label && (
                  <text
                    className="layout-item-detail"
                    x={8}
                    y={-fh / 2 + 8}
                    dominantBaseline="central"
                  >
                    {shorten(details.label, labelWidth)}
                  </text>
                )}
                {showDetails && fh > 70 && (
                  <text className="layout-item-dimensions" x={8} y={-8}>
                    {shorten(dimensionText, labelWidth)}
                  </text>
                )}
                <circle className="layout-anchor" r={2.8} />
                {name === selected &&
                  [
                    [fw, -fh],
                    [0, -fh],
                    [fw, 0],
                  ].map(([x, y], i) => (
                    <rect
                      key={i}
                      x={x - 2.4}
                      y={y - 2.4}
                      width={4.8}
                      height={4.8}
                      className="layout-corner"
                    />
                  ))}
              </g>
            );
          })}
        {at && (
          <g className="layout-target">
            <path d={`M 0 ${at[1]} H ${width} M ${at[0]} 0 V ${height}`} />
            <circle cx={at[0]} cy={at[1]} r={5} />
          </g>
        )}
        <g className="layout-rulers" aria-hidden="true">
          <rect width={width} height={21} />
          <rect width={32} height={height} />
          {xTicks
            .filter((tick) => tick.px > 39)
            .map(({ value, px }) => (
              <g key={value}>
                <path d={`M ${px} 17 v 4`} />
                <text x={px + 3} y={13}>
                  {value}
                </text>
              </g>
            ))}
          {yTicks
            .filter((tick) => tick.px > 32 && tick.px < height - 6)
            .map(({ value, px }) => (
              <g key={value}>
                <path d={`M 27 ${px} h 5`} />
                <text x={23} y={px + 3} textAnchor="end">
                  {value}
                </text>
              </g>
            ))}
          <text x={12} y={14}>
            {document.frame.units}
          </text>
        </g>
      </svg>
      {!drawingPoses.size && !dropPoint && !target && (
        <div className="layout-empty-plan">
          <Icon name="layers" size={24} />
          <p>{emptyHint}</p>
        </div>
      )}
      <div className="layout-view-tools">
        <CanvasButton
          label={t("缩小图纸")}
          icon="minus"
          onClick={() => scaleAt(1 / 1.25, width / 2, height / 2)}
        />
        <CanvasButton
          label={t("放大图纸")}
          icon="plus"
          onClick={() => scaleAt(1.25, width / 2, height / 2)}
        />
        <CanvasButton label={t("适合窗口")} icon="fit" onClick={() => setManualView(fitted)} />
      </div>
      {readout && (
        <output className="layout-coordinate-readout">
          {t("坐标 X {0}　Y {1} m", { 0: readout[0].toFixed(2), 1: readout[1].toFixed(2) })}
        </output>
      )}
    </div>
  );
}
