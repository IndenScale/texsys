import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import os from "node:os";
import { fileURLToPath, pathToFileURL } from "node:url";
import { createAgentService } from "../main/agent/index.mjs";
import { loadDshProfile } from "../main/agent/profile.mjs";
const peer = fileURLToPath(new URL("./fixtures/acp-peer.mjs", import.meta.url));
function fixture(t) {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "tex-agent-"));
  const base = fs.realpathSync(tmp);
  const original = {};
  for (const [key, dir] of Object.entries({
    XDG_CONFIG_HOME: "config",
    XDG_STATE_HOME: "state",
    XDG_CACHE_HOME: "cache",
    DSH_HOME: "dsh-home",
  })) {
    original[key] = process.env[key];
    process.env[key] = path.join(base, dir);
  }
  const config = path.join(base, "config", "texsys", "studio-agents.json");
  fs.mkdirSync(path.dirname(config), { recursive: true });
  fs.writeFileSync(
    config,
    JSON.stringify({
      agents: {
        "deepseek-harness": {
          command: [process.execPath, peer],
          env: { TEST_PRIVATE_VALUE: "only-for-child" },
        },
      },
    }),
  );
  const root = path.join(base, "project");
  fs.mkdirSync(root);
  fs.writeFileSync(path.join(root, "notes.txt"), "first\nsecond\n");
  fs.writeFileSync(path.join(base, "outside"), "outside");
  fs.symlinkSync(path.join(base, "outside"), path.join(root, "escape-file"));
  const services = [];
  const make = (workspace = root) => {
    const s = createAgentService({ root: workspace, windowId: services.length + 1, config });
    services.push(s);
    return async (method, body = {}, query = {}) => s.request("agent." + method, query, body);
  };
  t.after(async () => {
    await Promise.all(services.map((s) => s.close()));
    for (const [key, value] of Object.entries(original)) {
      if (value === undefined) delete process.env[key];
      else process.env[key] = value;
    }
    fs.rmSync(tmp, { recursive: true, force: true });
  });
  return { make, root, base, config };
}
const events = (request, id, after = 0, wait = 0) =>
  request("events", {}, { session: id, after, wait });
