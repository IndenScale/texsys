import assert from "node:assert/strict";
import { execFile } from "node:child_process";
import { cp, readFile, writeFile, mkdtemp, rm, symlink } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";
import test from "node:test";
import { SidecarPool } from "../desktop/main/sidecar.mjs";

const repo = fileURLToPath(new URL("..", import.meta.url));
const python =
  process.env.TEXSYS_PYTHON ||
  path.join(repo, ".venv", process.platform === "win32" ? "Scripts/python.exe" : "bin/python");

test("a physical project has one job owner across windows and while the last window detaches", async (t) => {
  const tmp = await mkdtemp(path.join(os.tmpdir(), "studio-context-"));
  t.after(() => rm(tmp, { recursive: true, force: true }));
  const root = path.join(tmp, "station");
  await cp(path.join(repo, "examples/hvac-dynamic-station"), root, {
    recursive: true,
    filter: (file) => path.basename(file) !== "build",
  });
  const manifest = path.join(root, "texsys.toml");
  await writeFile(
    manifest,
    (await readFile(manifest, "utf8")).replaceAll(
      "../../packages/",
      path.join(repo, "packages") + "/",
    ),
  );
  await promisify(execFile)(python, [
    "-I",
    "-c",
    "from pathlib import Path; import sys; from texsys.dependencies import lock_project; lock_project(Path(sys.argv[1]))",
    root,
  ]);
  const other = path.join(tmp, "minimal");
  await cp(path.join(repo, "examples/minimal"), other, {
    recursive: true,
    filter: (file) => path.basename(file) !== "build",
  });
  const alias = path.join(tmp, "same-station");
  await symlink(root, alias, process.platform === "win32" ? "junction" : "dir");

  const pool = new SidecarPool({ python, idlePollMs: 25 });
  t.after(() => pool.close());
  assert.ok(
    (await pool.discoverPlugins()).plugins.some(({ manifest }) => manifest.id === "texsys:hvac"),
  );
  const first = pool.acquire(root);
  const second = pool.acquire(alias);
  const third = pool.acquire(other);
  const [a, b, c] = await Promise.all(
    [first, second, third].map((ref) => ref.request("workspace.info")),
  );
  assert.equal(a.contextId, b.contextId);
  assert.notEqual(a.contextId, c.contextId);
  assert.equal(c.name, "minimal");
  await third.release();
  const query = { summary: "1" };
  const state = await first.request("domain.state", {
    query,
    branch: { kind: "branch", name: "main" },
  });
  const same = await second.request("domain.state", {
    query: { ...query, revision: state.poll_revision },
    branch: state.project.branch,
  });
  assert.equal(same.status, "unchanged");
  const changed = await second.request("domain.state", {
    query: { ...query, revision: state.poll_revision },
    branch: { kind: "branch", name: "design" },
  });
  assert.equal(changed.project.branch.name, "design");
  await assert.rejects(first.request("domain.edit", { body: { revision: "wrong" } }), {
    status: 409,
    code: "CONFLICT",
  });
  await first.request("domain.validateCheckout", { manifest: await readFile(manifest, "utf8") });
  await assert.rejects(first.request("domain.validateCheckout", { manifest: "invalid manifest" }), {
    status: 400,
  });
  const abort = new AbortController();
  const cancelled = first.request(
    "domain.submitJob",
    {
      body: {
        plugin: "texsys:hvac",
        action: "check",
        revision: state.project.revision,
        options: {},
      },
    },
    abort.signal,
  );
  abort.abort();
  await assert.rejects(cancelled, { status: 499, code: "CANCELLED" });
  assert.deepEqual((await second.request("domain.state", { query })).jobs, []);
  const shortLived = pool.acquire(root);
  const unissued = shortLived.request("domain.edit", { body: { revision: "unreachable" } });
  const revoked = shortLived.release();
  await assert.rejects(unissued, { status: 409, code: "STALE_CONTEXT" });
  await revoked;
  const job = await first.request("domain.submitJob", {
    body: {
      plugin: "texsys:hvac",
      action: "check",
      revision: state.project.revision,
      options: {},
    },
  });
  await first.release();
  assert.equal((await second.request("domain.state", { query })).jobs[0].id, job.id);
  await second.release();
  await assert.rejects(second.request("workspace.info"), { code: "STALE_CONTEXT" });
  const record = path.join(root, a.build, "studio/jobs", job.id, "job.json");
  let persisted;
  const deadline = Date.now() + 45000;
  do {
    persisted = JSON.parse(await readFile(record, "utf8"));
    if (persisted.state !== "running") break;
    await delay(100);
  } while (Date.now() < deadline);
  assert.equal(persisted.state, "completed", JSON.stringify(persisted));
  assert.equal(persisted.result.status, "pass");
  const reopened = pool.acquire(root);
  assert.equal((await reopened.request("domain.state", { query })).jobs[0].result.status, "pass");
  await reopened.release();
});
