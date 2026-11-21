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
