import test from "node:test";
import assert from "node:assert/strict";
import { execFile } from "node:child_process";
import { promisify } from "node:util";
import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { handleFiles, readFile, changeFile, MAX_TEXT, sha } from "../main/files.mjs";
import { handleSearch } from "../main/search.mjs";
import { handleGit, stagedCommitDiff } from "../main/git.mjs";
import { handleTerminal, openPty } from "../main/terminal.mjs";

const run = promisify(execFile);
async function workspace(t) {
  const root = await fs.realpath(
    await fs.mkdtemp(path.join(os.tmpdir(), "texsys-desktop-services-")),
  );
  t.after(() => fs.rm(root, { recursive: true, force: true }));
  return { root, build: "output/generated" };
}
function file(ctx, relative) {
  return path.join(ctx.root, relative);
}
const disk = (ctx, name) => fs.readFile(file(ctx, name), "utf8");
async function put(ctx, name, content) {
  await fs.mkdir(path.dirname(file(ctx, name)), { recursive: true });
  await fs.writeFile(file(ctx, name), content);
}
const git = (ctx, ...args) =>
  run("git", ["-C", ctx.root, ...args], { encoding: "utf8" }).then(({ stdout }) =>
    stdout.trimEnd(),
  );
const status = (ctx, scope) => handleGit(ctx, "git.status", scope ? { scope } : {});
async function action(ctx, op, props = {}) {
  return handleGit(
    ctx,
    "git.change",
    {},
    { action: op, snapshot: (await status(ctx, props.scope)).snapshot, ...props },
  );
}
async function repo(t, initial = true) {
  const ctx = await workspace(t);
  await git(ctx, "init", "-b", "main");
  await git(ctx, "config", "user.name", "Studio Test");
  await git(ctx, "config", "user.email", "studio@example.invalid");
  if (initial) {
    await put(ctx, "model.txt", "baseline\n");
    await git(ctx, "add", "--", "model.txt");
    await git(ctx, "commit", "-m", "baseline");
  }
  return ctx;
}
test("public filesystem listing is scoped and compact searches do not invoke project previews", async (t) => {
  const ctx = await workspace(t);
  await put(
    ctx,
    ".vscode/settings.json",
    '{ /* workspace */ "files.exclude":{"**/node_modules":false,"**/*.tmp":true,},}',
  );
  for (const name of [
    "node_modules/keep",
    "cache.tmp",
    "output/generated/x.json",
    "output/generated/runs/private",
    "output/generated/.cache/secret",
    ".git/config",
    "src/normal",
  ])
    await put(ctx, name, "x");
  await fs.symlink(file(ctx, "src"), file(ctx, "alias"));
  await fs.mkdir(file(ctx, "empty"));
  let reads = 0;
  ctx.domain = async (method, { paths }) => {
    assert.deepEqual(paths, ["output/generated/x.json"]);
    assert.equal(method, "domain.fileMetadata");
    reads++;
    return {
      entries: {
        "output/generated/x.json": {
          artifact: { digest: "sha256:" + sha("x") },
          preview: { kind: "diagram" },
        },
      },
    };
  };
  const compact = await handleFiles(ctx, "files.list", { compact: "1" });
  assert.equal(reads, 0);
  assert(compact.directories.includes("empty"));
  const paths = compact.files.map((e) => e.path);
  assert(paths.includes("node_modules/keep"));
  assert(paths.includes("src/normal"));
  assert(!paths.includes("cache.tmp"));
  assert(
    !paths.some(
      (p) =>
        p.startsWith(".git") ||
        p.includes("private") ||
        p.includes("secret") ||
        p.startsWith("alias"),
    ),
  );
  assert.deepEqual(
    await handleFiles(ctx, "files.list", { compact: "1", revision: compact.poll_revision }),
    { status: "unchanged", poll_revision: compact.poll_revision },
  );
  assert.equal(
    (await readFile(ctx, "output/generated/x.json")).artifact.digest,
    "sha256:" + sha("x"),
  );
  await put(ctx, "output/generated/x.json", "changed");
  assert.equal((await readFile(ctx, "output/generated/x.json")).artifact, undefined);
  assert.equal((await readFile(ctx, "src/normal")).content, "x");
  assert.equal(reads, 2);
  for (const bad of [
    "../other",
    ".git/config",
    "output/generated/.cache/secret",
    "alias/normal",
    ctx.root,
    "output/generated/runs/private",
  ])
    await assert.rejects(readFile(ctx, bad));
  let revealed;
  ctx.reveal = (path) => {
    revealed = path;
  };
  assert.deepEqual(await handleFiles(ctx, "files.reveal", {}, { path: "src/normal" }), {
    ok: true,
  });
  assert.equal(revealed, file(ctx, "src/normal"));
  await assert.rejects(handleFiles(ctx, "files.reveal", {}, { path: "empty" }));
});
test("create/save/rename/delete preserve bytes, versions, no-clobber and empty-directory rules", async (t) => {
  const ctx = await workspace(t);
  const created = await changeFile(ctx, {
    action: "create_text",
    path: "test",
    encoding: "utf8bom",
    lineEnding: "CRLF",
    content: "a\nb",
  });
  assert.equal(await disk(ctx, "test"), "\ufeffa\r\nb");
  assert.equal(created.content, "a\nb");
  await assert.rejects(changeFile(ctx, { action: "create_text", path: "test", content: "lost" }), {
    status: 409,
  });
  const req = { action: "save", path: "test", version: created.version };
  const both = await Promise.allSettled([
    changeFile(ctx, { ...req, content: "left" }),
    changeFile(ctx, { ...req, content: "right" }),
  ]);
  assert.equal(both.filter((r) => r.status === "fulfilled").length, 1);
  assert.equal(both.find((r) => r.status === "rejected").reason.status, 409);
  await put(ctx, "test", "mixed\r\nmixed\n");
  const mixed = await readFile(ctx, "test");
  const saved = await changeFile(ctx, {
    ...req,
    version: mixed.version,
    content: mixed.content,
    encoding: "utf8bom",
  });
  assert.equal(await disk(ctx, "test"), "\ufeffmixed\r\nmixed\n");
  const renamed = await changeFile(ctx, {
    action: "rename",
    path: "test",
    target: "renamed",
    version: saved.version,
  });
  assert.equal(renamed.action, "rename");
  await assert.rejects(fs.stat(file(ctx, "test")));
  await changeFile(ctx, { action: "mkdir", path: "empty" });
  await changeFile(ctx, { action: "rename", path: "empty", target: "folder" });
  await changeFile(ctx, { action: "create", path: "folder/test" });
  await assert.rejects(changeFile(ctx, { action: "delete", path: "folder" }), /空文件夹/);
  await changeFile(ctx, { action: "delete", path: "renamed", version: saved.version });
  await put(ctx, "big", Buffer.alloc(MAX_TEXT + 1));
  const big = await readFile(ctx, "big");
  const stat = await fs.stat(file(ctx, "big"), { bigint: true });
  assert.equal(
    big.version,
    "stat:" + sha("(" + [stat.ino, stat.size, stat.mtimeNs, stat.ctimeNs].join(", ") + ")"),
  );
  assert(!big.previewable);
  await changeFile(ctx, { action: "delete", path: "big", version: big.version });
  await put(ctx, "bad.bin", Buffer.from([255, 0]));
  assert(!(await readFile(ctx, "bad.bin")).previewable);
});
test("raw artifact bytes remain within the build tree and symlinks cannot cross it", async (t) => {
  const ctx = await workspace(t);
  await put(ctx, "output/generated/studio/jobs/one/worker.log", "log\n");
  await put(ctx, "secret.txt", "s");
  await fs.symlink(file(ctx, "secret.txt"), file(ctx, "output/generated/link.txt"));
  const log = await handleFiles(ctx, "artifacts.read", {
    path: "output/generated/studio/jobs/one/worker.log",
  });
  assert.equal(new TextDecoder().decode(log.bytes), "log\n");
  await assert.rejects(handleFiles(ctx, "artifacts.read", { path: "secret.txt" }));
  await assert.rejects(handleFiles(ctx, "artifacts.read", { path: "output/generated/link.txt" }));
});

