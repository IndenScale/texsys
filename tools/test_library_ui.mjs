import test from "node:test";
import assert from "node:assert/strict";
import Module from "node:module";
import path from "node:path";
import esbuild from "esbuild-wasm";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

async function load(source) {
  const filename = path.resolve(source);
  const output = await esbuild.build({
    entryPoints: [filename],
    bundle: true,
    write: false,
    platform: "node",
    format: "cjs",
    packages: "external",
    loader: { ".css": "empty" },
    plugins: [
      {
        name: "omit-test-portals",
        setup(build) {
          build.onResolve({ filter: /^react-dom$/ }, () => ({ path: "portal", namespace: "test" }));
          build.onLoad({ filter: /.*/, namespace: "test" }, () => ({
            contents: "export const createPortal = () => null;",
          }));
        },
      },
    ],
  });
  const loaded = new Module(filename);
  loaded.paths = Module._nodeModulePaths(process.cwd());
  loaded._compile(output.outputFiles[0].text, filename);
  return loaded.exports;
}
const { DesignDocument, DesignExplorer } = await load(
  "src/texsys/assets/studio/DesignNavigation.tsx",
);
const { requestedLibrarySource } = await load("src/texsys/assets/studio/LibraryFolders.tsx");

test("adding an external directory selects its validated mapping after installed sources", () => {
  const installed = {
    id: "installed",
    name: "pump",
    path: "/project/build/dependencies/pump",
    locked: true,
  };
  const external = {
    id: "external",
    name: "electrical",
    path: "/canonical/packages/electrical",
    locked: false,
  };
  const index = {
    sources: [installed, external],
    requested_sources: [{ folder: "../electrical-alias", source_id: "external" }],
  };
  assert.equal(requestedLibrarySource(index, "../electrical-alias"), external);
  assert.equal(
    requestedLibrarySource({ ...index, requested_sources: [] }, "../missing"),
    undefined,
  );
  assert.equal(requestedLibrarySource({ sources: [installed] }, "../missing"), undefined);
  assert.equal(
    requestedLibrarySource(
      { ...index, requested_sources: [{ folder: "../missing", source_id: "absent" }] },
      "../missing",
    ),
    undefined,
  );
});

const source = {
  id: "vendor",
  name: "pump",
  path: "/vendor",
  version: "2.0",
  digest: "sha256:two",
  kind: "component",
  locked: false,
  cli_hint: "texsys add '/vendor'",
};
function componentHtml(locked, references = []) {
  return renderToStaticMarkup(
    React.createElement(DesignDocument, {
      index: {
        root: null,
        sources: [{ ...source, locked }],
        references,
        definitions: {
          pump: {
            name: "Pump",
            source: "vendor",
            entry: "src/library/models.json#pump",
            instances: [],
            model: { family: "pump", manufacturer: "fixture", model: "Pump" },
          },
        },
        library: [{ definition: "pump", kind: "models", owner: null }],
      },
      selection: { definition: "pump" },
      view: "model",
      setView() {},
      openFile() {},
      referenceEntry() {},
    }),
  );
}

test("an unimported component can be inspected but has no reference or upgrade button", () => {
  const html = componentHtml(false);
  assert.match(html, /请先在终端导入/);
  assert.match(html, /texsys add/);
  assert.doesNotMatch(html, /<button\b/);
});

test("a locked component can be referenced and outdated references are reviewed separately", () => {
  assert.match(componentHtml(true), /引用到项目/);
  const html = componentHtml(true, [
    {
      package: "pump",
      entry: "src/library/models.json#pump",
      version: "1.0",
      digest: "sha256:one",
    },
  ]);
  assert.match(html, /复核部件引用/);
  assert.doesNotMatch(html, /更新项目库|升级依赖/);
});

