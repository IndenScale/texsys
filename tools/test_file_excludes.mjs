import test from "node:test";
import assert from "node:assert/strict";
import { compileExcludes, DEFAULT_EXCLUDES } from "../src/texsys/assets/studio/file-visibility.mjs";

test("client exclude contract matches the server defaults", () => {
  const excluded = compileExcludes();
  for (const relative of [
    ".DS_Store",
    "website/.DS_Store",
    "node_modules",
    "a/node_modules",
    ".git",
    "x/.venv",
  ])
    assert.equal(excluded(relative), true, relative);
  for (const relative of [".editorconfig", "website/build.mjs", "a/node_modules/x", "README.md"])
    assert.equal(excluded(relative), false, relative);
  assert.equal(DEFAULT_EXCLUDES["**/.DS_Store"], true);
});

test("workspace settings override defaults with JSONC tolerance", () => {
  const excluded = compileExcludes(
    '{ /* c */ "files.exclude": {"**/node_modules": false, ".editorconfig": true, "**/*.log": true, }, }',
  );
  assert.equal(excluded("node_modules"), false);
  assert.equal(excluded("a/node_modules"), false);
  assert.equal(excluded(".editorconfig"), true);
  assert.equal(excluded("x/debug.log"), true);
  assert.equal(excluded(".DS_Store"), true);
  assert.equal(compileExcludes("{ invalid")(".DS_Store"), true);
});
