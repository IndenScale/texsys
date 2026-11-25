import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import {
  bindingScalarAt,
  colormapGradientCss,
  sampleColormap,
  type CaeOverlay,
} from "../../../src/texsys/assets/studio/cae-colormap";
import { DrawioPreview } from "../../../src/texsys/assets/studio/DrawioPreview";
import type { DrawingViewport, Point3 } from "../../../src/texsys/assets/studio/preview-viewport";
import {
  SceneRenderer,
  type ModelObject,
  type ViewDirection,
} from "../../../src/texsys/assets/studio/scene-renderer";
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

type ScenePayload = {
  status: string;
  path: string;
  revision: string;
  objects: ModelObject[];
  source_map?: Record<string, { file?: string; line?: number; object_path?: string }>;
  cae_overlay?: CaeOverlay;
};

type InitPayload = {
  kind: "usda" | "drawio" | "svg";
  fileName: string;
  relPath: string;
  content?: string;
  scene?: ScenePayload;
  error?: string;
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

function UsdaSceneView({ scene, bridge }: { scene: ScenePayload; bridge: ViewBridgeEndpoint }) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const wrapRef = useRef<HTMLDivElement | null>(null);
  const rendererRef = useRef<SceneRenderer | null>(null);
  const [selectedId, setSelectedId] = useState<string>("");
  const [hoveredId, setHoveredId] = useState<string>("");
  const [overlayField, setOverlayField] = useState<string>(() => {
    const fields = scene.cae_overlay?.fields;
    return fields ? (Object.keys(fields)[0] ?? "") : "";
  });

  const visibleIds = useMemo(() => new Set(scene.objects.map((o) => o.id)), [scene.objects]);
  const emptyGhost = useMemo(() => new Set<string>(), []);
  const selectedSet = useMemo(
    () => (selectedId ? new Set([selectedId]) : new Set<string>()),
    [selectedId],
  );
  const selectedObject = useMemo(
    () => scene.objects.find((o) => o.id === selectedId),
    [scene.objects, selectedId],
  );

  const overlayColors = useMemo(() => {
    const overlay = scene.cae_overlay;
    if (!overlay || !overlayField) return undefined;
    const spec = overlay.fields?.[overlayField];
    if (!spec) return undefined;
    const map = new Map<string, Point3>();
    for (const obj of scene.objects) {
      const binding =
        overlay.usd_bindings?.[obj.prim_path] ??
        (obj.semantic_ref ? overlay.schematic_bindings?.[obj.semantic_ref] : undefined);
      if (!binding) continue;
      const val = bindingScalarAt(binding, overlayField, 0);
      if (val === undefined) continue;
      map.set(obj.id, sampleColormap(val, spec.min, spec.max, spec.colormap));
    }
    return map.size > 0 ? map : undefined;
  }, [scene.cae_overlay, scene.objects, overlayField]);

  useEffect(() => {
    const canvas = canvasRef.current;
    const wrap = wrapRef.current;
    if (!canvas || !wrap) return;
    const renderer = new SceneRenderer(
      canvas,
      () => undefined,
      () => undefined,
    );
    rendererRef.current = renderer;
    renderer.load(scene.objects);
    const resize = () => renderer.resize(wrap.clientWidth, wrap.clientHeight);
    resize();
    const observer = new ResizeObserver(resize);
    observer.observe(wrap);
    return () => {
      observer.disconnect();
      renderer.dispose();
      rendererRef.current = null;
    };
  }, [scene]);

  useEffect(() => {
    rendererRef.current?.setState({
      visible: visibleIds,
      ghost: emptyGhost,
      selected: selectedSet,
      hovered: hoveredId,
      overlayColors,
    });
  }, [visibleIds, emptyGhost, selectedSet, hoveredId, overlayColors]);

  const setView = useCallback(
    (dir: ViewDirection) => {
      rendererRef.current?.fit(visibleIds, dir);
    },
    [visibleIds],
  );

  const onCanvasClick = useCallback((event: React.MouseEvent<HTMLCanvasElement>) => {
    const rect = event.currentTarget.getBoundingClientRect();
    const hit = rendererRef.current?.pick(event.clientX - rect.left, event.clientY - rect.top);
    setSelectedId(hit?.id ?? "");
  }, []);

  const onCanvasMove = useCallback((event: React.MouseEvent<HTMLCanvasElement>) => {
    const rect = event.currentTarget.getBoundingClientRect();
    const hit = rendererRef.current?.pick(event.clientX - rect.left, event.clientY - rect.top);
    setHoveredId(hit?.id ?? "");
  }, []);

  const activeFieldSpec = overlayField ? scene.cae_overlay?.fields?.[overlayField] : undefined;
  const fieldNames = Object.keys(scene.cae_overlay?.fields ?? {});

  return (
    <div className="tv-shell">
      <div className="tv-toolbar">
        <div className="tv-toolbar-group">
          <span className="tv-title">{scene.path}</span>
          <span className="tv-meta">{scene.objects.length} objects</span>
        </div>
        <div className="tv-toolbar-group">
          {(["iso", "top", "front", "side"] as ViewDirection[]).map((dir) => (
            <button key={dir} type="button" className="tv-btn" onClick={() => setView(dir)}>
              {dir.toUpperCase()}
            </button>
          ))}
          {fieldNames.length > 0 && (
            <>
              <button
                type="button"
                className={`tv-btn${overlayField === "" ? " is-active" : ""}`}
                onClick={() => setOverlayField("")}
              >
                Geometry
              </button>
              {fieldNames.map((fname) => (
                <button
                  key={fname}
                  type="button"
                  className={`tv-btn${overlayField === fname ? " is-active" : ""}`}
                  onClick={() => setOverlayField(fname)}
                >
                  CAE: {scene.cae_overlay?.fields?.[fname]?.label ?? fname}
                </button>
              ))}
            </>
          )}
          <button
            type="button"
            className="tv-btn"
            onClick={() => bridge.notify("view.openSource", {})}
          >
            Open Source
          </button>
        </div>
      </div>

      <div className="tv-main">
        <div ref={wrapRef} className="tv-canvas-wrap">
          <canvas
            ref={canvasRef}
            className="tv-canvas"
            onClick={onCanvasClick}
            onMouseMove={onCanvasMove}
          />
          {activeFieldSpec && (
            <div className="tv-legend">
              <div>
                {activeFieldSpec.label} ({activeFieldSpec.unit})
              </div>
              <div
                className="tv-legend-bar"
                style={{ background: colormapGradientCss(activeFieldSpec.colormap) }}
              />
              <div className="tv-legend-range">
                <span>{activeFieldSpec.min.toFixed(1)}</span>
                <span>{activeFieldSpec.max.toFixed(1)}</span>
              </div>
            </div>
          )}
        </div>

        <aside className="tv-inspector">
          <h3>{selectedObject ? selectedObject.name : "Scene Inspector"}</h3>
          {selectedObject ? (
            <>
              <dl className="tv-kv">
                <dt>Prim Path</dt>
                <dd>{selectedObject.prim_path}</dd>
                {selectedObject.semantic_ref && (
                  <>
                    <dt>Entity</dt>
                    <dd>{selectedObject.semantic_ref}</dd>
                  </>
                )}
                {selectedObject.type && (
                  <>
                    <dt>Type</dt>
                    <dd>{selectedObject.type}</dd>
                  </>
                )}
                {Object.entries(selectedObject.facets ?? {}).map(([k, v]) => (
                  <React.Fragment key={k}>
                    <dt>{k}</dt>
                    <dd>{v}</dd>
                  </React.Fragment>
                ))}
                {Object.entries(selectedObject.properties ?? {}).map(([k, prop]) => (
                  <React.Fragment key={k}>
                    <dt>{k}</dt>
                    <dd>
                      {String(prop.value)}
                      {prop.unit ? ` ${prop.unit}` : ""}
                    </dd>
                  </React.Fragment>
                ))}
              </dl>
              {selectedObject.semantic_ref && (
                <button
                  type="button"
                  className="tv-btn is-active"
                  onClick={() =>
                    bridge.notify("view.revealEntity", {
                      entity_id: selectedObject.semantic_ref,
                      prim_path: selectedObject.prim_path,
                    })
                  }
                >
                  Reveal Entity in Source
                </button>
              )}
            </>
          ) : (
            <p className="tv-meta">
              Click any 3D object to inspect its OpenUSD prim, facets, authored properties, and jump
              to its declarative source.
            </p>
          )}
        </aside>
      </div>
    </div>
  );
}

