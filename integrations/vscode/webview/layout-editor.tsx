import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import {
  moveTo,
  ownership,
  parseLayout,
  resolvePoses,
  serializeLayout,
  updatePlacement,
  type LayoutDocument,
  type Pose,
} from "../../../src/texsys/assets/studio/layout-model";
import {
  VIEW_BRIDGE_PROTOCOL,
  ViewBridgeEndpoint,
  type ViewTransport,
} from "../../../src/texsys/assets/studio/view-bridge";
import "./artifact-viewer.css";

declare function acquireVsCodeApi(): {
  postMessage(message: unknown): void;
  getState(): unknown;
  setState(state: unknown): void;
};

type LayoutInitPayload = {
  fileName: string;
  relPath: string;
  text: string;
};

function createWebviewTransport(): ViewTransport {
  const api = acquireVsCodeApi();
  return {
    postMessage(message) {
      api.postMessage(message);
    },
    onMessage(handler) {
      const listener = (event: MessageEvent) => handler(event.data);
      window.addEventListener("message", listener);
      return () => window.removeEventListener("message", listener);
    },
  };
}

function LayoutEditorWebview() {
  const bridgeRef = useRef<ViewBridgeEndpoint | null>(null);
  const svgRef = useRef<SVGSVGElement | null>(null);
  const [relPath, setRelPath] = useState("");
  const [rawText, setRawText] = useState<string | null>(null);
  const [selected, setSelected] = useState<string>("");
  const [dragState, setDragState] = useState<{
    name: string;
    startClientX: number;
    startClientY: number;
    origX: number;
    origY: number;
  } | null>(null);

  useEffect(() => {
    const bridge = new ViewBridgeEndpoint(createWebviewTransport());
    bridgeRef.current = bridge;
    const unsub = bridge.onNotification("document.changed", (params) => {
      if (typeof params.text === "string") setRawText(params.text);
    });
    void bridge
      .request<LayoutInitPayload>("layout.init", { protocolVersion: VIEW_BRIDGE_PROTOCOL })
      .then((res) => {
        setRelPath(res.relPath || res.fileName);
        setRawText(res.text);
      });
    return () => {
      unsub();
      bridge.dispose();
      bridgeRef.current = null;
    };
  }, []);

  const parsed = useMemo(() => (rawText === null ? null : parseLayout(rawText)), [rawText]);
  const doc: LayoutDocument | undefined = parsed?.document;
  const poses = useMemo(() => (doc ? resolvePoses(doc) : new Map<string, Pose>()), [doc]);

  const commitDocument = useCallback((next: LayoutDocument) => {
    const serialized = serializeLayout(next);
    setRawText(serialized);
    bridgeRef.current?.notify("layout.applyEdit", { text: serialized });
  }, []);

  const bounds = useMemo(() => {
    let minX = Infinity;
    let minY = Infinity;
    let maxX = -Infinity;
    let maxY = -Infinity;
    for (const pose of poses.values()) {
      minX = Math.min(minX, pose.x - 1);
      minY = Math.min(minY, pose.y - 1);
      maxX = Math.max(maxX, pose.x + 1);
      maxY = Math.max(maxY, pose.y + 1);
    }
    if (!Number.isFinite(minX)) return { minX: -5, minY: -5, width: 10, height: 10 };
    const pad = Math.max(2, (maxX - minX) * 0.15, (maxY - minY) * 0.15);
    return {
      minX: minX - pad,
      minY: minY - pad,
      width: Math.max(4, maxX - minX + pad * 2),
      height: Math.max(4, maxY - minY + pad * 2),
    };
  }, [poses]);

  const onPointerMove = useCallback(
    (event: React.PointerEvent<SVGSVGElement>) => {
      if (!dragState || !doc || !svgRef.current) return;
      const rect = svgRef.current.getBoundingClientRect();
      if (!rect.width || !rect.height) return;
      const scaleX = bounds.width / rect.width;
      const scaleY = bounds.height / rect.height;
      const dx = (event.clientX - dragState.startClientX) * scaleX;
      const dy = -(event.clientY - dragState.startClientY) * scaleY;
      const nextX = Math.round((dragState.origX + dx) * 100) / 100;
      const nextY = Math.round((dragState.origY + dy) * 100) / 100;
      const next = moveTo(doc, dragState.name, nextX, nextY);
      commitDocument(next);
    },
    [bounds.height, bounds.width, commitDocument, doc, dragState],
  );

  const onPointerUp = useCallback(() => {
    setDragState(null);
  }, []);

  const nudgeSelected = useCallback(
    (dx: number, dy: number) => {
      if (!doc || !selected) return;
      const pose = poses.get(selected);
      if (!pose) return;
      commitDocument(
        moveTo(
          doc,
          selected,
          Math.round((pose.x + dx) * 100) / 100,
          Math.round((pose.y + dy) * 100) / 100,
        ),
      );
    },
    [commitDocument, doc, poses, selected],
  );

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (!selected || !doc) return;
      if ((event.target as HTMLElement | null)?.tagName === "INPUT") return;
      const step = event.shiftKey ? 1.0 : 0.25;
      if (event.key === "ArrowLeft") {
        event.preventDefault();
        nudgeSelected(-step, 0);
      } else if (event.key === "ArrowRight") {
        event.preventDefault();
        nudgeSelected(step, 0);
      } else if (event.key === "ArrowUp") {
        event.preventDefault();
        nudgeSelected(0, step);
      } else if (event.key === "ArrowDown") {
        event.preventDefault();
        nudgeSelected(0, -step);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [doc, nudgeSelected, selected]);

  if (rawText === null) {
    return (
      <div className="tv-shell">
        <div className="tv-state">Loading Authoritative Layout Editor…</div>
      </div>
    );
  }

  if (!doc) {
    return (
      <div className="tv-shell">
        <div className="tv-toolbar">
          <span className="tv-title">{relPath}</span>
          <button
            type="button"
            className="tv-btn"
            onClick={() => bridgeRef.current?.notify("view.openSource", {})}
          >
            Open Source
          </button>
        </div>
        <div className="tv-state">
          <strong>Invalid `.placement.json` layout source</strong>
          <code>{parsed?.error ?? "Unable to parse layout document"}</code>
        </div>
      </div>
    );
  }

  const placementNames = Object.keys(doc.placements).sort();
  const activePlacement = selected ? doc.placements[selected] : undefined;
  const activePose = selected ? poses.get(selected) : undefined;
  const activeOwner = activePlacement ? ownership(activePlacement) : undefined;

  return (
    <div className="tv-shell">
      <div className="tv-toolbar">
        <div className="tv-toolbar-group">
          <span className="tv-title">{relPath}</span>
          <span className="tv-meta">
            component={doc.component} · {placementNames.length} placement(s) · units=
            {doc.frame.units}
          </span>
        </div>
        <div className="tv-toolbar-group">
          <span className="tv-meta">
            Drag or use Arrow keys (Shift = 1m) · edits write directly to TextDocument
          </span>
          <button
            type="button"
            className="tv-btn"
            onClick={() => bridgeRef.current?.notify("view.openSource", {})}
          >
            Open JSON Source
          </button>
        </div>
      </div>

      <div className="tv-main">
        <div className="tv-canvas-wrap" style={{ background: "#f8fafc" }}>
          <svg
            ref={svgRef}
            className="tv-canvas"
            viewBox={`${bounds.minX} ${-(bounds.minY + bounds.height)} ${bounds.width} ${bounds.height}`}
            onPointerMove={onPointerMove}
            onPointerUp={onPointerUp}
            onPointerLeave={onPointerUp}
          >
            {/* Origin axes */}
            <line
              x1={bounds.minX}
              y1={0}
              x2={bounds.minX + bounds.width}
              y2={0}
              stroke="#cbd5e1"
              strokeWidth={bounds.width * 0.002}
            />
            <line
              x1={0}
              y1={-(bounds.minY + bounds.height)}
              x2={0}
              y2={-bounds.minY}
              stroke="#cbd5e1"
              strokeWidth={bounds.width * 0.002}
            />

            {placementNames.map((name) => {
              const pose = poses.get(name);
              const pl = doc.placements[name];
              if (!pose || !pl) return null;
              const own = ownership(pl);
              const isSelected = name === selected;
              const fill =
                own === "detached" ? "#fef3c7" : own === "generated" ? "#e0f2fe" : "#dcfce7";
              const stroke = isSelected
                ? "#0f766e"
                : own === "detached"
                  ? "#d97706"
                  : own === "generated"
                    ? "#0284c7"
                    : "#15803d";
              const boxSize = Math.max(0.55, bounds.width * 0.032);
              const fontSize = Math.max(0.24, bounds.width * 0.016);
              return (
                <g
                  key={name}
                  transform={`translate(${pose.x}, ${-pose.y}) rotate(${-pose.rotation})`}
                  style={{ cursor: "grab" }}
                  onPointerDown={(event) => {
                    event.stopPropagation();
                    setSelected(name);
                    setDragState({
                      name,
                      startClientX: event.clientX,
                      startClientY: event.clientY,
                      origX: pose.x,
                      origY: pose.y,
                    });
                  }}
                >
                  <rect
                    x={-boxSize / 2}
                    y={-boxSize / 2}
                    width={boxSize}
                    height={boxSize}
                    rx={boxSize * 0.12}
                    fill={fill}
                    stroke={stroke}
                    strokeWidth={isSelected ? boxSize * 0.12 : boxSize * 0.06}
                  />
                  <text
                    x={0}
                    y={boxSize * 0.85}
                    textAnchor="middle"
                    fill="#0f172a"
                    fontSize={fontSize}
                    fontFamily="sans-serif"
                  >
                    {name}
                  </text>
                </g>
              );
            })}
          </svg>
        </div>

        <aside className="tv-inspector">
          <h3>{selected || "Layout Inspector"}</h3>
          {activePlacement && activePose ? (
            <>
              <dl className="tv-kv">
                <dt>Ownership</dt>
                <dd>{activeOwner}</dd>
                <dt>State</dt>
                <dd>{activePlacement.state}</dd>
                <dt>X (m)</dt>
                <dd>
                  <input
                    type="number"
                    step="0.25"
                    value={activePose.x}
                    onChange={(e) => {
                      const val = Number(e.target.value);
                      if (Number.isFinite(val))
                        commitDocument(moveTo(doc, selected, val, activePose.y));
                    }}
                    style={{ width: "100%" }}
                  />
                </dd>
                <dt>Y (m)</dt>
                <dd>
                  <input
                    type="number"
                    step="0.25"
                    value={activePose.y}
                    onChange={(e) => {
                      const val = Number(e.target.value);
                      if (Number.isFinite(val))
                        commitDocument(moveTo(doc, selected, activePose.x, val));
                    }}
                    style={{ width: "100%" }}
                  />
                </dd>
                <dt>Rotation (°)</dt>
                <dd>
                  <input
                    type="number"
                    step="15"
                    value={activePose.rotation}
                    onChange={(e) => {
                      const val = Number(e.target.value);
                      if (Number.isFinite(val)) {
                        commitDocument(updatePlacement(doc, selected, { rotation_deg: val }));
                      }
                    }}
                    style={{ width: "100%" }}
                  />
                </dd>
              </dl>
              <p className="tv-meta">
                Moving a generated placement explicitly records <code>detached_from</code> per
                ADR-0036.
              </p>
            </>
          ) : (
            <p className="tv-meta">
              Select any placement on the 2D floorplan to inspect or edit coordinates.
            </p>
          )}
        </aside>
      </div>
    </div>
  );
}

const mount = document.getElementById("root");
if (mount) {
  createRoot(mount).render(<LayoutEditorWebview />);
}