test("search groups Unicode columns, respects filters and bounds regex execution", async (t) => {
  const ctx = await workspace(t);
  await put(ctx, "src/test.md", "😀 test tests/test_code test\nP-01 P-02");
  await put(ctx, "out.json", "test");
  const find = (q, settings = {}) => handleSearch(ctx, "search.query", { q, ...settings });
  const results = await find("test", { include: "src/*", exclude: "*.json" });
  assert.equal(results.lines.length, 1);
  assert.deepEqual(
    results.matches.map((m) => m.column),
    [3, 8, 14, 24],
  );
  assert.equal((await find("test", { include: "*.md", word: "true" })).matches.length, 2);
  assert.equal((await find("^|$", { regex: "true" })).matches.length, 0);
  await assert.rejects(find("[", { regex: "true" }), /正则/);
  await put(ctx, "slow", "a".repeat(15000) + "!");
  await assert.rejects(find("(a+)+$", { regex: "true" }), /正则搜索超过/);
  assert.equal((await find("!")).matches.length, 1);
});
test("replacement previews reject scope/content drift and retain named captures and file format", async (t) => {
  const ctx = await workspace(t);
  await put(ctx, "a", "\ufeffP-01 P-22\r\n");
  const request = { query: "P-(?P<id>\\d+)", replacement: "Pump-\x24{id}", regex: true };
  const replace = (body) => handleSearch(ctx, "search.replace", {}, body);
  const plan = await replace(request);
  const other = await workspace(t);
  await put(other, "a", "\ufeffP-01 P-22\r\n");
  await assert.rejects(
    handleSearch(other, "search.replace", {}, { ...request, snapshot: plan.snapshot, apply: true }),
    { status: 409 },
  );
  assert.equal(plan.count, 2);
  assert.equal(plan.changes[0].content, undefined);
  assert.equal(await disk(ctx, "a"), "\ufeffP-01 P-22\r\n");
  await put(ctx, "b", "P-88");
  await assert.rejects(replace({ ...request, snapshot: plan.snapshot, apply: true }), {
    status: 409,
  });
  assert.equal(await disk(ctx, "a"), "\ufeffP-01 P-22\r\n");
  const scoped = { ...request, paths: ["a"] };
  const current = await replace(scoped);
  const applied = await replace({ ...scoped, snapshot: current.snapshot, apply: true });
  assert.deepEqual(applied.applied, ["a"]);
  assert.equal(await disk(ctx, "a"), "\ufeffPump-01 Pump-22\r\n");
  assert.equal(await disk(ctx, "b"), "P-88");
  await put(ctx, "many", "a ".repeat(1001));
  const search = await handleSearch(ctx, "search.query", { q: "a", include: "many" });
  assert.equal(search.truncated, false);
  assert.equal(search.matches.length, 1001);
  const bigPlan = await replace({ query: "a", replacement: "b", paths: ["many"] });
  assert.equal(bigPlan.count, 1001);
});
test("Git snapshot protects index/worktree, scopes nested project and enforces distribution exclusions", async (t) => {
  const ctx = await repo(t);
  await put(ctx, "nested/sample.txt", "mine");
  const nested = { root: file(ctx, "nested"), build: "build" };
  await put(ctx, "model.txt", "outside");
  assert.deepEqual(
    (await status(nested)).entries.map((e) => e.path),
    ["sample.txt"],
  );
  const wide = await status(nested, "repository");
  assert.equal(wide.project_prefix, "nested");
  assert.equal(wide.entries.length, 2);
  const stale = (await status(nested)).snapshot;
  await put(ctx, "nested/sample.txt", "changed");
  await assert.rejects(
    handleGit(nested, "git.change", {}, { action: "stage", path: "sample.txt", snapshot: stale }),
    { status: 409 },
  );
  await action(nested, "stage_all");
  assert.match(
    (await handleGit(nested, "git.diff", { path: "sample.txt", staged: "true" })).content,
    /changed/,
  );
  const selected = (await status(nested)).snapshot;
  assert.match(await stagedCommitDiff(nested.root, nested.build, selected), /changed/);
  await git(ctx, "add", "model.txt");
  await assert.rejects(action(nested, "commit", { message: "isolated" }), /以外/);
  await assert.rejects(
    stagedCommitDiff(nested.root, nested.build, (await status(nested)).snapshot),
    /以外/,
  );
  await git(ctx, "reset", "-q", "HEAD", "--", "model.txt");
  await git(ctx, "update-index", "--split-index");
  assert.match(
    await stagedCommitDiff(nested.root, nested.build, (await status(nested)).snapshot),
    /changed/,
  );
  await action(nested, "commit", { message: "isolated" });
  for (const bad of [".env", "secret.key", "refs/reference.txt", "plant.pdf"]) {
    await put(nested, bad, "value");
    await assert.rejects(action(nested, "stage", { path: bad }), /禁止提交/);
    await git(nested, "add", "--", bad);
    await assert.rejects(
      stagedCommitDiff(nested.root, nested.build, (await status(nested)).snapshot),
      /禁止提交/,
    );
    await git(nested, "reset", "-q", "HEAD", "--", bad);
  }
});
test("Git handles unborn repositories, literal paths, first-parent history and manifest-checked branches", async (t) => {
  const ctx = await repo(t, false);
  const name = ":(glob)*literal";
  await put(ctx, name, "one");
  await action(ctx, "stage", { path: name });
  assert.match(await stagedCommitDiff(ctx.root, ctx.build, (await status(ctx)).snapshot), /one/);
  await put(ctx, name, "two");
  await action(ctx, "unstage", { path: name });
  assert.equal(await disk(ctx, name), "two");
  await action(ctx, "stage_all");
  await action(ctx, "commit", { message: "initial" });
  await put(ctx, "texsys.toml", "name='test'");
  await git(ctx, "add", "texsys.toml");
  await git(ctx, "commit", "-m", "manifest");
  await git(ctx, "branch", "feature");
  await put(ctx, name, "three");
  await action(ctx, "stage_all");
  await action(ctx, "commit", { message: "update" });
  const listing = await handleGit(ctx, "git.branches", {});
  const target = listing.refs.find((r) => r.name === "feature");
  const body = { action: "checkout", head: listing.head, ref: target.ref, commit: target.commit };
  let seen;
  ctx.domain = async (method, params) => {
    assert.equal(method, "domain.validateCheckout");
    seen = params.manifest;
  };
  const checkout = await handleGit(ctx, "git.checkout", {}, body);
  assert.equal(checkout.name, "feature");
  assert.equal(seen, "name='test'");
  assert.equal(await disk(ctx, name), "two");
  await assert.rejects(handleGit(ctx, "git.checkout", {}, body), { status: 409 });
  const history = await handleGit(ctx, "git.history", { limit: "1" });
  assert(history.truncated);
  assert.equal(history.commits.length, 1);
  const byFile = await handleGit(ctx, "git.history", { path: "texsys.toml" });
  assert.equal(byFile.commits.length, 1);
  assert.match(
    (await handleGit(ctx, "git.commitDiff", { id: byFile.commits[0].id, path: "texsys.toml" }))
      .content,
    /name='test'/,
  );
  await fs.rename(file(ctx, "texsys.toml"), file(ctx, "new.toml"));
  await git(ctx, "add", "-A");
  assert(
    (await status(ctx)).entries.some((e) => e.path === "new.toml" && e.original === "texsys.toml"),
  );
});
test("single commands retain scoped cwd and previous directory independently of an interactive PTY", async (t) => {
  const ctx = await repo(t);
  await put(ctx, "nested/keep", "a");
  const nested = { root: file(ctx, "nested") };
  const parent = await handleTerminal(nested, "terminal.run", {}, { command: "cd .." });
  assert.equal(parent.cwd, ctx.root);
  const back = await handleTerminal(
    nested,
    "terminal.run",
    {},
    { cwd: parent.cwd, previousCwd: nested.root, command: "cd -" },
  );
  assert.equal(back.cwd, nested.root);
  const blocked = await handleTerminal(nested, "terminal.run", {}, { command: "cd ../.." });
  assert(blocked.directoryBlocked);
  assert.equal(blocked.code, 1);
});

