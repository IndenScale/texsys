import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import os from "node:os";
import { fileURLToPath } from "node:url";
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
