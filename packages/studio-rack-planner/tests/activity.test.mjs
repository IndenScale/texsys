import assert from "node:assert/strict";
import Module from "node:module";
import path from "node:path";
import test from "node:test";
import esbuild from "esbuild-wasm";

function loadPlugin(dependencies) {
  const filename = path.resolve(
    "packages/studio-rack-planner/src/texsys_studio_rack_planner/assets/activity.tsx",
  );
  const result = esbuild.buildSync({
    entryPoints: [filename],
    bundle: true,
    write: false,
    platform: "node",
    format: "cjs",
    jsx: "automatic",
    packages: "external",
    external: Object.keys(dependencies),
    loader: { ".css": "empty" },
  });
  const mod = new Module(filename);
  mod.paths = Module._nodeModulePaths(process.cwd());
  mod.require = (id) =>
    Object.hasOwn(dependencies, id) ? dependencies[id] : Module.prototype.require.call(mod, id);
  mod._compile(result.outputFiles[0].text, filename);
  return mod.exports.default;
}

const three = await import("three");
const orbitControls = await import("three/addons/controls/OrbitControls.js");
const plugin = loadPlugin({
  three,
  "three/addons/controls/OrbitControls.js": orbitControls,
});

test("Rack planner UI supports stepper edits, undo/redo, checkbox Ctrl+Z, PDU & peer inspection, cable endpoint locating, accessible semantics and 3D fallback", async (t) => {
  const { JSDOM } = await import("jsdom");
  const { act, createElement } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const { window } = new JSDOM("<div id='side'></div><div id='main'></div>", {
    url: "http://localhost/",
  });
  window.HTMLCanvasElement.prototype.getContext = () => null;
  const origError = console.error;
  console.error = (...args) => {
    if (String(args[0] ?? "").includes("THREE.WebGLRenderer")) return;
    origError(...args);
  };
  const globals = {
    window,
    document: window.document,
    HTMLElement: window.HTMLElement,
    HTMLButtonElement: window.HTMLButtonElement,
    HTMLInputElement: window.HTMLInputElement,
    HTMLCanvasElement: window.HTMLCanvasElement,
    localStorage: window.localStorage,
    ResizeObserver: class {
      observe() {}
      disconnect() {}
    },
    requestAnimationFrame: (cb) => setTimeout(cb, 0),
    cancelAnimationFrame: (id) => clearTimeout(id),
    IS_REACT_ACT_ENVIRONMENT: true,
  };
  for (const [name, value] of Object.entries(globals)) {
    const original = Object.getOwnPropertyDescriptor(globalThis, name);
    Object.defineProperty(globalThis, name, { configurable: true, value });
    t.after(() => {
      if (original) Object.defineProperty(globalThis, name, original);
      else delete globalThis[name];
    });
  }
  t.after(() => {
    console.error = origError;
  });

  const sideRoot = createRoot(document.getElementById("side"));
  const mainRoot = createRoot(document.getElementById("main"));
  const props = {
    projectPath: "/project/ui-test",
    api: async () => {
      throw Object.assign(new Error("Missing"), { status: 404 });
    },
    exportText: async () => true,
  };

  try {
    await act(async () => {
      sideRoot.render(createElement(plugin.activity.Sidebar, props));
      mainRoot.render(createElement(plugin.activity.Editor, props));
    });

    const main = document.getElementById("main");
    const side = document.getElementById("side");
    assert.match(main.textContent, /9\.06 kW/);
    assert.match(main.textContent, /全部已满足/);

    // Verify HTML5 & ARIA semantics: no multiple controls inside <label>, no role="meter" inside <button>, tabpanel linked
    for (const label of side.querySelectorAll("label")) {
      const controls = label.querySelectorAll("button, input, select, textarea");
      assert.ok(controls.length <= 1, "each <label> must contain at most one labelable control");
    }
    assert.equal(main.querySelectorAll("button [role='meter']").length, 0);
    assert.ok(main.querySelector('[role="tabpanel"][aria-labelledby="rp-tab-racks"]'));
    assert.match(
      main.querySelector('[data-pdu-id="R01-PDU-A"]').getAttribute("aria-label") ?? "",
      /R01-PDU-A.*插位/,
    );

    // Click device SRV-001 -> inspect device -> click peer SW-R01/SFP01 -> inspect SW-R01 -> click PDU
    await act(async () => {
      main.querySelector('[data-device-id="SRV-001"]').click();
    });
    const detail = main.querySelector('[aria-label="安装明细"]');
    assert.match(detail.textContent, /SRV-001/);
    assert.match(detail.textContent, /2U 服务器/);

    await act(async () => {
      const peerBtn = [...detail.querySelectorAll("button")].find((b) =>
        b.textContent.includes("SW-R01/"),
      );
      peerBtn.click();
    });
    assert.match(detail.textContent, /SW-R01/);
    assert.match(detail.textContent, /业务交换机/);

    await act(async () => {
      const pduBtn = [...detail.querySelectorAll("button")].find((b) =>
        b.textContent.includes("R01-PDU-A/"),
      );
      pduBtn.click();
    });
    assert.match(detail.textContent, /插位分配/);
    assert.match(detail.textContent, /PDU A/);

    // Stepper + Sidebar Undo / Redo
    await act(async () => {
      side.querySelector('[aria-label="增加 机柜数量"]').click();
    });
    assert.match(main.textContent, /3 个机柜/);

    await act(async () => {
      side.querySelector('[aria-label="撤销参数修改"]').click();
    });
    assert.match(main.textContent, /2 个机柜/);

    await act(async () => {
      side.querySelector('[aria-label="重做参数修改"]').click();
    });
    assert.match(main.textContent, /3 个机柜/);

    // Checkbox toggle followed immediately by Ctrl+Z while checkbox is focused (#9)
    const checkboxes = side.querySelectorAll('input[type="checkbox"]');
    const mgmtCheckbox = checkboxes[0];
    assert.equal(mgmtCheckbox.checked, true);
    await act(async () => {
      mgmtCheckbox.focus();
      mgmtCheckbox.click();
    });
    assert.equal(mgmtCheckbox.checked, false);
    await act(async () => {
      mgmtCheckbox.dispatchEvent(
        new window.KeyboardEvent("keydown", { key: "z", ctrlKey: true, bubbles: true }),
      );
    });
    assert.equal(mgmtCheckbox.checked, true);

    // Switch to 3D scene in JSDOM (no WebGL context) -> verifies graceful fallback + switch back to 2D
    await act(async () => {
      main.querySelector("#rp-tab-scene").click();
    });
    assert.match(main.textContent, /WebGL/);
    assert.ok(main.querySelector('[role="alert"]'));
    await act(async () => {
      const backBtn = [...main.querySelectorAll("button")].find((b) =>
        b.textContent.includes("切回机柜立面"),
      );
      backBtn.click();
    });
    assert.ok(main.querySelector('[data-rack="R01"]'));

    // Open cables from inspector -> verify both source and destination 3D locate buttons exist
    await act(async () => {
      const viewCablesBtn = [...detail.querySelectorAll("button")].find((b) =>
        b.textContent.includes("查看接线"),
      );
      viewCablesBtn.click();
    });
    assert.ok(main.querySelector(".rp-schedule"));
    assert.ok(main.querySelector('[aria-label="在三维场景定位 SW-R01"]'));
    assert.ok(main.querySelector('[aria-label="在三维场景定位 R01-PDU-A"]'));
  } finally {
    await act(async () => {
      sideRoot.unmount();
      mainRoot.unmount();
    });
    window.close();
  }
});
