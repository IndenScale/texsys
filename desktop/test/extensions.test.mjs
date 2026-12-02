import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync } from "node:fs";
import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { handleExtensions } from "../main/extensions.mjs";

const venvPython = path.join(
  fileURLToPath(new URL("../..", import.meta.url)),
  ".venv",
  process.platform === "win32" ? "Scripts" : "bin",
  process.platform === "win32" ? "python.exe" : "python",
);

function archive(files) {
  const source = [
    "import io, json, sys, zipfile",
    "buf = io.BytesIO()",
    "with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as out:",
    "  for name, content in json.load(sys.stdin).items(): out.writestr(name, content)",
    "sys.stdout.buffer.write(buf.getvalue())",
  ].join("\n");
  const pythonBin = process.env.TEXSYS_PYTHON ?? (existsSync(venvPython) ? venvPython : "python3");
  return execFileSync(pythonBin, ["-I", "-c", source], {
    input: JSON.stringify(files),
  });
}

test("Open VSX delivers verified declarative snippets, preserving existing installation on update failure", async (t) => {
  const data = await fs.mkdtemp(path.join(os.tmpdir(), "tex-studio-vsix-"));
  t.after(() => fs.rm(data, { recursive: true, force: true }));
  const original = process.env.XDG_DATA_HOME;
  process.env.XDG_DATA_HOME = data;
  t.after(() => {
    if (original === undefined) delete process.env.XDG_DATA_HOME;
    else process.env.XDG_DATA_HOME = original;
  });
  const root = path.join(data, "one"),
    other = path.join(data, "two");
  await fs.mkdir(root);
  await fs.mkdir(other);
  const base = "https://open-vsx.org/api/Test/Markdown";
  let version = "1.0.0",
    digest = null;
  const manifest = () => ({
    publisher: "Test",
    name: "Markdown",
    version,
    contributes: { snippets: [{ language: "markdown", path: "./snippets.json" }] },
  });
  const snippets = '{// memo\n"Todo":{"prefix":["todo","task"],"body":["- [ ] ${1:text}","$0"]},}';
  const pack = () =>
    archive({
      "extension/package.json": JSON.stringify(manifest()),
      "extension/snippets.json": snippets,
    });
  let payload = pack(),
    reads = [];
  t.mock.method(globalThis, "fetch", async (target, options) => {
    const url = new URL(target);
    assert.equal(url.hostname, "open-vsx.org");
    assert.equal(options.redirect, "manual");
    reads.push(url.pathname);
    if (url.pathname.endsWith("/package.json")) return Response.json(manifest());
    if (url.pathname.endsWith(".vsix")) return new Response(payload);
    if (url.pathname.endsWith(".sha256"))
      return digest ? new Response(digest) : new Response(null, { status: 404 });
    return Response.json({
      namespace: "Test",
      name: "Markdown",
      version,
      categories: ["Snippets"],
      files: {
        manifest: base + "/package.json",
        download: base + "/test.vsix",
        sha256: base + "/test.sha256",
        readme: base + "/README.md",
      },
    });
  });
  const change = (body) => handleExtensions({ root }, "extensions.change", {}, body);
  const q = { id: "Test.Markdown", version };
  const detail = await handleExtensions({ root }, "extensions.detail", q);
  assert.equal(detail.readme, base + "/README.md");
  assert.equal(reads.length, 1);
  assert.equal(
    (await handleExtensions({ root }, "extensions.compatibility", q)).compatibility,
    "snippets",
  );
  assert.equal(reads.length, 2);
  let state = await change({ ...q, action: "install", autoUpdate: false });
  assert.deepEqual(state.installed[0].snippets[0], {
    name: "Todo",
    prefixes: ["todo", "task"],
    languages: ["markdown"],
    description: "",
    body: "- [ ] ${1:text}\n$0",
  });
  await change({ ...q, action: "enable", scope: "workspace", enabled: false });
  assert.equal(
    (await handleExtensions({ root: other }, "extensions.state")).installed[0].enabled,
    true,
  );
  version = "1.1.0";
  payload = pack();
  digest = "0".repeat(64);
  const update = { ...q, version, action: "install", previousVersion: "1.0.0" };
  await assert.rejects(change(update), /SHA-256/);
  assert.equal(
    (await handleExtensions({ root }, "extensions.state")).installed[0].version,
    "1.0.0",
  );
  digest = createHash("sha256").update(payload).digest("hex");
  state = await change(update);
  assert.deepEqual(state.installed[0].snippets, []);
  assert.equal(state.installed[0].autoUpdate, false);
  await assert.rejects(change(update), { status: 409 });
  assert.equal(reads.filter((p) => p.endsWith("/package.json")).length, 2);
  const executable = { ...manifest(), main: "./extension.js" };
  payload = archive({
    "extension/package.json": JSON.stringify(executable),
    "extension/snippets.json": snippets,
  });
  digest = null;
  await assert.rejects(change({ ...update, previousVersion: version }), /能力不符/);
  assert.equal((await change({ ...q, action: "uninstall" })).installed.length, 0);
});

test("Open VSX bounds redirects and response bytes and validates category search", async (t) => {
  const reads = [];
  t.mock.method(globalThis, "fetch", async (url) => {
    reads.push(new URL(url));
    if (reads.length === 1) return Response.json({ extensions: [], totalSize: 0 });
    if (reads.length === 2)
      return new Response(null, {
        status: 302,
        headers: { location: "https://unrelated.example/private" },
      });
    return new Response(Buffer.alloc(1024 * 1024 + 1));
  });
  const query = { q: '@category:"Extension Packs" rust', offset: "24", sort: "downloadCount" };
  assert.deepEqual(await handleExtensions({}, "extensions.search", query), { items: [], total: 0 });
  assert.deepEqual(Object.fromEntries(reads[0].searchParams), {
    offset: "24",
    size: "24",
    category: "Extension Packs",
    query: "rust",
    sortBy: "downloadCount",
    sortOrder: "desc",
  });
  await assert.rejects(
    handleExtensions({}, "extensions.search", { q: '@category:"Patch' }),
    /类别筛选格式无效/,
  );
  await assert.rejects(handleExtensions({}, "extensions.search", query), /未知的下载地址/);
  assert.equal(reads.length, 2);
  await assert.rejects(handleExtensions({}, "extensions.search", query), /大小限制/);
});

test("project recommendations preserve JSONC, unrelated metadata and workspace file permissions", async (t) => {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), "tex-studio-recommend-"));
  t.after(() => fs.rm(root, { recursive: true, force: true }));
  const ctx = { root };
  const add = (id) => handleExtensions(ctx, "extensions.recommend", {}, { id });
  await add("New.Extension");
  const config = path.join(root, ".vscode/extensions.json");
  assert.deepEqual(JSON.parse(await fs.readFile(config, "utf8")).recommendations, [
    "new.extension",
  ]);
  const fixture =
    '{"unwantedRecommendations":["a.b"],\n"recommendations":[\n    // note\n    "Old.Extension",\n],}';
  await fs.writeFile(config, fixture);
  await add("New.Extension");
  await add("NEW.EXTENSION");
  const text = await fs.readFile(config, "utf8");
  assert.ok(text.includes('    // note\n    "Old.Extension",'));
  assert.equal(text.match(/"new.extension"/g).length, 1);
  assert.deepEqual((await handleExtensions(ctx, "extensions.recommendations")).workspace, [
    "new.extension",
    "Old.Extension",
  ]);
  await fs.unlink(config);
  await fs.symlink(path.join(root, "texsys.toml"), config);
  await assert.rejects(add("New.Extension"), /符号链接/);
});
