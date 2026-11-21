import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import os from "node:os";
import http from "node:http";
import { execFileSync } from "node:child_process";
import { once } from "node:events";
import { handleAi } from "../main/ai.mjs";
import { handleGit } from "../main/git.mjs";

async function fixture(t) {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "tex-ai-")),
    base = fs.realpathSync(tmp);
  const original = process.env.XDG_CONFIG_HOME;
  process.env.XDG_CONFIG_HOME = path.join(base, "config");
  const file = path.join(process.env.XDG_CONFIG_HOME, "texsys/studio-ai.json");
  const ctx = { root: path.join(base, "project"), build: "build" };
  fs.mkdirSync(ctx.root);
  const git = (...args) => execFileSync("git", args, { cwd: ctx.root, stdio: "ignore" });
  git("init", "-b", "main");
  const responses = [],
    calls = [];
  const server = http.createServer(async (req, res) => {
    const data = [];
    for await (const chunk of req) data.push(chunk);
    calls.push({
      url: req.url,
      request: JSON.parse(Buffer.concat(data).toString()),
      auth: req.headers.authorization,
    });
    const run = responses.shift();
    if (run) run(res);
    else {
      res.writeHead(200, { "content-type": "application/json" });
      res.end(
        JSON.stringify({
          choices: [{ message: { content: "Staged changes" }, finish_reason: "stop" }],
        }),
      );
    }
  });
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  const settings = {
    mode: "byok",
    model: "test",
    baseUrl: `http://127.0.0.1:${server.address().port}/v1`,
    apiKey: "fixture-key",
  };
  const req = (method, body) => handleAi(ctx, "ai." + method, {}, body);
  const snapshot = async () => (await handleGit(ctx, "git.status")).snapshot;
  const { mode, model, baseUrl } = settings;
  const draft = async (opts = {}) =>
    req("commitMessage", {
      locale: "en",
      destination: { mode, model, baseUrl },
      snapshot: await snapshot(),
      ...opts,
    });
  t.after(async () => {
    server.closeAllConnections();
    await new Promise((resolve) => server.close(resolve));
    if (original === undefined) delete process.env.XDG_CONFIG_HOME;
    else process.env.XDG_CONFIG_HOME = original;
    fs.rmSync(tmp, { recursive: true, force: true });
  });
  return { file, ctx, git, req, settings, calls, responses, draft, snapshot, base };
}
test("AI settings and draft use write-only credentials, staged bytes, and the confirmed destination and Git snapshot", async (t) => {
  const { req, git, ctx, file, settings, calls, responses, draft, snapshot } = await fixture(t);
  const pub = await req("saveSettings", settings);
  assert.deepEqual(pub, {
    mode: settings.mode,
    model: settings.model,
    baseUrl: settings.baseUrl,
    hasApiKey: true,
  });
  assert.equal(fs.statSync(file).mode & 0o777, 0o600);
  await req("test", {});
  assert.equal(calls[0].auth, "Bearer fixture-key");
  fs.writeFileSync(path.join(ctx.root, "note"), "first stage");
  git("add", "note");
  const old = await snapshot();
  fs.writeFileSync(path.join(ctx.root, "note"), "new stage");
  git("add", "note");
  await assert.rejects(draft({ snapshot: old }), (e) => e.status === 409);
  await assert.rejects(
    draft({ destination: { mode: "byoa", model: "new", baseUrl: settings.baseUrl } }),
    (e) => e.status === 409,
  );
  fs.writeFileSync(path.join(ctx.root, "note"), "private unstaged content");
  assert.deepEqual(await draft(), { message: "Staged changes" });
  assert.ok(calls[1].request.messages[1].content.includes("+new stage"));
  assert.ok(!calls[1].request.messages[1].content.includes("private unstaged"));
  responses.push((res) => {
    fs.writeFileSync(path.join(ctx.root, "note"), "racing change");
    git("add", "note");
    res.end(JSON.stringify({ choices: [{ message: { content: "generated" } }] }));
  });
  await assert.rejects(draft(), (e) => e.status === 409);
  git("add", "note");
  fs.writeFileSync(path.join(ctx.root, "large"), "x".repeat(50 * 1024));
  git("add", "large");
  const callCount = calls.length;
  assert.deepEqual(await draft(), { message: "Staged changes" });
  assert.equal(calls.length, callCount + 1);
  assert.ok(calls.at(-1).request.messages[1].content.includes("(truncated)"));
});
test("AI rejects redirects and provider errors without leaking a token, supports BYOA, and protects configuration paths", async (t) => {
  const { req, settings, calls, responses, ctx } = await fixture(t);
  await req("saveSettings", settings);
  responses.push((res) => {
    res.writeHead(307, { location: "/outside" });
    res.end();
  });
  await assert.rejects(req("test", {}), /重定向/);
  assert.equal(calls.length, 1);
  responses.push((res) => {
    res.writeHead(401);
    res.end("fixture-key");
  });
  await assert.rejects(
    req("test", {}),
    (e) => e.message.includes("401") && !e.message.includes("fixture-key"),
  );
  responses.push((res) =>
    res.end(JSON.stringify({ choices: [{ message: { content: "fixture-key" } }] })),
  );
  await assert.rejects(req("test", {}), /未返回可用/);
  for (const bad of [
    "http://elsewhere.invalid",
    "https://user:pass@elsewhere.invalid",
    "https://elsewhere.invalid?secret=x",
  ])
    await assert.rejects(req("saveSettings", { ...settings, baseUrl: bad }));
  await req("saveSettings", { mode: "byoa", baseUrl: settings.baseUrl, model: "agent" });
  assert.equal((await req("settings")).hasApiKey, false);
  await req("test", {});
  assert.equal(calls.at(-1).auth, undefined);
  process.env.XDG_CONFIG_HOME = path.join(ctx.root, "nested");
  await assert.rejects(req("saveSettings", settings), /仓库之外/);
});
test("changing a provider revokes its stored key, staged Git input is required, and disabling AI clears credentials", async (t) => {
  const { req, settings, draft, calls } = await fixture(t);
  const { apiKey, ...provider } = settings;
  assert.equal((await req("settings")).mode, "disabled");
  await req("saveSettings", settings);
  await assert.rejects(draft(), /暂存/);
  assert.deepEqual(calls, []);
  assert.equal((await req("saveSettings", { ...provider, model: "second" })).hasApiKey, true);
  assert.equal((await req("saveSettings", { ...provider, apiKey: "" })).hasApiKey, false);
  await req("saveSettings", { ...provider, apiKey });
  assert.equal(
    (await req("saveSettings", { ...provider, baseUrl: provider.baseUrl + "/different" }))
      .hasApiKey,
    false,
  );
  assert.deepEqual(await req("saveSettings", { mode: "disabled" }), {
    mode: "disabled",
    model: "",
    baseUrl: "",
    hasApiKey: false,
  });
});
