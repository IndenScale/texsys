import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import rackPlannerPlugin from "../../../packages/studio-rack-planner/src/texsys_studio_rack_planner/assets/activity";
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

function RackPlannerHostApp() {
  const bridgeRef = useRef<ViewBridgeEndpoint | null>(null);
  const [projectPath, setProjectPath] = useState<string>("");
  const [ready, setReady] = useState(false);

  const bridge = useMemo(() => {
    const ep = new ViewBridgeEndpoint(createWebviewTransport());
    bridgeRef.current = ep;
    return ep;
  }, []);

  useEffect(() => {
    void bridge
      .request<{ projectPath: string }>("workbench.init", {
        protocolVersion: VIEW_BRIDGE_PROTOCOL,
        pluginId: rackPlannerPlugin.manifest.id,
      })
      .then((res) => {
        setProjectPath(res.projectPath || "workspace");
        setReady(true);
      });
    return () => {
      bridge.dispose();
    };
  }, [bridge]);

  const api = useCallback(
    async <T,>(path: string, body?: unknown): Promise<T> => {
      return bridge.request<T>("workbench.api", { path, ...(body !== undefined ? { body } : {}) });
    },
    [bridge],
  );

  const exportText = useCallback(
    async (name: string, content: string): Promise<boolean> => {
      const res = await bridge.request<{ saved?: boolean }>("workbench.exportText", {
        name,
        content,
      });
      return Boolean(res?.saved);
    },
    [bridge],
  );

  const triggerSave = useCallback(() => {
    if (!projectPath) return;
    void rackPlannerPlugin.activity.save?.(projectPath, api);
  }, [api, projectPath]);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "s") {
        event.preventDefault();
        triggerSave();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [triggerSave]);

  if (!ready) {
    return (
      <div className="tv-shell">
        <div className="tv-state">Loading {rackPlannerPlugin.manifest.name} via ViewBridge…</div>
      </div>
    );
  }

  const { Sidebar, Editor } = rackPlannerPlugin.activity;

  return (
    <div className="tv-shell">
      <div className="tv-toolbar">
        <div className="tv-toolbar-group">
          <span className="tv-title">{rackPlannerPlugin.manifest.name}</span>
          <span className="tv-meta">v{rackPlannerPlugin.manifest.version} · ViewBridge Host</span>
        </div>
        <div className="tv-toolbar-group">
          <button type="button" className="tv-btn is-active" onClick={triggerSave}>
            Save rack-plan.json
          </button>
        </div>
      </div>
      <div className="tv-main">
        <div
          style={{
            width: 300,
            flexShrink: 0,
            overflow: "auto",
            borderRight: "1px solid var(--vscode-panel-border, #d0d7de)",
          }}
        >
          <Sidebar projectPath={projectPath} api={api} exportText={exportText} />
        </div>
        <div
          style={{
            flex: 1,
            minWidth: 0,
            overflow: "auto",
            display: "flex",
            flexDirection: "column",
          }}
        >
          <Editor projectPath={projectPath} api={api} exportText={exportText} />
        </div>
      </div>
    </div>
  );
}

const mount = document.getElementById("root");
if (mount) {
  createRoot(mount).render(<RackPlannerHostApp />);
}