test("model documents retain their object information without project artifact tabs", () => {
  const html = renderToStaticMarkup(
    React.createElement(DesignDocument, {
      index: {
        root: "Plant",
        definitions: {
          Plant: {
            name: "Plant",
            file: "src/model.json",
            instances: [],
            ports: { inlet: { kind: "water", direction: "in" } },
            behavior: null,
            connections: [],
          },
        },
        sources: [],
        library: [],
        references: [],
      },
      selection: { occurrence: [] },
      openFile() {},
      referenceEntry() {},
    }),
  );
  assert.match(html, /Plant/);
  assert.match(html, /inlet/);
  assert.doesNotMatch(html, /role="tab"|拓扑图|原理图|物料清单|三维布置|交付物/);
});
const { FilePreviewContent } = await load("src/texsys/assets/studio/ProjectPreview.tsx");
function renderFilePreview(content, kind = "diagram") {
  return renderToStaticMarkup(
    React.createElement(FilePreviewContent, {
      path: "build/schematic/system.json",
      kind,
      content,
      version: "current",
      dirty: true,
      preview: { kind: "schematic" },
      api() {
        throw new Error("No snapshot or discovery requests allowed");
      },
      openSource() {},
      openFile() {},
    }),
  );
}
test("diagram preview renders the current file buffer without a specialized document header or build status", () => {
  const diagram = (label) =>
    JSON.stringify({
      pages: [{ id: "page", width: 300, height: 200 }],
      nodes: [
        { id: "node", semantic_ref: "Plant.Pump", label, x: 10, y: 20, width: 100, height: 50 },
      ],
      edges: [],
    });
  const original = renderFilePreview(diagram("Original pump"));
  const edited = renderFilePreview(diagram("Edited unsaved pump"));
  assert.match(original, /Original pump/);
  assert.match(edited, /Edited unsaved pump/);
  assert.doesNotMatch(edited, /Original pump|目标判定|来源运行|复用缓存|只读|<header/);
  assert.match(edited, /<svg/);
  const invalid = renderFilePreview("invalid json");
  assert.match(invalid, /无法预览此文件/);
  assert.doesNotMatch(invalid, /Original pump|Edited unsaved pump|project-preview-drawing/);
});
test("Markdown uses the same preview content slot and renders the current edited table", () => {
  const html = renderFilePreview(
    "# BOM\n\n| 名称 | 数量 |\n| --- | --- |\n| 水泵 | 3 |",
    "markdown",
  );
  assert.match(html, /<table>/);
  assert.match(html, /水泵/);
  assert.match(html, /<td[^>]*>3<\/td>/);
  assert.doesNotMatch(html, /目标判定|来源运行|只读|<header/);
});

test("DesignDocument shows module info, cross-links, parameter override badges, and no library reference on instances", () => {
  const index = {
    root: "src/system.sdl.json#Plant",
    sources: [
      {
        id: "hvac",
        name: "hvac-equipment",
        path: "/pkg",
        version: "0.1.0",
        digest: "sha256:abc",
        locked: true,
      },
    ],
    references: [],
    library: [
      {
        definition: "@hvac/pump.sdl.json#Pump",
        kind: "modules",
        owner: null,
        source: "hvac",
        tags: {},
      },
    ],
    definitions: {
      "@hvac/pump.sdl.json#Pump": {
        name: "Pump",
        file: "src/library/modules/pump/pump.sdl.json",
        source: "hvac",
        entry: "src/library/modules/pump/pump.sdl.json#Pump",
        instances: [],
        ports: { in: { kind: "chw", direction: "in" }, out: { kind: "chw", direction: "out" } },
        behavior: {
          reference: "assets/behavior.json",
          parameters: {
            flow: { value: 210, unit: "m3/h", state: "assumed", source: "default" },
            head: { value: 25, unit: "m", state: "assumed", source: "default" },
          },
        },
        connections: [],
        module_package: {
          name: "端吸循环泵",
          version: "0.1.0",
          assets: {
            symbol: { kind: "symbol", path: "assets/symbol.svg", source: "spec", fidelity: "2D" },
          },
        },
        envelope_m: [1.2, 0.5, 0.8],
      },
      "src/system.sdl.json#Plant": {
        name: "Plant",
        file: "src/system.sdl.json",
        instances: [
          {
            name: "P1",
            type: "Pump",
            definition: "@hvac/pump.sdl.json#Pump",
            parameters: {
              flow: { value: 300, unit: "m3/h", state: "known", source: "override" },
            },
          },
        ],
        ports: {},
        behavior: null,
        connections: [],
      },
    },
    instance_tags: {},
    diagnostics: [],
    tag_errors: [],
  };

  const defHtml = renderToStaticMarkup(
    React.createElement(DesignDocument, {
      index,
      selection: { definition: "@hvac/pump.sdl.json#Pump" },
      openFile() {},
      referenceEntry() {},
      openDesign() {},
    }),
  );
  assert.match(defHtml, /端吸循环泵 · Pump/);
  assert.match(defHtml, /设备包络 1\.2 × 0\.5 × 0\.8 m/);
  assert.match(defHtml, /本项目使用位置/);
  assert.match(defHtml, /Plant \/ P1/);
  assert.match(defHtml, /引用到项目/);

  const instHtml = renderToStaticMarkup(
    React.createElement(DesignDocument, {
      index,
      selection: { occurrence: ["P1"] },
      openFile() {},
      referenceEntry() {},
      openDesign() {},
    }),
  );
  assert.match(instHtml, /查看母版/);
  assert.match(instHtml, /查看声明源码/);
  assert.match(instHtml, /项目覆盖/);
  assert.match(instHtml, /默认/);
  assert.doesNotMatch(instHtml, /引用到项目/);
});

