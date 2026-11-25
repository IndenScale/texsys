import test from "node:test";
import assert from "node:assert/strict";
import Module from "node:module";
import path from "node:path";
import esbuild from "esbuild-wasm";

function load(source) {
  const filename = path.resolve(source);
  const result = esbuild.buildSync({
    entryPoints: [filename],
    bundle: true,
    write: false,
    platform: "node",
    format: "cjs",
    jsx: "automatic",
    packages: "external",
    loader: { ".css": "empty" },
  });
  const module = new Module(filename);
  module.paths = Module._nodeModulePaths(process.cwd());
  module._compile(result.outputFiles[0].text, filename);
  return module.exports;
}

const model = load("src/texsys/assets/studio/run-and-verify-model.ts");
const menus = load("src/texsys/assets/studio/menus.ts");
const coreWorkspaceSource = await import("node:fs").then((fs) =>
  fs.readFileSync(path.resolve("src/texsys/assets/studio/CoreWorkspace.tsx"), "utf8"),
);

test("activity bar places Run and Verify strictly after Source Control and before Extensions", () => {
  const match = coreWorkspaceSource.match(/export const coreItems[\s\S]*?\];/);
  assert.ok(match, "coreItems array should exist");
  const ids = [...match[0].matchAll(/id:\s*"([^"]+)"/g)].map((m) => m[1]);
  assert.deepEqual(ids, ["explorer", "search", "scm", "run", "extensions", "library", "instances"]);
  assert.equal(ids.indexOf("run"), ids.indexOf("scm") + 1);
  assert.equal(ids.indexOf("run"), ids.indexOf("extensions") - 1);

  const bindings = menus.workbenchBindings(true);
  assert.deepEqual(bindings["workspace.run"], [["⇧", "⌘", "D"]]);
});

test("parseLaunchJson supports VS Code JSONC comments, trailing commas, and variable expansion", () => {
  const raw = `{
    // Standard VS Code launch.json with Texsys verification & custom Python entries
    "version": "0.2.0",
    "configurations": [
      {
        "name": "Project LVS Sign-Off",
        "type": "texsys-verify",
        "request": "launch",
        "action": "build",
        "targets": ["domain-rc:lvs", "domain-rc:project-lvs"],
      },
      {
        "name": "AIDC Dual-Loop with FMU",
        "type": "texsys-sysda",
        "request": "launch",
        "intent": "src/aidc.intent.json",
        "topK": 10,
        "fmu": "assets/cdu.fmu",
      },
      {
        /* Standard Python script entry */
        "name": "Run Active Python Script",
        "type": "python",
        "request": "launch",
        "program": "\${file}",
        "args": ["--root", "\${workspaceFolder}"],
      },
    ],
  }`;

  const parsed = model.parseLaunchJson(raw);
  assert.equal(parsed.error, undefined);
  assert.equal(parsed.configurations.length, 3);

  const lvsCmd = model.buildCommandForConfig(parsed.configurations[0]);
  assert.equal(lvsCmd, "texsys build --target domain-rc:lvs --target domain-rc:project-lvs");
  assert.equal(model.inferCategory(parsed.configurations[0]), "physical-verification");
  assert.equal(model.inferBadge(parsed.configurations[0]), "LVS");

  const sysdaCmd = model.buildCommandForConfig(parsed.configurations[1]);
  assert.equal(
    sysdaCmd,
    "texsys sysda synthesize src/aidc.intent.json --top-k 10 --fmu assets/cdu.fmu",
  );
  assert.equal(model.inferCategory(parsed.configurations[1]), "simulation");
  assert.equal(model.inferBadge(parsed.configurations[1]), "SYSDA");

  const pyCmd = model.buildCommandForConfig(parsed.configurations[2], {
    workspaceFolder: "/work/aidc",
    activeFile: "tools/audit.py",
  });
  assert.equal(pyCmd, "python3 tools/audit.py --root /work/aidc");
  assert.equal(model.inferCategory(parsed.configurations[2]), "custom");
  assert.equal(model.inferBadge(parsed.configurations[2]), "PY");
});