async function until(request, id, predicate) {
  const deadline = Date.now() + 10000;
  let after = 0;
  const all = [];
  while (Date.now() < deadline) {
    const batch = await events(request, id, after, 0.15);
    all.push(...batch.events);
    after = batch.seq;
    if (predicate(batch.session, all)) return { summary: batch.session, all };
    if (["exited", "error"].includes(batch.session.state)) throw new Error(batch.session.error);
  }
  throw new Error("Session condition timed out");
}
const ready = (request, id) => until(request, id, (s) => s.state === "ready");
test("ACP handshake, file and terminal delegation, permission ownership, event ordering, history and cancellation", async (t) => {
  const { make, root, base } = fixture(t),
    req = make(),
    other = make(),
    empty = make(null);
  const state = await req("state");
  assert.equal(state.kernel.available, true);
  assert.ok(!JSON.stringify(state).includes("only-for-child"));
  const { id } = await req("create");
  await ready(req, id);
  assert.equal((await req("state")).history.length, 0);
  await assert.rejects(other("events", {}, { session: id }), /不存在/);
  await assert.rejects(
    req("prompt", { session: id, text: "tools", context: ["escape-file"] }),
    /工作区/,
  );
  await req("prompt", { session: id, text: "tools" });
  const asked = await until(req, id, (_, all) => all.some((e) => e.type === "permission"));
  const key = asked.all.find((e) => e.type === "permission").key;
  await assert.rejects(req("permission", { session: id, key, option: "invalid" }), /无效/);
  await req("permission", { session: id, key, option: "allow" });
  const { all } = await ready(req, id);
  const info = JSON.parse(all.find((e) => e.update?.content?.type === "text").update.content.text);
  assert.equal(info.read.content, "second\n");
  assert.match(info.outside.message, /工作区/);
  assert.match(info.output.output, /terminal-ok/);
  assert.equal(info.output.exitStatus.exitCode, 0);
  assert.equal(fs.readFileSync(path.join(root, "child/new.txt"), "utf8"), "saved");
  assert.deepEqual(
    all.map((e) => e.seq),
    all.map((_, i) => i + 1),
  );
  await req("config", { session: id, config: "model", value: "other" });
  await req("prompt", { session: id, text: "wait" });
  await assert.rejects(req("mode", { session: id, mode: "ask" }), (e) => e.status === 409);
  await req("cancel", { session: id });
  await ready(req, id);
  await assert.rejects(empty("resume", { session: id }), /不属于当前工作区/);
  await assert.rejects(other("resume", { session: id }), /另一个窗口/);
  const sensitive = "secret attachment payload";
  await req("mode", { session: id, mode: "ask" });
  await req("prompt", {
    session: id,
    text: "/plan sample",
    attachments: [
      {
        name: "sample.txt",
        mimeType: "text/plain",
        data: Buffer.from(sensitive).toString("base64"),
      },
    ],
  });
  await ready(req, id);
  const log = fs.readFileSync(
    path.join(base, "state/texsys/agent-sessions", id + ".jsonl"),
    "utf8",
  );
  assert.ok(!log.includes(sensitive));
  assert.ok(log.includes("sample.txt"));
  await req("close", { session: id });
  await other("resume", { session: id });
  await ready(other, id);
  assert.ok((await events(other, id)).events.some((e) => e.type === "history"));
  await other("deleteHistory", { session: id });
  assert.equal((await req("state")).history.length, 0);
  const s = await empty("state");
  assert.equal(s.workspace, "empty");
  assert.notEqual(s.root, root);
});
test("ask blocks tools and a native goal remains stoppable after its prompt", async (t) => {
  const { make } = fixture(t),
    req = make();
  const { id } = await req("create", { mode: "ask" });
  await ready(req, id);
  await req("prompt", { session: id, text: "tools" });
  const asked = await until(req, id, (_, all) => all.some((e) => e.type === "permission"));
  await req("permission", {
    session: id,
    key: asked.all.find((e) => e.type === "permission").key,
    option: "allow",
  });
  const { all } = await ready(req, id);
  const result = JSON.parse(
    all.find((e) => e.update?.content?.type === "text").update.content.text,
  );
  assert.match(result.written.message, /只读/);
  assert.match(result.terminal.message, /只读/);
  await req("mode", { session: id, mode: "agent" });
  await req("prompt", { session: id, text: "track goal" });
  assert.equal((await ready(req, id)).summary.goalActive, true);
  await req("cancel", { session: id });
  assert.equal((await events(req, id)).session.goalActive, false);
});
test("DSH mode patches are loaded directly and native sessions attest and resume their requested preset", async (t) => {
  const { make, base, config } = fixture(t);
  const executable = path.join(base, "dsh");
  // Use a node shebang fixture with the same ACP entry point shape as the installed DSH.
  fs.writeFileSync(
    executable,
    "#!" +
      process.execPath +
      "\nvoid import(" +
      JSON.stringify(new URL("./fixtures/acp-peer.mjs", import.meta.url).href) +
      ");\n",
    { mode: 0o700 },
  );
  fs.writeFileSync(
    config,
    JSON.stringify({
      agents: { "deepseek-harness": { command: [executable, "--profile", "acp"] } },
    }),
  );
  const profile = await loadDshProfile(executable, path.join(base, "patches"), process.env);
  assert.ok(
    JSON.parse(fs.readFileSync(profile.patches.ask, "utf8")).some(
      (item) => item.id === "tool-bash" && item.disabled,
    ),
  );
  const req = make();
  const { id } = await req("create");
  await ready(req, id);
  await req("mode", { session: id, mode: "ask" });
  await ready(req, id);
  const b = await events(req, id);
  assert.equal(b.session.mode, "ask");
  assert.ok(b.events.some((e) => e.update?.sessionUpdate === "usage_update"));
  await req("prompt", { session: id, text: "/plan design" });
  await until(req, id, (s) => s.state === "ready" && s.mode === "agent");
});
test("kernel configuration, unavailable executable and user permissions stay outside the project", async (t) => {
  const { make, config, base, root } = fixture(t),
    req = make();
  const { loadKernel, customPreset } = await import("../main/agent/common.mjs");
  const missing = loadKernel(path.join(base, "absent.json"));
  assert.deepEqual(missing.command, ["dsh", "--profile", "acp"]);
  assert.deepEqual(missing.diagnostics, []);
  assert.ok(missing.env.PATH.split(path.delimiter).includes(path.join(os.homedir(), ".local/bin")));
  fs.writeFileSync(
    config,
    JSON.stringify({
      agents: { other: { env: { OTHER_TEST: "private" } }, "deepseek-harness": { command: [] } },
    }),
  );
  const invalid = loadKernel(config);
  assert.ok(invalid.diagnostics.length);
  assert.equal(invalid.env.OTHER_TEST, undefined);
  fs.writeFileSync(
    config,
    JSON.stringify({
      agents: { "deepseek-harness": { command: [path.join(base, "missing-dsh")] } },
    }),
  );
  assert.equal((await req("state")).kernel.available, false);
  await assert.rejects(req("create"), /未找到命令/);
  assert.throws(customPreset, /请先/);
  const permissionFile = path.join(path.dirname(config), "config.toml");
  fs.writeFileSync(
    permissionFile,
    '[agent.permissions]\nsandbox_mode="workspace-write"\napproval_policy="never"',
  );
  assert.deepEqual(customPreset(), {
    sandbox: "workspace-write",
    preset: "texsys-custom-workspace-write-never",
  });
  fs.writeFileSync(
    permissionFile,
    '[agent.permissions]\nsandbox_mode="invalid"\napproval_policy="never"',
  );
  assert.throws(customPreset, /无效/);
  const scoped = createAgentService({ root, config, history: path.join(root, "history") });
  try {
    assert.ok((await scoped.request("agent.state")).diagnostics.some((d) => d.includes("历史")));
  } finally {
    await scoped.close();
  }
});
test("ACP prompts validate scoped file references and send the selected unsaved text and exact directory URI", async (t) => {
  const { make, root } = fixture(t),
    req = make(),
    { id } = await req("create");
  await ready(req, id);
  const selection = {
    kind: "selection",
    path: "notes.txt",
    text: "  unsaved text\n",
    range: { startLine: 2, startColumn: 1, endLine: 3, endColumn: 1 },
  };
  fs.mkdirSync(process.env.DSH_HOME, { recursive: true });
  const privateFile = path.join(process.env.DSH_HOME, ".credentials.yaml");
  fs.writeFileSync(privateFile, "fixture credential store");
  fs.linkSync(privateFile, path.join(root, "profile-hardlink"));
  for (const ref of [
    "profile-hardlink",
    "../outside",
    ".git/config",
    path.join(root, "notes.txt"),
    { kind: "directory", path: "..", label: "outside" },
    { ...selection, range: { startLine: 1 } },
    { ...selection, text: "字".repeat(6000) },
  ]) {
    await assert.rejects(req("prompt", { session: id, text: "bad reference", context: [ref] }));
  }
  assert.deepEqual((await req("state")).history, []);
  await assert.rejects(req("prompt", { session: id, text: "/plan example" }), /只读/);
  await assert.rejects(
    req("prompt", {
      session: id,
      text: "invalid attachment",
      attachments: [{ name: "../outside.txt", mimeType: "text/plain", data: "Cg==" }],
    }),
    /附件格式/,
  );
  const context = [{ kind: "directory", path: ".", label: "Project" }, selection];
  await req("prompt", { session: id, text: "echo context", context });
  const { all } = await ready(req, id);
  const blocks = JSON.parse(
    all.find((e) => e.update?.content?.type === "text").update.content.text,
  );
  assert.deepEqual(blocks, [
    { type: "text", text: "echo context" },
    { type: "resource_link", name: path.basename(root), uri: pathToFileURL(root).href + "/" },
    { type: "text", text: "Selected text from notes.txt:2:1-3:1:\n  unsaved text\n" },
  ]);
  assert.deepEqual(all.find((e) => e.type === "user").context, context);
  await req("prompt", { session: id, text: "crash" });
  const exited = await until(req, id, (s) => s.state === "exited");
  assert.match(exited.summary.error, /退出码 3/);
});
test("legacy desktop resume keeps transcript readable, drops open prompts and requires a new host permission decision", async (t) => {
  const { make, base, config } = fixture(t),
    req = make(),
    { id } = await req("create");
  await ready(req, id);
  await req("prompt", { session: id, text: "historic turn" });
  await ready(req, id);
  await req("close", { session: id });
  const dir = path.join(base, "state/texsys/agent-sessions");
  const index = path.join(dir, "index.json");
  const data = JSON.parse(fs.readFileSync(index));
  delete data.sessions[id].permissionHost;
  data.sessions[id].mode = "full";
  data.sessions[id].permissionMode = "full";
  fs.writeFileSync(index, JSON.stringify(data));
  fs.appendFileSync(
    path.join(dir, id + ".jsonl"),
    '{"type":"permission","key":"dangling"}\nnot json\n',
  );
  const cfg = JSON.parse(fs.readFileSync(config));
  cfg.agents["deepseek-harness"].env.NO_RESUME = "1";
  fs.writeFileSync(config, JSON.stringify(cfg));
  const second = make();
  assert.equal((await second("state")).history[0].live, false);
  assert.equal((await second("resume", { session: id })).mode, "agent");
  const { summary, all } = await until(second, id, (s) => s.state === "error");
  assert.match(summary.error, /恢复.*session\/resume/);
  assert.ok(all.some((e) => e.type === "history"));
  assert.ok(all.some((e) => e.type === "user" && e.text === "historic turn"));
  assert.ok(!all.some((e) => e.key === "dangling"));
  await assert.rejects(
    second("prompt", { session: id, text: "cannot send" }),
    (e) => e.status === 409,
  );
  await second("deleteHistory", { session: id });
  assert.equal(fs.existsSync(path.join(dir, id + ".jsonl")), false);
  await assert.rejects(second("resume", { session: id }));
  await assert.rejects(second("deleteHistory", { session: "../index" }), /标识无效/);
});
test("oversized histories stop growing and storage errors leave active Agent turns available", async (t) => {
  const { make, base } = fixture(t),
    req = make(),
    { id } = await req("create");
  await ready(req, id);
  await req("prompt", { session: id, text: "first" });
  await ready(req, id);
  const dir = path.join(base, "state/texsys/agent-sessions"),
    log = path.join(dir, id + ".jsonl");
  const limit = 16 * 1024 * 1024;
  fs.truncateSync(log, limit);
  await req("prompt", { session: id, text: "capped" });
  await ready(req, id);
  assert.equal(fs.statSync(log).size, limit);
  fs.renameSync(dir, dir + "-old");
  fs.writeFileSync(dir, "stored elsewhere");
  await req("prompt", { session: id, text: "still works" });
  const { all } = await ready(req, id);
  assert.ok(all.some((e) => e.text === "still works"));
  assert.ok((await req("state")).diagnostics.some((d) => d.includes("历史")));
});
test("desktop/acp profile layers preserve local routes, filter unavailable providers and keep credentials private", async (t) => {
  const { base } = fixture(t),
    home = process.env.DSH_HOME;
  const write = (file, text) => {
    fs.mkdirSync(path.dirname(file), { recursive: true });
    fs.writeFileSync(file, text);
  };
  const json = (file, data) => write(file, JSON.stringify(data));
  const executable = path.join(base, "dsh");
  write(executable, "");
  json(path.join(base, "node_modules/@deepseek-ai/dsh-llm-pi-ai/package.json"), {});
  const builtin = path.join(base, "node_modules/@earendil-works/pi-ai");
  json(path.join(builtin, "package.json"), { type: "module" });
  write(
    path.join(builtin, "dist/providers/all.js"),
    'export const getBuiltinModels = (id) => id === "coding" ? [{ id:"builtin", reasoning:true, levels:["low","high"] }] : [];',
  );
  write(
    path.join(builtin, "dist/models.js"),
    "export const getSupportedThinkingLevels = (model) => model.levels;",
  );
  json(path.join(home, ".credentials.yaml"), {
    refs: { STUDIO_FIXTURE_KEY: "sample-only-secret-value" },
  });
  json(path.join(home, "settings.yaml"), {
    "llm-pi-ai": {
      providers: {
        local: {
          apiKeyEnv: "STUDIO_FIXTURE_KEY",
          baseURL: "http://127.0.0.1:3425/v1",
          models: [
            {
              id: "local-model",
              contextWindow: 1000000,
              reasoningEfforts: { off: null, low: "low", high: "high" },
            },
          ],
        },
        coding: { displayName: "Coding" },
      },
    },
  });
  const desktop = path.join(home, "profiles/desktop/cordis.patch.yml");
  json(desktop, [
    {
      id: "llm-pi-ai",
      config: {
        providers: {
          proxy: { apiKeyEnv: "STUDIO_FIXTURE_KEY", models: [{ id: "second" }] },
          unavailable: { apiKeyEnv: "UNCONFIGURED_TEST_KEY", models: [{ id: "hidden" }] },
        },
      },
    },
  ]);
  json(path.join(home, "profiles/acp/cordis.patch.yml"), [
    { id: "agent-default-model", config: { provider: "proxy", model: "second" } },
  ]);
  const data = await loadDshProfile(executable, path.join(base, "patches"), { DSH_HOME: home });
  assert.deepEqual(data.defaultRoute, { provider: "proxy", model: "second" });
  assert.deepEqual(
    data.configOptions[0].options.map((g) => g.group),
    ["local", "coding", "proxy"],
  );
  assert.equal(data.modelMeta['["local","local-model"]'].contextWindow, 1000000);
  assert.deepEqual(data.modelMeta['["coding","builtin"]'].efforts, ["", "low", "high"]);
  assert.ok(!JSON.stringify(data).includes("sample-only-secret-value"));
  const ask = fs.readFileSync(data.patches.ask, "utf8");
  assert.ok(!ask.includes("sample-only-secret-value"));
  const patch = JSON.parse(ask);
  assert.equal(
    patch.find((e) => e.id === "llm-pi-ai").config.providers.local.baseURL,
    "http://127.0.0.1:3425/v1",
  );
  assert.equal(patch.find((e) => e.id === "tool-fs").config.write, false);
  assert.equal(patch.find((e) => e.id === "tool-bash").disabled, true);
  const team = JSON.parse(fs.readFileSync(data.patches.team));
  assert.ok(team.some((e) => e.insert?.some((p) => p.id === "agent-team")));
});
test("agent.state pre-warms a standby DSH process and agent.create claims it without re-spawning", async (t) => {
  const { make, base, config } = fixture(t);
  const spawnLog = path.join(base, "spawns.log");
  const executable = path.join(base, "dsh");
  fs.writeFileSync(
    executable,
    "#!" +
      process.execPath +
      `\nimport fs from "node:fs";\nfs.appendFileSync(${JSON.stringify(spawnLog)}, process.pid + "\\n");\nvoid import(` +
      JSON.stringify(new URL("./fixtures/acp-peer.mjs", import.meta.url).href) +
      ");\n",
    { mode: 0o700 },
  );
  fs.writeFileSync(
    config,
    JSON.stringify({
      agents: { "deepseek-harness": { command: [executable, "--profile", "acp"] } },
    }),
  );
  const req = make();
  await req("state");
  const deadline = Date.now() + 5000;
  while (!fs.existsSync(spawnLog) && Date.now() < deadline)
    await new Promise((r) => setTimeout(r, 20));
  const before = fs.readFileSync(spawnLog, "utf8").trim().split("\n").filter(Boolean);
  assert.equal(before.length, 1);
  const { id } = await req("create");
  await ready(req, id);
  const after = fs.readFileSync(spawnLog, "utf8").trim().split("\n").filter(Boolean);
  assert.deepEqual(after, before);
});
