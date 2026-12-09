import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import {
  discoverProjects,
  hasManifest,
  initializeTexsysProject,
  resolveWorkspaceProjectDir,
} from "../main/projects.mjs";

function makeTempDir() {
  return fs.mkdtempSync(path.join(os.tmpdir(), "texsys-projects-test-"));
}

test("discoverProjects finds root and nested projects while skipping ignored directories", () => {
  const root = makeTempDir();
  try {
    fs.mkdirSync(path.join(root, "alpha"));
    fs.writeFileSync(
      path.join(root, "alpha", "texsys.toml"),
      'schema = 1\nname = "Alpha Project"\n',
    );
    fs.mkdirSync(path.join(root, "group", "beta"), { recursive: true });
    fs.writeFileSync(
      path.join(root, "group", "beta", "texsys.toml"),
      'schema = 1\nname = "Beta"\n',
    );
    fs.mkdirSync(path.join(root, ".venv", "ignored"), { recursive: true });
    fs.writeFileSync(
      path.join(root, ".venv", "ignored", "texsys.toml"),
      'schema = 1\nname = "No"\n',
    );
    fs.mkdirSync(path.join(root, "node_modules", "ignored"), { recursive: true });
    fs.writeFileSync(
      path.join(root, "node_modules", "ignored", "texsys.toml"),
      'schema = 1\nname = "No"\n',
    );

    const found = discoverProjects(root);
    assert.equal(found.rootHasManifest, false);
    assert.deepEqual(found.projects, [
      { name: "Alpha Project", path: "alpha" },
      { name: "Beta", path: "group/beta" },
    ]);

    fs.writeFileSync(path.join(root, "texsys.toml"), 'schema = 1\nname = "Root"\n');
    const withRoot = discoverProjects(root);
    assert.equal(withRoot.rootHasManifest, true);
    assert.equal(withRoot.projects[0].path, "");
    assert.equal(withRoot.projects[0].name, "Root");
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test("resolveWorkspaceProjectDir rejects traversal and symlink escape", () => {
  const root = makeTempDir();
  const outside = makeTempDir();
  try {
    assert.throws(() => resolveWorkspaceProjectDir(root, "../outside"), /outside/i);
    fs.symlinkSync(outside, path.join(root, "escape-link"));
    assert.throws(() => resolveWorkspaceProjectDir(root, "escape-link"), /does not exist|outside/i);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
    fs.rmSync(outside, { recursive: true, force: true });
  }
});

test("initializeTexsysProject creates minimal layout without overwriting existing files", () => {
  const root = makeTempDir();
  try {
    fs.writeFileSync(path.join(root, ".gitignore"), "# keep me\n");
    const first = initializeTexsysProject(root, "");
    assert.equal(first.relativePath, "");
    assert.equal(hasManifest(root), true);
    assert.ok(first.created.includes("texsys.toml"));
    assert.ok(first.created.includes("src/"));
    assert.ok(first.created.includes("assets/"));
    assert.ok(first.created.includes("build/"));
    assert.equal(first.created.includes(".gitignore"), false);
    assert.equal(fs.readFileSync(path.join(root, ".gitignore"), "utf8"), "# keep me\n");

    const second = initializeTexsysProject(root, "");
    assert.deepEqual(second.created, []);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});
