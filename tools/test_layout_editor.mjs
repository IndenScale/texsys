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
  assert.equal(JSON.parse(current).placements.P1.state, "fixed");
  assert.match(document.querySelector(".layout-editor-status").textContent, /P2/);
  const click = async (button) => act(() => button.click());
  const selectRow = (name) =>
    [...document.querySelectorAll(".layout-editor-row")].find(
      (row) => row.querySelector(".layout-editor-row-name").textContent === name,
    );
  const unplaceSelected = () =>
    [...document.querySelectorAll(".layout-editor-actions button")].find(
      (button) => button.textContent === "设为未放置",
    );
  await click(selectRow("P2"));
  await click(unplaceSelected());
  await click(selectRow("P1"));
  await click(unplaceSelected());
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

test("dropping a placed occurrence preserves relative and generated ownership, and a foreign instance is rejected", async (t) => {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  t.after(async () => {
    await act(() => root.unmount());
    container.remove();
  });
  let changes = 0;
  let text = layoutModel.serializeLayout(sampleLayout);
  function Harness() {
    const [value, setValue] = React.useState(text);
    return React.createElement(LayoutEditor, {
      path: "src/plant.placement.json",
      value,
      index: sampleIndex,
      onChange: (next) => {
        text = next;
        changes++;
        setValue(next);
      },
    });
  }
  await act(() => root.render(React.createElement(Harness)));
  const canvas = container.querySelector(".layout-editor-canvas");
  const drop = (occurrence) => dispatchDrop(canvas, layoutModel.LAYOUT_OCCURRENCE_DRAG, occurrence);
  await drop("P2");
  assert.equal(changes, 0);
  assert.match(container.querySelector(".layout-editor-status").textContent, /P2 已在此布局中/);
  await drop("P1");
  assert.equal(changes, 0);
  await drop("P2.P4");
  assert.equal(changes, 0);
  assert.match(container.querySelector(".layout-editor-status").textContent, /直接实例/);
  await drop("P3");
  assert.equal(changes, 1);
  assert.equal(JSON.parse(text).placements.P3.state, "fixed");
  await act(() => container.querySelector('button[aria-label="撤销布局编辑"]').click());
  assert.equal(text, layoutModel.serializeLayout(sampleLayout));
  await act(() => container.querySelector('button[aria-label="重做布局编辑"]').click());
  assert.equal(JSON.parse(text).placements.P3.state, "fixed");
});

async function dispatchDrop(target, type, payload) {
  const event = new dom.window.MouseEvent("drop", {
    bubbles: true,
    cancelable: true,
    clientX: 130,
    clientY: 170,
  });
  Object.defineProperty(event, "dataTransfer", {
    value: { types: [type], getData: (key) => (key === type ? payload : "") },
  });
  await act(() => target.dispatchEvent(event));
}

test("template drops are staged, failures are retryable, and success merges into the latest valid layout buffer", async (t) => {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  t.after(async () => {
    await act(() => root.unmount());
    container.remove();
  });
  const template = "src/library/pump.sdl.json#Pump";
  const index = {
    ...sampleIndex,
    library: [{ definition: template, kind: "devices", owner: null, tags: {} }],
  };
  let text = layoutModel.serializeLayout(sampleLayout);
  let request,
    complete,
    pendingText = text,
    calls = 0;
  function Harness() {
    const [value, setValue] = React.useState(text);
    return React.createElement(LayoutEditor, {
      path: "src/plant.placement.json",
      index,
      value,
      onChange: (next) => {
        text = next;
        setValue(next);
      },
      readBuffer: () => pendingText,
      editDesign: async (edit) => {
        calls++;
        request = edit;
        if (calls === 1) throw new Error("Invalid library reference");
        return new Promise((resolve) => {
          complete = resolve;
        });
      },
    });
  }
  await act(() => root.render(React.createElement(Harness)));
  const canvas = container.querySelector(".layout-editor-canvas");
  const drop = () => dispatchDrop(canvas, layoutModel.LAYOUT_DEFINITION_DRAG, template);
  await drop();
  const formButton = (label) =>
    [...container.querySelectorAll(".layout-proposal button")].find(
      (node) => node.textContent === label,
    );
  await act(async () => formButton("取消").click());
  assert.equal(calls, 0);
  assert.equal(text, layoutModel.serializeLayout(sampleLayout));
  await drop();
  await act(async () => formButton("创建并放置").click());
  assert.equal(calls, 1);
  assert.match(
    container.querySelector(".layout-editor-status").textContent,
    /Invalid library reference/,
  );
  assert.equal(text, layoutModel.serializeLayout(sampleLayout));
  await act(async () => formButton("创建并放置").click());
  assert.deepEqual(request, {
    source: "system.sdl.json",
    operations: [],
    importTarget: { alias: "Pump", path: "library/pump.sdl.json", instanceId: "Pump-1" },
  });
  const other = layoutModel.moveTo(sampleLayout, "P2", 3, 2);
  pendingText = layoutModel.serializeLayout(other);
  await act(async () => complete());
  assert.deepEqual(JSON.parse(text).placements.P2, other.placements.P2);
  assert.equal(JSON.parse(text).placements["Pump-1"].state, "fixed");
});

test("a held nudge key is one undo gesture and separate key presses stay independent", async (t) => {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  t.after(async () => {
    await act(() => root.unmount());
    container.remove();
  });
  let text = layoutModel.serializeLayout(sampleLayout);
  function Harness() {
    const [value, setValue] = React.useState(text);
    return React.createElement(LayoutEditor, {
      path: "src/plant.placement.json",
      index: sampleIndex,
      value,
      onChange: (next) => {
        text = next;
        setValue(next);
      },
    });
  }
  await act(() => root.render(React.createElement(Harness)));
  const click = async (node) => act(() => node.click());
  await click(container.querySelector(".layout-editor-row-action"));
  const initial = text;
  const svg = container.querySelector(".layout-editor-svg");
  const press = (type, repeat = false) =>
    act(() =>
      svg.dispatchEvent(
        new dom.window.KeyboardEvent(type, { key: "ArrowRight", bubbles: true, repeat }),
      ),
    );
  await press("keydown");
  for (let n = 0; n < 52; n++) await press("keydown", true);
  await press("keyup");
  const held = text;
  assert.equal(
    JSON.parse(held).placements.P3.position[0],
    layoutModel.snap(JSON.parse(initial).placements.P3.position[0] + 5.3),
  );
  await press("keydown");
  await press("keyup");
  const undo = () => click(container.querySelector('button[aria-label="撤销布局编辑"]'));
  await undo();
  assert.equal(text, held);
  await undo();
  assert.equal(text, initial);
  await undo();
  assert.equal(text, layoutModel.serializeLayout(sampleLayout));
  const redo = () => click(container.querySelector('button[aria-label="重做布局编辑"]'));
  await redo();
  await redo();
  assert.equal(text, held);
});