for (const shell of ["bash", "zsh"]) {
  test(
    "real " + shell + " PTY retains session state, receives size and reaps background jobs",
    { timeout: 15000, skip: !["darwin", "linux"].includes(process.platform) },
    async (t) => {
      if (!(await fs.stat("/bin/" + shell).catch(() => null)))
        return t.skip(shell + " unavailable");
      const ctx = await workspace(t);
      const originalHome = process.env.HOME;
      const originalZdot = process.env.ZDOTDIR;
      process.env.HOME = ctx.root;
      delete process.env.ZDOTDIR;
      t.after(() => {
        if (originalHome) process.env.HOME = originalHome;
        else delete process.env.HOME;
        if (originalZdot) process.env.ZDOTDIR = originalZdot;
        else delete process.env.ZDOTDIR;
      });
      await put(ctx, ".bashrc", "set +H\n");
      await put(ctx, ".zshrc", "unsetopt BANG_HIST\n");
      let output = "",
        ready,
        terminal;
      const events = [];
      terminal = await openPty(ctx, { shell, cols: 80, rows: 24 }, (event) => {
        events.push(event.type);
        if (event.type === "ready") ready = event;
        if (event.type === "data") {
          output += Buffer.from(event.bytes).toString();
          terminal.ack(event.bytes.length);
        }
      });
      t.after(() => terminal.close());
      const wait = async (pattern) => {
        for (let i = 0; i < 150; i++) {
          const match = pattern.exec(output);
          if (match) return match;
          await new Promise((resolve) => setTimeout(resolve, 30));
        }
        throw new Error("Missing terminal output " + JSON.stringify(output.slice(-200)));
      };
      await wait(/texsys-command-done/);
      assert.equal(ready.cwd, ctx.root);
      terminal.resize(92, 28);
      terminal.write(
        Buffer.from(
          "test -t 0 && : </dev/tty && export STUDIO_RESULT=interactive && printf '%s:%s\\n' tty \"$STUDIO_RESULT\"; stty size\r",
        ),
      );
      await wait(/tty:interactive\r\n/);
      await wait(/28 92\r\n/);
      terminal.write(
        Buffer.from("sleep 50 & printf 'child:%s\\n' \"$!\"; printf 'wait%s\\n' ing; sleep 50\r"),
      );
      const pid = Number((await wait(/child:(\d+)\r\n/))[1]);
      await wait(/waiting\r\n/);
      terminal.write(Uint8Array.of(3));
      await terminal.close();
      const current = await run("/bin/ps", ["-o", "stat=", "-p", String(pid)]).then(
        ({ stdout }) => stdout.trim(),
        () => "",
      );
      assert(!current || current.startsWith("Z"));
      assert.equal(events[0], "ready");
    },
  );
}
test(
  "PTY menu commands have their own tty and deliver exit after final bytes",
  { timeout: 6000, skip: !["linux", "darwin"].includes(process.platform) },
  async (t) => {
    const ctx = await workspace(t);
    let finish,
      output = "",
      terminal;
    const done = new Promise((resolve) => {
      finish = resolve;
    });
    terminal = await openPty(
      ctx,
      {
        shell: "bash",
        cols: 90,
        rows: 27,
        command: "test -t 0 && : </dev/tty && stty size; exit 7",
      },
      (event) => {
        if (event.type === "data") {
          output += Buffer.from(event.bytes).toString();
          terminal.ack(event.bytes.length);
        }
        if (event.type === "exit") finish(event.code);
      },
    );
    t.after(() => terminal.close());
    assert.equal(await done, 7);
    assert.match(output, /27 90/);
  },
);

