import { readFileSync, readdirSync } from "node:fs";
import { resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import ts from "typescript";

const root = fileURLToPath(new URL("../", import.meta.url));
export const studioPath = "src/texsys/assets/studio";
const catalogPath = `${studioPath}/messages.ts`;
const bundledContributions = readdirSync(resolve(root, "packages"))
  .filter((name) => /^(?:studio-.+|.+-graphics)$/.test(name))
  .map((name) => `packages/${name}/src/*/assets/**/*`);
const sourcePatterns = [`${studioPath}/**/*`, ...bundledContributions];
const displayFields = new Set([
  "alt",
  "aria-description",
  "aria-label",
  "aria-placeholder",
  "aria-valuetext",
  "ariaLabel",
  "description",
  "emptyText",
  "heading",
  "label",
  "message",
  "placeholder",
  "promptLabel",
  "subtitle",
  "summary",
  "title",
  "tooltip",
]);

// Logos, names, sample inputs and units have their own meaning in these specific surfaces.
const technicalCopy = new Map([
  [
    `${studioPath}/AiConnectionSettings.tsx`,
    ["https://api.example.com/v1", "http://127.0.0.1:8080/v1"],
  ],
  [`${studioPath}/BottomPanel.tsx`, ["bash", "zsh"]],
  [`${studioPath}/output-model.ts`, ["Git", "Texsys CLI", "Agent"]],
  [`${studioPath}/CodeSearch.tsx`, ["Aa", "ab", "AB", "U"]],
  [`${studioPath}/DesignNavigation.tsx`, ["Macro", "Cell", "Device"]],
  [`${studioPath}/ExtensionActivity.tsx`, ["Open VSX"]],
  [`${studioPath}/FileIcon.tsx`, ["JS", "M↓", "Py", "TS"]],
  [`${studioPath}/ScenePreview.tsx`, ["m"]],
  [`${studioPath}/Settings.tsx`, ["English", "px", "m/s"]],
  [`${studioPath}/SourceControl.tsx`, ["U"]],
  [`${studioPath}/StudioDocs.tsx`, ["https://github.com/org/repo.git"]],
  [`${studioPath}/WelcomeWorkspace.tsx`, ["Tex Studio", "Macro", "Cell", "Device"]],
  [
    `${studioPath}/agent/AgentPanel.tsx`,
    [
      "npm --prefix desktop run setup:agent",
      "DeepSeek",
      "~/.config/texsys/config.toml",
      '[agent.permissions] sandbox_mode = "workspace-write" approval_policy = "ask"',
    ],
  ],
  ["packages/studio-hvac/src/texsys_studio_hvac/assets/workbench.tsx", ["s ·"]],
  ["packages/hvac-graphics/src/texsys_hvac_graphics/assets/graphics.tsx", ["°C"]],
  ["packages/hvac-graphics/src/texsys_hvac_graphics/assets/simulation.tsx", ["°C", "s"]],
  ["packages/hvac-graphics/src/texsys_hvac_graphics/assets/viewer.tsx", ["TexSys"]],
]);

function sourceFile(file, text = readFileSync(resolve(root, file), "utf8")) {
  return ts.createSourceFile(file, text, ts.ScriptTarget.Latest, true);
}

function walk(node, visit) {
  visit(node);
  node.forEachChild((child) => walk(child, visit));
}

function location(source, node) {
  const { line, character } = source.getLineAndCharacterOfPosition(node.getStart(source));
  return `${source.fileName}:${line + 1}:${character + 1}`;
}

const interpolationNames = (text) =>
  new Set(Array.from(text.matchAll(/(?<!\$)\{(\w+)\}/g), (match) => match[1]));

export function reviewCatalog(source, errors) {
  const entries = new Map();
  const placeholders = (text) => [...interpolationNames(text)].sort().join(" ");
  walk(source, (node) => {
    if (!ts.isPropertyAssignment(node)) return;
    const key = node.name.text;
    const at = location(source, node);
    if (typeof key !== "string" || !ts.isStringLiteralLike(node.initializer)) {
      errors.push(`${at} 文案键和英文译文须为固定字符串`);
      return;
    }
    const translated = node.initializer.text;
    const copy = key.replace(/\{\w+\}/g, "");
    if (/\p{L}/u.test(copy) && !/\p{Script=Han}/u.test(copy))
      errors.push(`${at} 界面文案须以中文为源键 ${JSON.stringify(key)}`);
    if (entries.has(key)) errors.push(`${at} 重复的译文键 ${JSON.stringify(key)}`);
    if (placeholders(key) !== placeholders(translated))
      errors.push(`${at} 中英文插值参数不一致 ${JSON.stringify(key)}`);
    if (/\p{Script=Han}/u.test(translated) || (!translated.trim() && key !== "个"))
      errors.push(`${at} 缺少有效英文译文 ${JSON.stringify(key)}`);
    entries.set(key, translated);
  });
  return entries;
}

function copyParts(expression, visit) {
  if (!expression) return;
  if (
    ts.isJsxExpression(expression) ||
    ts.isParenthesizedExpression(expression) ||
    ts.isAsExpression(expression) ||
    ts.isSatisfiesExpression(expression)
  ) {
    copyParts(expression.expression, visit);
  } else if (ts.isConditionalExpression(expression)) {
    copyParts(expression.whenTrue, visit);
    copyParts(expression.whenFalse, visit);
  } else if (ts.isBinaryExpression(expression)) {
    const operator = expression.operatorToken.kind;
    if (
      operator === ts.SyntaxKind.PlusToken ||
      operator === ts.SyntaxKind.BarBarToken ||
      operator === ts.SyntaxKind.QuestionQuestionToken
    )
      copyParts(expression.left, visit);
    if (
      operator === ts.SyntaxKind.PlusToken ||
      operator === ts.SyntaxKind.BarBarToken ||
      operator === ts.SyntaxKind.QuestionQuestionToken ||
      operator === ts.SyntaxKind.AmpersandAmpersandToken
    )
      copyParts(expression.right, visit);
  } else if (ts.isTemplateExpression(expression)) {
    const text = [expression.head, ...expression.templateSpans.map(({ literal }) => literal)]
      .map((part) => part.text)
      .join(" ");
    visit(expression, text, true);
  } else if (ts.isStringLiteralLike(expression) || ts.isJsxText(expression)) {
    visit(expression, expression.text, false);
  }
}

export function reviewCopy(source, catalog, errors) {
  const technical = technicalCopy.get(source.fileName) ?? [];
  const validate = (node, raw, mode, template = false) => {
    const text = raw.trim().replace(/\s+/g, " ");
    if (!/\p{L}/u.test(text) || technical.includes(text)) return;
    const at = location(source, node);
    if (mode === "rendered") errors.push(`${at} 界面文案须使用 t() ${JSON.stringify(text)}`);
    else if (template) errors.push(`${at} 使用固定文案键和插值参数 ${JSON.stringify(text)}`);
    else if (!catalog.has(raw)) errors.push(`${at} 缺少英文译文 ${JSON.stringify(raw)}`);
  };
  const check = (value, mode) =>
    copyParts(value, (node, text, template) => validate(node, text, mode, template));
  const checkTranslation = (message, values) => {
    check(message, "catalog");
    if (!message || !ts.isStringLiteralLike(message)) return;
    if (
      values &&
      (!ts.isObjectLiteralExpression(values) || values.properties.some(ts.isSpreadAssignment))
    )
      return;
    const provided = new Set(values?.properties.map((property) => property.name?.text));
    const missing = [...interpolationNames(message.text)].filter((key) => !provided.has(key));
    if (missing.length)
      errors.push(`${location(source, message)} 缺少插值参数 ${missing.join(", ")}`);
  };
  walk(source, (node) => {
    if (ts.isCallExpression(node) && ts.isIdentifier(node.expression)) {
      if (node.expression.text === "t") checkTranslation(node.arguments[0], node.arguments[1]);
      if (node.expression.text === "translate")
        checkTranslation(node.arguments[1], node.arguments[2]);
    } else if (ts.isJsxText(node)) {
      check(node, "rendered");
    } else if (ts.isJsxAttribute(node) && displayFields.has(node.name.getText(source))) {
      check(node.initializer, "rendered");
    } else if (ts.isJsxExpression(node) && !ts.isJsxAttribute(node.parent)) {
      check(node.expression, "rendered");
    } else if (ts.isPropertyAssignment(node) && displayFields.has(node.name.text)) {
      // Shared action and settings descriptors are translated by their renderer.
      check(node.initializer, "catalog");
    }
  });
}

export function reviewStudioI18n() {
  const errors = [];
  const catalog = reviewCatalog(sourceFile(catalogPath), errors);
  const files = ts.sys
    .readDirectory(
      root,
      [".ts", ".tsx"],
      ["**/node_modules", "**/build", "**/dist"],
      sourcePatterns,
    )
    .map((file) => file.slice(root.length))
    .filter((file) => file !== catalogPath && !file.endsWith(".d.ts"))
    .sort();
  for (const file of files) reviewCopy(sourceFile(file), catalog, errors);
  return { errors, count: files.length };
}

if (pathToFileURL(resolve(process.argv[1] ?? "")).href === import.meta.url) {
  const { errors, count } = reviewStudioI18n();
  if (errors.length) {
    console.error(errors.join("\n"));
    process.exitCode = 1;
  } else {
    console.log(`Tex Studio I18N 审查通过（${count} 个源文件）。`);
  }
}
