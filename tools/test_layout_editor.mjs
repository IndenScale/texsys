import test from "node:test";
import assert from "node:assert/strict";
import Module from "node:module";
import path from "node:path";
import esbuild from "esbuild-wasm";
import React, { act } from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><body></body>", {
  url: "http://localhost/",
  pretendToBeVisual: true,
});
for (const name of ["window", "document", "HTMLElement", "SVGElement", "Node", "localStorage"])
  globalThis[name] = dom.window[name];
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
const { createRoot } = await import("react-dom/client");

function load(relative) {
  const filename = path.resolve(relative);
  const result = esbuild.buildSync({
    entryPoints: [filename],
    bundle: true,
    write: false,
    platform: "node",
    format: "cjs",
    packages: "external",
    loader: { ".css": "empty" },
  });
  const loaded = new Module(filename);
  loaded.paths = Module._nodeModulePaths(process.cwd());
  loaded._compile(result.outputFiles[0].text, filename);
  return loaded.exports;
}

const layoutModel = load("src/texsys/assets/studio/layout-model.ts");
const { LayoutEditor } = load("src/texsys/assets/studio/LayoutEditor.tsx");
const { filePreviewKind } = load("src/texsys/assets/studio/workspace-model.ts");
const { fileOpeners } = load("src/texsys/assets/studio/FileEditorActions.tsx");

const ownership = {
  generator: "datacenter:rack-bay",
  files: ["src/floor.study.json"],
  inputs: "sha256:" + "a".repeat(64),
};

const sampleLayout = {
  schema_version: 1,
  component: "system.sdl.json#Room",
  frame: { reference: "L01/Plant", units: "m", up_axis: "Z" },
  placements: {
    P1: { state: "fixed", position: [2, 1, 0], rotation_deg: 90, origin: ownership },
    P2: { state: "fixed", position: [1, 0, 0], relative_to: "P1", rotation_deg: 90 },
    P3: { state: "unplaced" },
  },
};

const sampleIndex = {
  root: "src/system.sdl.json#Room",
  definitions: {
    "src/library/pump.sdl.json#Pump": {
      name: "Pump",
      file: "src/library/pump.sdl.json",
      instances: [],
      ports: {},
      behavior: null,
      connections: [],
      module_package: { name: "循环泵", version: "0.1.0" },
      envelope_m: [1.2, 0.5, 0.8],
    },
    "src/system.sdl.json#Room": {
      name: "Room",
      file: "src/system.sdl.json",
      instances: [
        { name: "P1", type: "Pump", definition: "src/library/pump.sdl.json#Pump", parameters: {} },
        { name: "P2", type: "Pump", definition: "src/library/pump.sdl.json#Pump", parameters: {} },
        { name: "P3", type: "Pump", definition: "src/library/pump.sdl.json#Pump", parameters: {} },
        { name: "P4", type: "Pump", definition: "src/library/pump.sdl.json#Pump", parameters: {} },
      ],
      ports: {},
      behavior: null,
      connections: [],
    },
  },
  library: [],
  diagnostics: [],
  tag_errors: [],
  instance_tags: {},
  sources: [],
  source_errors: [],
  references: [],
  layouts: [
    {
      file: "src/plant.placement.json",
      component: "src/system.sdl.json#Room",
      frame: { reference: "L01/Plant" },
      placements: { P1: "fixed", P2: "fixed", P3: "unplaced" },
    },
  ],
};