test(
  "openPty works without an open workspace folder and defaults cwd to home directory",
  { timeout: 10000, skip: !["linux", "darwin"].includes(process.platform) },
  async (t) => {
    const fakeHome = await fs.realpath(
      await fs.mkdtemp(path.join(os.tmpdir(), "texsys-empty-pty-home-")),
    );
    const originalHome = process.env.HOME;
    process.env.HOME = fakeHome;
    t.after(async () => {
      if (originalHome !== undefined) process.env.HOME = originalHome;
      else delete process.env.HOME;
      await fs.rm(fakeHome, { recursive: true, force: true });
    });
    let ready,
      finish,
      output = "",
      terminal;
    const done = new Promise((resolve) => {
      finish = resolve;
    });
    terminal = await openPty(
      { root: null },
      {
        shell: "bash",
        cols: 80,
        rows: 24,
        command: "pwd -P; exit 0",
      },
      (event) => {
        if (event.type === "ready") ready = event;
        if (event.type === "data") {
          output += Buffer.from(event.bytes).toString();
          terminal.ack(event.bytes.length);
        }
        if (event.type === "exit") finish(event.code);
      },
    );
    t.after(() => terminal.close());
    assert.equal(await done, 0);
    assert.equal(ready.cwd, fakeHome);
    assert.match(output, new RegExp(fakeHome.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")));
  },
);

test("file listing returns all entries beyond 5000 without truncation and supports on-demand directory loading", async (t) => {
  const ctx = await workspace(t);
  const generated = file(ctx, ctx.build);
  await fs.mkdir(generated, { recursive: true });
  await put(ctx, "src/nested/deep.txt", "deep");
  await put(ctx, "README.md", "root");
  const entries = Array.from({ length: 5001 }, (_, i) => ({
    name: "document-" + i,
    isDirectory: () => true,
    isFile: () => false,
    isSymbolicLink: () => false,
  }));
  const readdir = fs.readdir.bind(fs);
  const visited = [];
  t.mock.method(fs, "readdir", (name, ...args) => {
    visited.push(name);
    if (name === generated) return Promise.resolve(entries);
    if (typeof name === "string" && name.startsWith(generated + path.sep))
      return Promise.resolve([]);
    return readdir(name, ...args);
  });
  const rootOnly = await handleFiles(ctx, "files.list", {
    compact: "1",
    dirs: JSON.stringify([""]),
  });
  assert.equal(rootOnly.truncated, false);
  assert.deepEqual(
    rootOnly.files.map((item) => item.path),
    ["README.md"],
  );
  assert(rootOnly.directories.includes("src"));
  assert(!rootOnly.directories.includes("src/nested"));
  assert(!visited.includes(generated));

  const singleDir = await handleFiles(ctx, "files.list", { compact: "1", dir: "src" });
  assert.equal(singleDir.truncated, false);
  assert.deepEqual(singleDir.directories, ["src/nested"]);
  assert.deepEqual(singleDir.files, []);

  const full = await handleFiles(ctx, "files.list", { compact: "1" });
  assert.equal(full.truncated, false);
  assert(full.directories.length >= 5001);
  assert(full.files.some((item) => item.path === "src/nested/deep.txt"));
});

test("on-demand directory listing expands the build root while keeping private build outputs hidden and protected", async (t) => {
  const ctx = await workspace(t);
  for (const name of [
    `${ctx.build}/build.json`,
    `${ctx.build}/report-a/summary.json`,
    `${ctx.build}/studio/state.json`,
    `${ctx.build}/runs/r1/out.json`,
    `${ctx.build}/dependencies/pkg/index.json`,
    `${ctx.build}/.cache/hidden.json`,
  ])
    await put(ctx, name, "{}");

  const buildDir = await handleFiles(ctx, "files.list", { compact: "1", dir: ctx.build });
  assert.deepEqual(buildDir.directories, [`${ctx.build}/report-a`]);
  assert.deepEqual(
    buildDir.files.map((item) => ({ path: item.path, generated: item.generated })),
    [{ path: `${ctx.build}/build.json`, generated: true }],
  );

  const combined = await handleFiles(ctx, "files.list", {
    compact: "1",
    dirs: JSON.stringify(["", ctx.build, `${ctx.build}/report-a`]),
  });
  assert(combined.directories.includes(`${ctx.build}/report-a`));
  assert(combined.files.some((item) => item.path === `${ctx.build}/report-a/summary.json`));
  assert(
    !combined.directories.some((dir) =>
      [
        `${ctx.build}/studio`,
        `${ctx.build}/runs`,
        `${ctx.build}/dependencies`,
        `${ctx.build}/.cache`,
      ].includes(dir),
    ),
  );

  for (const privateDir of [`${ctx.build}/studio`, `${ctx.build}/runs`, `${ctx.build}/.cache`]) {
    const privateListing = await handleFiles(ctx, "files.list", { compact: "1", dir: privateDir });
    assert.deepEqual(privateListing.directories, []);
    assert.deepEqual(privateListing.files, []);
  }

  await assert.rejects(changeFile(ctx, { action: "delete", path: ctx.build }));
});

test("replacement reports a partial disk failure and preserves untouched documents", async (t) => {
  const ctx = await workspace(t);
  await put(ctx, "a.txt", "test");
  await put(ctx, "b.txt", "test");
  const request = { query: "test", replacement: "new" };
  const { snapshot } = await handleSearch(ctx, "search.replace", {}, request);
  const rename = fs.rename.bind(fs);
  t.mock.method(fs, "rename", (source, destination) => {
    if (destination === file(ctx, "b.txt")) throw new Error("disk failure");
    return rename(source, destination);
  });
  const result = await handleSearch(
    ctx,
    "search.replace",
    {},
    { ...request, apply: true, snapshot },
  );
  assert.deepEqual(result, { complete: false, applied: ["a.txt"], error: "disk failure" });
  assert.equal(await disk(ctx, "a.txt"), "new");
  assert.equal(await disk(ctx, "b.txt"), "test");
});

test(
  "openPty and handleTerminal prefer the workspace .venv/bin over inherited PATH",
  { timeout: 10000, skip: !["linux", "darwin"].includes(process.platform) },
  async (t) => {
    const ctx = await workspace(t);
    const venvBin = path.join(ctx.root, ".venv", "bin");
    await fs.mkdir(venvBin, { recursive: true });
    const fakeTool = path.join(venvBin, "texsys-venv-probe");
    await fs.writeFile(fakeTool, "#!/bin/sh\necho WORKSPACE_VENV_OK\n", { mode: 0o755 });

    const nonInteractive = await handleTerminal(
      ctx,
      "terminal.run",
      {},
      { command: 'command -v texsys-venv-probe && texsys-venv-probe && echo "VENV=$VIRTUAL_ENV"' },
    );
    assert.equal(nonInteractive.code, 0);
    assert.match(nonInteractive.stdout, /WORKSPACE_VENV_OK/);
    assert.ok(nonInteractive.stdout.includes(path.join(ctx.root, ".venv")));

    for (const shell of ["zsh", "bash"]) {
      let finish,
        output = "",
        terminal;
      const done = new Promise((resolve) => {
        finish = resolve;
      });
      terminal = await openPty(
        ctx,
        {
          shell,
          cols: 80,
          rows: 24,
          command: 'texsys-venv-probe && echo "VENV=$VIRTUAL_ENV"; exit 0',
        },
        (event) => {
          if (event.type === "data") {
            output += Buffer.from(event.bytes).toString();
            terminal.ack(event.bytes.length);
          }
          if (event.type === "exit") finish(event.code);
        },
      );
      t.after(() => terminal.close());
      assert.equal(await done, 0, `${shell} PTY command should succeed`);
      assert.match(output, /WORKSPACE_VENV_OK/, `${shell} should find workspace .venv/bin tool`);
      assert.ok(
        output.includes(path.join(ctx.root, ".venv")),
        `${shell} should export workspace VIRTUAL_ENV`,
      );
    }
  },
);
