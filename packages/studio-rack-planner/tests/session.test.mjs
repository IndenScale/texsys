import test from "node:test";
import assert from "node:assert/strict";
import { build } from "esbuild-wasm";
import { defaults, writeSource } from "../src/texsys_studio_rack_planner/assets/planner.ts";

const { outputFiles } = await build({
  entryPoints: [
    new URL("../src/texsys_studio_rack_planner/assets/session.ts", import.meta.url).pathname,
  ],
  format: "esm",
  bundle: true,
  platform: "browser",
  write: false,
  define: { "process.env.NODE_ENV": '"production"' },
});
const { createSession } = await import(
  "data:text/javascript;base64," + Buffer.from(outputFiles[0].contents).toString("base64")
);
function disk() {
  let file;
  let rev = 0;
  const save = (inputs) =>
    (file = { previewable: true, version: String(++rev), content: writeSource(inputs) });
  const api = async (_path, body) => {
    if (!body) {
      if (!file) throw Object.assign(new Error("Missing project file"), { status: 404 });
      return file;
    }
    if (
      file ? body.action !== "save" || body.version !== file.version : body.action !== "create_text"
    )
      throw Object.assign(new Error("File changed"), { status: 409 });
    return save(JSON.parse(body.content).inputs);
  };
  return { api, save };
}
test("drafts recover per project; external revisions are never replaced by a stale save", async () => {
  const values = new Map();
  Object.defineProperty(globalThis, "localStorage", {
    configurable: true,
    value: {
      getItem: (k) => values.get(k) ?? null,
      setItem: (k, v) => values.set(k, v),
      removeItem: (k) => values.delete(k),
    },
  });
  const a = disk();
  const first = createSession("/project/A");
  await first.load(a.api);
  assert.equal(first.get().status, "ready");
  assert.equal(first.get().saved, undefined);
  await first.save(a.api);
  first.edit({ ...defaults, servers1U: 7 });
  const other = createSession("/project/B");
  await other.load(disk().api);
  assert.equal(other.get().inputs.servers1U, defaults.servers1U);
  const reopened = createSession("/project/A");
  await reopened.load(a.api);
  assert.equal(reopened.get().inputs.servers1U, 7);
  assert.ok(reopened.get().dirty);
  a.save({ ...defaults, servers1U: 11 });
  await assert.rejects(reopened.save(a.api), /File changed/);
  assert.equal(reopened.get().conflict, true);
  assert.equal(reopened.get().error, "rack-source-conflict");
  await assert.rejects(reopened.save(a.api));
  const recovered = createSession("/project/A");
  await recovered.load(a.api);
  assert.ok(recovered.get().conflict);
  assert.equal(recovered.get().inputs.servers1U, 7);
  await assert.rejects(recovered.save(a.api));
  await recovered.load(a.api, true);
  assert.equal(recovered.get().inputs.servers1U, 11);
  assert.equal(recovered.get().dirty, false);
  assert.equal(values.size, 0);
});
test("invalid source and permission failures cannot be saved over", async () => {
  for (const api of [
    async () => ({ previewable: true, version: "x", content: "{}" }),
    async () => {
      throw new Error("Permission denied");
    },
  ]) {
    const session = createSession("/unreadable");
    await session.load(api);
    assert.equal(session.get().status, "failed");
    let writes = 0;
    await assert.rejects(
      session.save(async () => {
        writes++;
      }),
    );
    assert.equal(writes, 0);
  }
});

test("invalid input keeps the last valid elevation and cannot be saved until corrected", async () => {
  const session = createSession("/numeric");
  const store = disk();
  await session.load(store.api);
  session.changeNumber("rackCount", "0");
  assert.equal(session.get().invalidFields.rackCount, "0");
  assert.equal(session.get().inputs.rackCount, 2);
  await assert.rejects(session.save(store.api));
  session.changeNumber("rackCount", "3");
  await session.save(store.api);
  assert.equal(session.get().inputs.rackCount, 3);
  assert.ok(session.get().version);
});

test("read errors retain a recovered draft, allow a non-destructive retry and never imply a conflict", async () => {
  const diskFile = disk(),
    key = "/project/intermittent";
  diskFile.save(defaults);
  const editor = createSession(key);
  await editor.load(diskFile.api);
  editor.edit({ ...defaults, gapU: 2 });
  const reopened = createSession(key);
  const unavailable = async () => {
    throw Object.assign(new Error("Temporary read error"), { status: 503 });
  };
  await reopened.load(unavailable);
  assert.equal(reopened.get().conflict, false);
  assert.equal(reopened.get().readFailed, true);
  assert.equal(reopened.get().inputs.gapU, 2);
  let writes = 0;
  await assert.rejects(
    reopened.save(async () => {
      writes++;
    }),
  );
  assert.equal(writes, 0);
  await reopened.load(diskFile.api);
  assert.equal(reopened.get().readFailed, false);
  assert.equal(reopened.get().conflict, false);
  assert.equal(reopened.get().inputs.gapU, 2);
  assert.ok(reopened.get().dirty);
  await reopened.save(diskFile.api);
});

test("first-save collision captures the local source and requires explicit resolution", async () => {
  const key = "/project/first-save-race",
    shared = disk(),
    first = createSession(key);
  await first.load(shared.api);
  // Even a first save of the untouched example is a local plan the user chose to keep.
  shared.save({ ...defaults, rackCount: 3 });
  await assert.rejects(first.save(shared.api));
  assert.equal(first.get().error, "rack-source-conflict");
  assert.equal(first.get().conflict, true);
  assert.equal(first.get().dirty, true);
  assert.equal(first.get().inputs.rackCount, 2);
  let writes = 0;
  await assert.rejects(
    first.save(async () => {
      writes++;
    }),
  );
  assert.equal(writes, 0);
  // Failed discard reads leave the earlier local plan fully recoverable.
  await first.load(async () => {
    throw new Error("Temporary read error");
  }, true);
  assert.equal(first.get().conflict, true);
  assert.equal(first.get().inputs.rackCount, 2);
  const reopened = createSession(key);
  await reopened.load(shared.api);
  assert.ok(reopened.get().conflict);
  assert.equal(reopened.get().inputs.rackCount, 2);
  await reopened.load(shared.api, true);
  assert.equal(reopened.get().inputs.rackCount, 3);
  assert.ok(!reopened.get().conflict && !reopened.get().dirty);
});