test("DesignDocument submits manual instantiate and connect edits via editDesign", async (t) => {
  const { JSDOM } = await import("jsdom");
  const { act } = React;
  const dom = new JSDOM("<!doctype html><body></body>", { url: "http://localhost/" });
  for (const name of ["window", "document", "HTMLElement", "Node"])
    globalThis[name] = dom.window[name];
  globalThis.IS_REACT_ACT_ENVIRONMENT = true;
  const { createRoot } = await import("react-dom/client");

  document.body.innerHTML = '<div id="app"></div>';
  const root = createRoot(document.getElementById("app"));
  const requests = [];
  t.after(async () => {
    await act(async () => {
      root.unmount();
    });
  });

  const index = {
    root: "src/system.sdl.json#Plant",
    sources: [],
    references: [],
    library: [
      { definition: "src/library/pump.sdl.json#Pump", kind: "devices", owner: null, tags: {} },
    ],
    definitions: {
      "src/library/pump.sdl.json#Pump": {
        name: "Pump",
        file: "src/library/pump.sdl.json",
        instances: [],
        ports: { in: { kind: "water", direction: "in" }, out: { kind: "water", direction: "out" } },
        behavior: null,
        connections: [],
      },
      "src/system.sdl.json#Plant": {
        name: "Plant",
        file: "src/system.sdl.json",
        instances: [
          {
            name: "P1",
            type: "Pump",
            definition: "src/library/pump.sdl.json#Pump",
            parameters: {},
          },
          {
            name: "P2",
            type: "Pump",
            definition: "src/library/pump.sdl.json#Pump",
            parameters: {},
          },
        ],
        ports: {},
        behavior: null,
        connections: [],
      },
    },
    instance_tags: {},
    diagnostics: [],
    tag_errors: [],
    layouts: [],
  };

  await act(async () => {
    root.render(
      React.createElement(DesignDocument, {
        index,
        selection: { definition: "src/library/pump.sdl.json#Pump" },
        openFile() {},
        referenceEntry() {},
        openDesign() {},
        editDesign: async (req) => {
          requests.push(req);
        },
      }),
    );
  });

  const instantiateForm = document.querySelector(".core-design-inline-form");
  await act(async () => {
    instantiateForm.dispatchEvent(
      new dom.window.Event("submit", { bubbles: true, cancelable: true }),
    );
  });
  assert.equal(requests.length, 1);
  assert.deepEqual(requests[0], {
    source: "system.sdl.json",
    operations: [],
    importTarget: { alias: "Pump", path: "library/pump.sdl.json", instanceId: "Pump-1" },
  });

  await act(async () => {
    root.render(
      React.createElement(DesignDocument, {
        index,
        selection: { occurrence: [] },
        openFile() {},
        referenceEntry() {},
        openDesign() {},
        editDesign: async (req) => {
          requests.push(req);
        },
      }),
    );
  });

  const forms = document.querySelectorAll(".core-design-inline-form");
  await act(async () => {
    forms[0].dispatchEvent(new dom.window.Event("submit", { bubbles: true, cancelable: true }));
  });
  assert.equal(requests.length, 2);
  assert.equal(requests[1].source, "system.sdl.json");
  assert.equal(requests[1].operations[0].op, "add-connection");
});