test("discoverAutomaticConfigs discovers DRC/LVS/RC targets, PEX, SysDA intents, scenarios, and FMUs", () => {
  const files = [
    "texsys.toml",
    "src/system.sdl.json",
    "src/aidc.intent.json",
    "src/piping.routing.json",
    "assets/scenarios/load-step.json",
    "assets/vendor-cdu.fmu",
    "build/sysda/dual-loop-report.md",
    "build/sysda/pareto-and-signoff.svg",
    "build/checks/drc-signoff-report.json",
  ];
  const toml = `
[project]
name = "aidc-demo"
[build]
default_targets = ["domain-rc:lvs", "aidc-hall:drc-signoff"]
`;
  const auto = model.discoverAutomaticConfigs(files, toml);
  const byCategory = (cat) => auto.filter((item) => item.category === cat);

  assert.ok(byCategory("physical-verification").some((i) => i.badge === "CHECK"));
  assert.ok(
    byCategory("physical-verification").some(
      (i) => i.badge === "LVS" && i.command.includes("domain-rc:lvs"),
    ),
  );
  assert.ok(
    byCategory("physical-verification").some(
      (i) => i.badge === "DRC" && i.command.includes("aidc-hall:drc-signoff"),
    ),
  );
  assert.ok(
    byCategory("pex").some(
      (i) => i.badge === "PEX" && i.command.includes("texsys pex extract --scene"),
    ),
  );
  assert.ok(
    byCategory("pex").some((i) => i.badge === "POST" && i.command.includes("--mode post-layout")),
  );
  assert.ok(
    byCategory("simulation").some(
      (i) => i.badge === "SYSDA" && i.command.includes("src/aidc.intent.json"),
    ),
  );
  assert.ok(
    byCategory("simulation").some(
      (i) => i.badge === "DAE" && i.command.includes("--backend openmodelica"),
    ),
  );
  assert.ok(
    byCategory("simulation").some(
      (i) => i.badge === "FMU" && i.command.includes("assets/vendor-cdu.fmu"),
    ),
  );

  const generated = model.generateDefaultLaunchJson(auto, "aidc-demo");
  const roundTrip = model.parseLaunchJson(generated);
  assert.equal(roundTrip.error, undefined);
  assert.ok(roundTrip.configurations.length >= 3);

  const evidence = model.discoverEvidenceFiles(files);
  assert.deepEqual(evidence, [
    "build/checks/drc-signoff-report.json",
    "build/sysda/dual-loop-report.md",
    "build/sysda/pareto-and-signoff.svg",
  ]);
});

test("parseTasksJson and resolveRunItems support zero-extension VS Code tasks.json and debugpy module launch.json", () => {
  const tasksRaw = `{
    // Standard VS Code / Antigravity tasks.json
    "version": "2.0.0",
    "tasks": [
      {
        "label": "Texsys: Formal Check",
        "type": "shell",
        "command": "texsys",
        "args": ["check", "-p", "\${workspaceFolder}"],
        "detail": "SDL check",
      },
      {
        "label": "Texsys: Export SARIF",
        "type": "shell",
        "command": "texsys diagnostics --format sarif -o build/diagnostics.sarif",
      },
    ],
  }`;
  const launchRaw = `{
    "version": "0.2.0",
    "configurations": [
      {
        "name": "Debug Texsys Build",
        "type": "debugpy",
        "request": "launch",
        "module": "texsys",
        "args": ["build", "--target", "domain-rc:lvs"],
      },
    ],
  }`;

  const parsedTasks = model.parseTasksJson(tasksRaw);
  assert.equal(parsedTasks.error, undefined);
  assert.equal(parsedTasks.tasks.length, 2);

  const parsedLaunch = model.parseLaunchJson(launchRaw);
  assert.equal(parsedLaunch.error, undefined);

  const merged = model.resolveRunItems(parsedTasks, parsedLaunch, [], {
    workspaceFolder: "/work/aidc",
  });
  assert.equal(merged.length, 3);
  assert.equal(merged[0].source, "tasks.json");
  assert.equal(merged[0].command, "texsys check -p /work/aidc");
  assert.equal(merged[0].badge, "CHECK");
  assert.equal(merged[1].source, "tasks.json");
  assert.equal(merged[1].badge, "SARIF");
  assert.equal(merged[2].source, "launch.json");
  assert.equal(merged[2].command, "texsys build --target domain-rc:lvs");
  assert.equal(merged[2].badge, "LVS");

  const simCmd = model.buildCommandForConfig({
    name: "SciPy Transient",
    type: "texsys-sim",
    scenario: "assets/scenarios/load-step.json",
    backend: "scipy",
  });
  assert.equal(simCmd, "texsys test --scenario assets/scenarios/load-step.json --backend scipy");

  const generatedTasks = model.generateDefaultTasksJson(merged, "aidc-demo");
  const roundTrip = model.parseTasksJson(generatedTasks);
  assert.equal(roundTrip.error, undefined);
  assert.ok(roundTrip.tasks.length >= 2);
});

test("resolveRunItems deduplicates auto-discovered entries already covered by tasks.json or launch.json", () => {
  const tasksDoc = model.parseTasksJson(
    JSON.stringify({
      version: "2.0.0",
      tasks: [
        { label: "Texsys: Formal Check", type: "shell", command: "texsys", args: ["check"] },
        {
          label: "Texsys: PEX Extract",
          type: "shell",
          command: "texsys",
          args: ["pex", "extract", "--scene"],
        },
      ],
    }),
  );
  const autoItems = model.discoverAutomaticConfigs(
    ["texsys.toml", "src/system.sdl.json", "src/aidc.intent.json"],
    "",
  );
  const merged = model.resolveRunItems(tasksDoc, undefined, autoItems);

  assert.equal(
    merged.filter((item) => item.command === "texsys check").length,
    1,
    "texsys check should not be duplicated between tasks.json and autoItems",
  );
  assert.equal(
    merged.filter((item) => item.command === "texsys pex extract --scene").length,
    1,
    "texsys pex extract --scene should not be duplicated between tasks.json and autoItems",
  );
  assert.ok(
    merged.some((item) => item.source === "auto" && item.command === "texsys pex status"),
    "uncovered auto-discovered items should remain visible",
  );
});