function ArtifactViewerApp() {
  const [payload, setPayload] = useState<InitPayload | null>(null);
  const [drawioViewport, setDrawioViewport] = useState<DrawingViewport | undefined>(undefined);
  const bridgeRef = useRef<ViewBridgeEndpoint | null>(null);

  useEffect(() => {
    const bridge = new ViewBridgeEndpoint(createWebviewTransport());
    bridgeRef.current = bridge;
    const load = () => {
      void bridge
        .request<InitPayload>("view.init", { protocolVersion: VIEW_BRIDGE_PROTOCOL })
        .then((res) => setPayload(res))
        .catch((error) =>
          setPayload({
            kind: "usda",
            fileName: "",
            relPath: "",
            error: error instanceof Error ? error.message : String(error),
          }),
        );
    };
    const unsubReload = bridge.onNotification("view.reload", () => load());
    load();
    return () => {
      unsubReload();
      bridge.dispose();
      bridgeRef.current = null;
    };
  }, []);

  if (!payload) {
    return (
      <div className="tv-shell">
        <div className="tv-state">Loading Texsys Engineering Preview via ViewBridge…</div>
      </div>
    );
  }

  if (payload.error) {
    return (
      <div className="tv-shell">
        <div className="tv-toolbar">
          <span className="tv-title">{payload.relPath || payload.fileName}</span>
          <button
            type="button"
            className="tv-btn"
            onClick={() => bridgeRef.current?.notify("view.openSource", {})}
          >
            Open Source
          </button>
        </div>
        <div className="tv-state">
          <strong>Unable to render engineering preview</strong>
          <code>{payload.error}</code>
        </div>
      </div>
    );
  }

  if (payload.kind === "usda" && payload.scene && bridgeRef.current) {
    return <UsdaSceneView scene={payload.scene} bridge={bridgeRef.current} />;
  }

  if (payload.kind === "drawio" && typeof payload.content === "string") {
    return (
      <div className="tv-shell">
        <div className="tv-toolbar">
          <span className="tv-title">{payload.relPath}</span>
          <button
            type="button"
            className="tv-btn"
            onClick={() => bridgeRef.current?.notify("view.openSource", {})}
          >
            Open Source
          </button>
        </div>
        <div className="tv-main">
          <DrawioPreview
            content={payload.content}
            label={payload.fileName}
            viewport={drawioViewport}
            onViewportChange={setDrawioViewport}
          />
        </div>
      </div>
    );
  }

  if (payload.kind === "svg" && typeof payload.content === "string") {
    const encoded = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(payload.content)}`;
    return (
      <div className="tv-shell">
        <div className="tv-toolbar">
          <span className="tv-title">{payload.relPath}</span>
          <button
            type="button"
            className="tv-btn"
            onClick={() => bridgeRef.current?.notify("view.openSource", {})}
          >
            Open Source
          </button>
        </div>
        <div className="tv-svg-stage">
          <img src={encoded} alt={payload.fileName} />
        </div>
      </div>
    );
  }

  return (
    <div className="tv-shell">
      <div className="tv-state">Unsupported artifact format.</div>
    </div>
  );
}

const mount = document.getElementById("root");
if (mount) {
  createRoot(mount).render(<ArtifactViewerApp />);
}