test("layout-model resolves relative rotated poses and detaches generated records on edit", () => {
  assert.equal(layoutModel.isLayoutPath("src/plant.placement.json"), true);
  assert.equal(layoutModel.isLayoutPath("src/room.layout.json"), false);

  const parsed = layoutModel.parseLayout(JSON.stringify(sampleLayout));
  assert.ok(parsed.document);
  const poses = layoutModel.resolvePoses(parsed.document);
  const p2 = poses.get("P2");
  assert.ok(p2);
  assert.ok(Math.abs(p2.x - 2) < 1e-9 && Math.abs(p2.y - 2) < 1e-9);
  assert.equal(p2.rotation, 180);
  assert.equal(poses.has("P3"), false);

  const moved = layoutModel.moveTo(parsed.document, "P1", 3.25, 1.5);
  assert.equal(moved.placements.P1.origin, undefined);
  assert.deepEqual(moved.placements.P1.detached_from, ownership);
  assert.deepEqual(moved.placements.P1.position, [3.25, 1.5, 0]);

  const placed = layoutModel.placeAt(moved, "P4", 4.1234, 2.5);
  assert.deepEqual(placed.placements.P4, { state: "fixed", position: [4.123, 2.5, 0] });

  const partial = layoutModel.updatePlacement(placed, "P4", { state: "partial" });
  assert.deepEqual(partial.placements.P4.free, ["x", "y"]);

  const text = layoutModel.serializeLayout(partial);
  assert.match(text, /"schema_version": 1\n\}/);
  assert.equal(filePreviewKind({ path: "src/plant.placement.json" }), "layout");
  assert.ok(fileOpeners("layout").some((item) => item.mode === "preview"));
});

test("LayoutEditor places instances, nudges generated records with detach, and falls back on invalid JSON", async (t) => {
  document.body.innerHTML = '<div id="app"></div>';
  const root = createRoot(document.getElementById("app"));
  let current = layoutModel.serializeLayout(sampleLayout);
  let openedSource = 0;

  function Harness({ initial }) {
    const [text, setText] = React.useState(initial);
    current = text;
    return React.createElement(LayoutEditor, {
      path: "src/plant.placement.json",
      value: text,
      onChange: setText,
      index: sampleIndex,
      openSource: () => {
        openedSource += 1;
      },
    });
  }

  t.after(async () => {
    await act(async () => {
      root.unmount();
    });
  });

  await act(async () => {
    root.render(React.createElement(Harness, { initial: current }));
  });

  assert.match(document.body.textContent, /已放置 · 2/);
  assert.match(document.body.textContent, /未放置 · 2/);
  assert.match(document.body.textContent, /生成/);

  const placeButtons = Array.from(document.querySelectorAll(".layout-editor-row-action"));
  assert.equal(placeButtons.length, 2);
  await act(async () => {
    placeButtons[0].dispatchEvent(new dom.window.MouseEvent("click", { bubbles: true }));
  });
  let doc = JSON.parse(current);
  assert.equal(doc.placements.P3.state, "fixed");

  const p1Button = Array.from(document.querySelectorAll(".layout-editor-row")).find((el) =>
    el.textContent?.includes("P1"),
  );
  await act(async () => {
    p1Button.dispatchEvent(new dom.window.MouseEvent("click", { bubbles: true }));
  });
  const svg = document.querySelector(".layout-editor-svg");
  await act(async () => {
    svg.dispatchEvent(
      new dom.window.KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true }),
    );
  });
  doc = JSON.parse(current);
  assert.equal(doc.placements.P1.position[0], 2.1);
  assert.equal(doc.placements.P1.origin, undefined);
  assert.deepEqual(doc.placements.P1.detached_from, ownership);

  const unplaceButton = Array.from(document.querySelectorAll(".layout-editor-actions button")).find(
    (el) => el.textContent?.includes("设为未放置"),
  );
  await act(async () => {
    unplaceButton.dispatchEvent(new dom.window.MouseEvent("click", { bubbles: true }));
  });
  doc = JSON.parse(current);
  assert.equal(doc.placements.P1.state, "unplaced");
  assert.deepEqual(doc.placements.P1.detached_from, ownership);

  await act(async () => {
    root.render(
      React.createElement(LayoutEditor, {
        path: "src/plant.placement.json",
        value: "{bad json",
        onChange: () => {},
        openSource: () => {
          openedSource += 1;
        },
      }),
    );
  });
  assert.match(document.body.textContent, /无法以布局编辑器显示此文件/);
  const fallbackButton = document.querySelector(".core-design-source");
  await act(async () => {
    fallbackButton.dispatchEvent(new dom.window.MouseEvent("click", { bubbles: true }));
  });
  assert.equal(openedSource, 1);
});
