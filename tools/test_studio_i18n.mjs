import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, resolve } from "node:path";
import { runInNewContext } from "node:vm";
import esbuild from "esbuild-wasm";
import ts from "typescript";
import { reviewCatalog, reviewCopy, reviewStudioI18n, studioPath } from "./check_studio_i18n.mjs";

test("workbench and bundled plugins pass the I18N copy review", () => {
  const { errors, count } = reviewStudioI18n();
  assert.ok(count > 100);
  assert.deepEqual(errors, []);
});

test("the reviewer rejects missing and malformed translations and inline copy", () => {
  const parse = (name, source) => ts.createSourceFile(name, source, ts.ScriptTarget.Latest, true);
  const catalogErrors = [];
  const catalog = reviewCatalog(
    parse(
      "messages.ts",
      `const messages = {
    "关闭 {name}": "Close {name}", "保存 {name}": "Save {file}", "关闭 {name}": "Close {name}",
    "Retry now": "Retry now",
  };`,
    ),
    catalogErrors,
  );
  assert.equal(catalogErrors.length, 3);
  assert.match(catalogErrors.join("\n"), /插值参数不一致[\s\S]+重复的译文键/);
  assert.match(catalogErrors.join("\n"), /中文为源键.*Retry now/);
  const copyErrors = [];
  reviewCopy(
    parse(
      "Panel.tsx",
      `
    <><button aria-label="Undo all">Undo</button><input placeholder={t("查找文件")} />
      <p>{ready ? t("检查完成") : "Retry after a moment"}</p>
      <button title={t("关闭 {name}", { name: path })}>{path}</button>
      <button title={t("关闭 {name}", { path })}>{path}</button></>;
  `,
    ),
    catalog,
    copyErrors,
  );
  assert.equal(copyErrors.length, 6);
  assert.ok(copyErrors.some((error) => error.endsWith("缺少插值参数 name")));
  for (const text of ["Undo all", "Undo", "查找文件", "检查完成", "Retry after a moment"])
    assert.ok(
      copyErrors.some((error) => error.endsWith(JSON.stringify(text))),
      text,
    );
});

const require = createRequire(import.meta.url);
const jsonService = resolve(
  dirname(require.resolve("monaco-editor/nls.js")),
  "../external/vscode-json-languageservice/lib/esm",
);
const menuSources = new Map([
  ["editor/common/standaloneStrings.js", ["Go to Symbol...", "Command Palette"]],
  ["editor/contrib/multicursor/browser/multicursor.js", ["Change All Occurrences"]],
  ["editor/contrib/format/browser/formatActions.js", ["Format Document", "Format Selection"]],
  ["editor/contrib/clipboard/browser/clipboard.js", ["Cut", "Copy", "Paste"]],
  ["editor/contrib/find/browser/findWidget.js", ["Find", "Replace"]],
]);

function bootLocale(preference) {
  const labels = [...menuSources].flatMap(([path, messages]) => {
    const source = readFileSync(require.resolve(`monaco-editor/${path}`), "utf8");
    const calls = [...source.matchAll(/localize2?\((\d+), "([^"]+)"/g)];
    return messages.map((message) => {
      const call = calls.find((candidate) => candidate[2] === message);
      assert.ok(call, `${path} no longer defines ${message}`);
      return `localize(${call[1]}, ${JSON.stringify(message)})`;
    });
  });
  const fixture = esbuild.buildSync({
    stdin: {
      contents: `
      import "./${studioPath}/monaco-locale";
      import { localize } from "monaco-editor/nls.js";
      export { localizeJsonDiagnostic } from "./${studioPath}/monaco-locale";
      export { getLocale, localizeError, saveLocale, t } from "./${studioPath}/i18n";
      export const menu = [${labels.join(",")}];
    `,
      resolveDir: process.cwd(),
    },
    bundle: true,
    write: false,
    format: "iife",
    globalName: "fixture",
  });
  const context = { localStorage: preference };
  runInNewContext(fixture.outputFiles[0].text, context);
  return context.fixture;
}

test("Monaco built-in commands resolve in the workbench language from startup", () => {
  const host = readFileSync(`${studioPath}/host.tsx`, "utf8");
  assert.match(host, /^import "\.\/monaco-locale";/);
  let preference = null;
  const storage = {
    getItem: () => preference,
    setItem: (_key, value) => {
      preference = value;
    },
  };
  const chinese = bootLocale(storage);
  assert.equal(chinese.t("设置"), "设置");
  assert.ok(
    chinese.menu.every((label) => /\p{Script=Han}/u.test(label)),
    chinese.menu.join(", "),
  );
  assert.equal(chinese.localizeJsonDiagnostic("Duplicate object key"), "对象包含重复的属性名。");
  const parser = readFileSync(resolve(jsonService, "parser/jsonParser.js"), "utf8");
  const parserDiagnostics = [...parser.matchAll(/_error(?:AtRange)?\(t\(['"]([^'"]+)['"]\)/g)];
  assert.ok(parserDiagnostics.length > 10);
  for (const [, message] of parserDiagnostics)
    assert.match(chinese.localizeJsonDiagnostic(message), /\p{Script=Han}/u, message);
  assert.equal(
    chinese.localizeJsonDiagnostic("schema description from project"),
    "schema description from project",
  );
  assert.equal(chinese.localizeError("Terminal output queue exceeded."), "终端输出队列已满。");
  assert.equal(
    chinese.localizeError("Library folder must contain texsys.toml: /部件库/Library A"),
    "部件库文件夹必须包含 texsys.toml：/部件库/Library A",
  );
  assert.equal(chinese.saveLocale("en"), true);
  assert.equal(chinese.getLocale(), "zh-CN");
  const english = bootLocale(storage);
  assert.equal(english.t("设置"), "Settings");
  assert.deepEqual(Array.from(english.menu), [...menuSources.values()].flat());
  assert.equal(english.localizeJsonDiagnostic("Duplicate object key"), "Duplicate object key");
  assert.equal(
    english.localizeError("正则表达式无效：unterminated group"),
    "Invalid regular expression: unterminated group",
  );
  assert.equal(
    english.localizeError("Open VSX 请求失败（HTTP 502）。"),
    "The Open VSX request failed (HTTP 502).",
  );
  assert.equal(
    english.localizeError("VSIX 不含可用的代码片段。"),
    "The VSIX contains no usable snippets.",
  );
  assert.equal(
    english.localizeError("Terminal output queue exceeded."),
    "Terminal output queue exceeded.",
  );
  assert.equal(bootLocale(undefined).saveLocale("en"), false);
});
