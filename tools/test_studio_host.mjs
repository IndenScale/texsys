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
const { studioApi, setStudioHost } = await import(
  "data:text/javascript;base64," + Buffer.from(outputFiles[0].contents).toString("base64")
);

test("v1 plugin requests dispatch typed operations, with the original revision and cancellation signal", async () => {
  const requests = [];
  setStudioHost({
    request(request, signal) {
      requests.push({ request, signal });
      return Promise.resolve({ ok: true });
    },
  });
  {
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
  }
});

test("artifact exports preserve exact bytes and type, while logs and existing JSON reads decode from the same operation", async () => {
  const bytes = new TextEncoder().encode('\ufeff{"title":"暖通"}\n');
  setStudioHost({
    async request({ method, query }) {
      assert.equal(method, "artifacts.read");
      assert.deepEqual({ ...query }, { path: "build/result.json" });
      return { bytes, mediaType: "application/json" };
    },
  });
  {
    const path = "/api/artifact?path=build%2Fresult.json";
    const blob = await studioApi(path + "&format=blob");
    assert.equal(blob.type, "application/json");
    assert.deepEqual(new Uint8Array(await blob.arrayBuffer()), bytes);
    assert.equal(await studioApi(path + "&format=text"), '{"title":"暖通"}\n');
    assert.deepEqual(await studioApi(path), { title: "暖通" });
  }
});
