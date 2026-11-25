import { mkdir, readdir, readFile, stat, writeFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

const scriptsDir = fileURLToPath(new URL(".", import.meta.url));
const docsSiteDir = path.resolve(scriptsDir, "..");
const distDir = path.join(docsSiteDir, ".vitepress", "dist");

const IGNORE_DIRS = new Set([".vitepress", "node_modules", "public", "scripts"]);

async function collectMarkdownFiles(dir, relBase = "") {
  const entries = await readdir(dir, { withFileTypes: true });
  const results = [];
  for (const entry of entries) {
    if (entry.name.startsWith(".") || IGNORE_DIRS.has(entry.name)) continue;
    const full = path.join(dir, entry.name);
    const rel = relBase ? `${relBase}/${entry.name}` : entry.name;
    if (entry.isDirectory()) {
      results.push(...(await collectMarkdownFiles(full, rel)));
    } else if (entry.isFile() && entry.name.endsWith(".md") && entry.name !== "README.md") {
      results.push({ full, rel });
    }
  }
  return results;
}

function parseFrontmatter(raw) {
  const match = raw.match(/^---\r?\n([\s\S]*?)\r?\n---\r?\n?/);
  if (!match) return { meta: {}, body: raw };
  const meta = {};
  const lines = match[1].split(/\r?\n/);
  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i];
    const blockMatch = line.match(/^([A-Za-z0-9_-]+):\s*[|>][-+]?\s*$/);
    if (blockMatch) {
      const key = blockMatch[1];
      const blockLines = [];
      let baseIndent = null;
      while (i + 1 < lines.length) {
        const nextLine = lines[i + 1];
        if (!nextLine.trim()) {
          blockLines.push("");
          i += 1;
          continue;
        }
        const indentMatch = nextLine.match(/^(\s+)/);
        if (!indentMatch) break;
        if (baseIndent === null) baseIndent = indentMatch[1].length;
        blockLines.push(nextLine.slice(Math.min(baseIndent, nextLine.length)));
        i += 1;
      }
      meta[key] = blockLines.join("\n").trim();
      continue;
    }
    const kv = line.match(/^([A-Za-z0-9_-]+):\s*(.+)$/);
    if (!kv) continue;
    let val = kv[2].trim();
    if ((val.startsWith('"') && val.endsWith('"')) || (val.startsWith("'") && val.endsWith("'"))) {
      val = val.slice(1, -1);
    }
    meta[kv[1]] = val;
  }
  return { meta, body: raw.slice(match[0].length) };
}

function cleanBody(body, meta) {
  let text = body.trim();
  // Preserve meaningful summary on component-backed pages (custom layout: page or docs hub)
  if (/^<[A-Z][A-Za-z0-9]*\s*\/>$/.test(text)) {
    const parts = [];
    if (meta.title) parts.push(`# ${meta.title}`);
    if (meta.description) parts.push(meta.description);
    if (meta.aiSummary) parts.push(meta.aiSummary);
    return parts.join("\n\n").trim() + "\n";
  }
  // Remove Vue component tags embedded in markdown if any
  text = text.replace(/^\s*<[A-Z][A-Za-z0-9]*(?:\s+[^>]*)?\/>\s*$/gm, "").trim();
  if (!text.startsWith("# ") && meta.title) {
    text = `# ${meta.title}\n\n${text}`;
  }
  return text + "\n";
}

function routeFromRel(rel) {
  if (rel === "index.md") return "/";
  if (rel.endsWith("/index.md")) return "/" + rel.slice(0, -"index.md".length);
  return "/" + rel.slice(0, -".md".length);
}

const distStat = await stat(distDir).catch(() => null);
if (!distStat?.isDirectory()) {
  throw new Error(`Build output directory not found: ${distDir}`);
}

const files = await collectMarkdownFiles(docsSiteDir);
files.sort((a, b) => a.rel.localeCompare(b.rel));

const indexEntries = [];

for (const { full, rel } of files) {
  const raw = await readFile(full, "utf8");
  const { meta, body } = parseFrontmatter(raw);
  const cleaned = cleanBody(body, meta);

  const outPath = path.join(distDir, rel);
  await mkdir(path.dirname(outPath), { recursive: true });
  await writeFile(outPath, cleaned, "utf8");

  // Also emit /docs.md for /docs/index.md (and /products.md if applicable)
  if (rel !== "index.md" && rel.endsWith("/index.md")) {
    const aliasName = rel.slice(0, -"/index.md".length) + ".md";
    const aliasOut = path.join(distDir, aliasName);
    await mkdir(path.dirname(aliasOut), { recursive: true });
    await writeFile(aliasOut, cleaned, "utf8");
  }

  indexEntries.push({
    rel,
    route: routeFromRel(rel),
    mdPath: "/" + rel,
    title: meta.title || rel,
    description: meta.description || "",
  });
}

const llmsLines = [
  "# TexSys",
  "",
  "> TexSys 是面向 System Design Automation（系统设计自动化，SysDA）的声明式系统工程开发工具链、桌面工作台（Tex Studio）、IDE 扩展（texsys-vscode）与无界面内核。",
  "",
  "当前处于 v0.1.1 Preview 阶段：SDL 采用 JSON 交换子集 v2，部分案例采用概念或公开厂商参考参数（`calibrated-reference` / `assumed`）；回归测试通过不自动等同于现实工程签核通过。",
  "",
  "## 全站纯文本 Markdown 索引",
  "",
  ...indexEntries.map((item) => {
    const desc = item.description ? ` — ${item.description}` : "";
    return `- [${item.title}](${item.mdPath})${desc}（页面路由：\`${item.route}\`）`;
  }),
  "",
  "## 关联站点与标准数据文件",
  "",
  "- SDL / 布局 / 路由 / 综合意图 / IR 标准 JSON Schema：`/schemas/sdl.schema.json`、`/schemas/placement.schema.json`、`/schemas/routing.schema.json`、`/schemas/intent.schema.json`、`/schemas/ir.schema.json`",
  "- VS Code / Antigravity VSIX 扩展包：`/downloads/texsys-vscode-0.1.1.vsix`",
  "- VSIX 与产物校验清单：`/downloads/checksums.json`",
  "",
];

await writeFile(path.join(distDir, "llms.txt"), llmsLines.join("\n"), "utf8");
console.log(`Exported ${indexEntries.length} Markdown mirrors and /llms.txt.`);
