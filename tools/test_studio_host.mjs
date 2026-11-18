import assert from "node:assert/strict";
import test from "node:test";
import esbuild from "esbuild-wasm";

const { outputFiles } = esbuild.buildSync({
  entryPoints: ["src/texsys/assets/studio/studio-host.ts"],
  bundle: true,
  write: false,
  platform: "browser",
  format: "esm",
});
const { studioApi, setStudioHost, webStudioHost } = await import(
  "data:text/javascript;base64," + Buffer.from(outputFiles[0].contents).toString("base64")
);

test("v1 plugin requests dispatch typed operations, with the original revision and cancellation signal", async () => {
  const requests = [];
  setStudioHost({
    ...webStudioHost,
    request(request, signal) {
      requests.push({ request, signal });
      return Promise.resolve({ ok: true });
    },
  });
  try {
    const signal = new AbortController().signal;
    const body = { plugin: "texsys:hvac", revision: "rev", operation: {} };
    assert.deepEqual(await studioApi("/api/edit", body, signal), { ok: true });
    await studioApi("/api/file?path=build%2Fa%2Bb.json&revision=17");
    await studioApi("/api/jobs/abcdef/cancel", {});
    assert.equal(requests[0].request.method, "domain.edit");
    assert.equal(requests[0].request.body, body);
    assert.equal(requests[0].signal, signal);
    assert.equal(requests[1].request.method, "files.read");
    assert.deepEqual({ ...requests[1].request.query }, { path: "build/a+b.json", revision: "17" });
    assert.equal(requests[2].request.method, "domain.cancelJob");
    assert.equal(requests[2].request.jobId, "abcdef");
    for (const path of [
      "//outside/api/file",
      "/api/unknown",
      "/api/../api/file",
      "/api/jobs/a/b/cancel",
    ])
      await assert.rejects(studioApi(path), { status: 404 });
    await assert.rejects(studioApi("/api/agent/events", {}), { status: 404 });
    assert.equal(requests.length, 3);
  } finally {
    setStudioHost(webStudioHost);
  }
});

test("artifact exports preserve exact bytes and type, while logs and existing JSON reads decode from the same operation", async () => {
  const bytes = new TextEncoder().encode('\ufeff{"title":"暖通"}\n');
  setStudioHost({
    ...webStudioHost,
    async request({ method, query }) {
      assert.equal(method, "artifacts.read");
      assert.deepEqual({ ...query }, { path: "build/result.json" });
      return { bytes, mediaType: "application/json" };
    },
  });
  try {
    const path = "/api/artifact?path=build%2Fresult.json";
    const blob = await studioApi(path + "&format=blob");
    assert.equal(blob.type, "application/json");
    assert.deepEqual(new Uint8Array(await blob.arrayBuffer()), bytes);
    assert.equal(await studioApi(path + "&format=text"), '{"title":"暖通"}\n');
    assert.deepEqual(await studioApi(path), { title: "暖通" });
  } finally {
    setStudioHost(webStudioHost);
  }
});

test("the web transport sends the page token only to registered local routes and preserves artifacts, conflicts, and aborts", async (t) => {
  const bytes = new TextEncoder().encode("\ufeff设备,数量\r\n泵,2\r\n");
  const controller = new AbortController();
  const documentBefore = Object.getOwnPropertyDescriptor(globalThis, "document");
  globalThis.document = {
    querySelector(selector) {
      assert.equal(selector, 'meta[name="tex-studio-token"]');
      return { content: "test-page-token" };
    },
  };
  t.after(() => {
    if (documentBefore) Object.defineProperty(globalThis, "document", documentBefore);
    else delete globalThis.document;
  });
  const fetch = t.mock.method(globalThis, "fetch", (path, options) => {
    assert.equal(options.headers["X-Tex-Studio-Token"], "test-page-token");
    if (path === "/api/artifact?path=build%2F%E8%AE%BE%E5%A4%87.csv") {
      assert.equal(options.method, "GET");
      return Promise.resolve(
        new Response(bytes, { headers: { "Content-Type": "text/csv;charset=utf-8" } }),
      );
    }
    if (path === "/api/file") {
      assert.equal(options.method, "POST");
      assert.equal(options.headers["Content-Type"], "application/json");
      assert.deepEqual(JSON.parse(options.body), { action: "save", version: "stale" });
      return Promise.resolve(Response.json({ error: "stale revision" }, { status: 409 }));
    }
    assert.equal(path, "/api/agent/events?session=test&wait=20");
    assert.equal(options.signal, controller.signal);
    return new Promise((_, reject) =>
      options.signal.addEventListener("abort", () => reject(options.signal.reason), { once: true }),
    );
  });

  setStudioHost(webStudioHost);
  const blob = await studioApi("/api/artifact?path=build%2F设备.csv&format=blob");
  assert.equal(blob.type, "text/csv;charset=utf-8");
  assert.deepEqual(new Uint8Array(await blob.arrayBuffer()), bytes);
  await assert.rejects(studioApi("/api/file", { action: "save", version: "stale" }), {
    status: 409,
    message: "stale revision",
  });
  const pending = studioApi("/api/agent/events?session=test&wait=20", undefined, controller.signal);
  controller.abort();
  await assert.rejects(pending, { name: "AbortError" });
  await assert.rejects(studioApi("https://outside.invalid/api/file"), { status: 404 });
  assert.equal(fetch.mock.callCount(), 3);
});