test("template and instance search rows provide the same layout drag identities as the tree", async (t) => {
  const { JSDOM } = await import("jsdom");
  const { act } = React;
  const dom = new JSDOM("<!doctype html><body><div id='app'></div></body>", {
    url: "http://localhost/",
  });
  for (const name of ["window", "document", "HTMLElement", "Node"])
    globalThis[name] = dom.window[name];
  globalThis.IS_REACT_ACT_ENVIRONMENT = true;
  const { createRoot } = await import("react-dom/client");
  const root = createRoot(document.getElementById("app"));
  t.after(async () => {
    await act(async () => root.unmount());
    dom.window.close();
  });

  const template = "src/library/pump.sdl.json#Pump";
  const plant = "src/system.sdl.json#Plant";
  const empty = { instances: [], connections: [], ports: {}, behavior: null };
  const index = {
    root: plant,
    library: [
      { definition: template, kind: "devices", owner: null, tags: { discipline: ["暖通"] } },
    ],
    definitions: {
      [plant]: {
        ...empty,
        file: "src/system.sdl.json",
        name: "Plant",
        instances: [{ name: "P1", type: "Pump", definition: template, parameters: {} }],
      },
      [template]: { ...empty, file: "src/library/pump.sdl.json", name: "Pump" },
    },
    sources: [],
    references: [],
    diagnostics: [],
    tag_errors: [],
    source_errors: [],
    instance_tags: {},
  };
  for (const [mode, query, identity, format] of [
    ["library", "Pump", template, "application/x-texsys-definition"],
    ["instances", "P1", "P1", "application/x-texsys-occurrence"],
  ]) {
    await act(async () =>
      root.render(React.createElement(DesignExplorer, { key: mode, mode, index, open() {} })),
    );
    const readDrag = async () => {
      const item = document.querySelector('[role="treeitem"][draggable="true"]');
      assert.ok(item);
      const event = new dom.window.Event("dragstart", { bubbles: true });
      const data = new Map();
      event.dataTransfer = { setData: (key, value) => data.set(key, value) };
      await act(async () => item.dispatchEvent(event));
      assert.equal(data.get(format), identity);
      assert.ok(data.has("application/x-texsys-agent-context"));
    };
    await readDrag();
    const input = document.querySelector('input[type="search"]');
    await act(async () => {
      Object.getOwnPropertyDescriptor(dom.window.HTMLInputElement.prototype, "value").set.call(
        input,
        query,
      );
      input.dispatchEvent(new dom.window.Event("input", { bubbles: true }));
    });
    assert.ok(document.querySelector('[role="tree"] [role="treeitem"][draggable="true"]'));
    await readDrag();
  }
});

test("instantiation uses the configured source directory and only imports visible entries", async () => {
  const { canInstantiateTemplate, instantiateTemplateRequest } = await load(
    "src/texsys/assets/studio/design-instantiation.ts",
  );
  for (const source of [".", "design/sources"]) {
    const prefix = source === "." ? "" : source + "/";
    const parent = prefix + "rooms/plant.sdl.json#Plant";
    const pumpFile = prefix + "library/modules/pump/pump.sdl.json";
    const pump = pumpFile + "#Pump";
    const valve = prefix + "library/modules/pump/library/devices/valve.sdl.json#Valve";
    const internal = pumpFile + "#PumpControls";
    const index = {
      source_directory: source,
      root: parent,
      definitions: {
        [parent]: { name: "Plant", file: parent.split("#")[0] },
        [pump]: { name: "Pump", file: pumpFile },
        [valve]: { name: "Valve", file: valve.split("#")[0] },
        [internal]: { name: "PumpControls", file: pumpFile },
      },
      sources: [],
      library: [
        { definition: pump, owner: null, folder: prefix + "library/modules/pump", kind: "modules" },
        { definition: valve, owner: pump, kind: "devices" },
      ],
    };
    assert.equal(canInstantiateTemplate(index, pump, parent), true);
    assert.equal(canInstantiateTemplate(index, valve, parent), false);
    assert.equal(canInstantiateTemplate(index, valve, pump), true);
    assert.equal(canInstantiateTemplate(index, internal, parent), false);
    assert.deepEqual(instantiateTemplateRequest(index, pump, parent, "P1"), {
      source: "rooms/plant.sdl.json",
      operations: [],
      importTarget: { alias: "Pump", path: "library/modules/pump/pump.sdl.json", instanceId: "P1" },
    });
  }
});
