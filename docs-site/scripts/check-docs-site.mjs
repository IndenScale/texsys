import { existsSync } from "node:fs";
import { readdir, readFile, stat } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

const scriptsDir = fileURLToPath(new URL(".", import.meta.url));
const docsSiteDir = path.resolve(scriptsDir, "..");
const distDir = path.join(docsSiteDir, ".vitepress", "dist");
const themeDir = path.join(docsSiteDir, ".vitepress", "theme");

const FORBIDDEN_HYPE_WORDS = [
  "颠覆行业",
  "降维碾压",
  "震撼首发",
  "革命性突破",
  "黑科技",
  "全自动取代工程师",
  "一键完美生成",
  "史诗级",
  "彻底终结传统设计院",
];

const IGNORE_CONTENT_DIRS = new Set([".vitepress", "node_modules", "public", "scripts"]);

const errors = [];

function fail(msg) {
  errors.push(msg);
}

async function walkFiles(dir, predicate) {
  const entries = await readdir(dir, { withFileTypes: true });
  const results = [];
  for (const entry of entries) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      if (entry.name === "node_modules" || entry.name === ".vitepress") continue;
      results.push(...(await walkFiles(full, predicate)));
    } else if (entry.isFile() && predicate(full, entry.name)) {
      results.push(full);
    }
  }
  return results;
}

async function walkAll(dir, predicate) {
  const entries = await readdir(dir, { withFileTypes: true });
  const results = [];
  for (const entry of entries) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      results.push(...(await walkAll(full, predicate)));
    } else if (entry.isFile() && predicate(full, entry.name)) {
      results.push(full);
    }
  }
  return results;
}

async function collectPublishedMarkdown(dir, relBase = "") {
  const entries = await readdir(dir, { withFileTypes: true });
  const results = [];
  for (const entry of entries) {
    if (entry.name.startsWith(".") || IGNORE_CONTENT_DIRS.has(entry.name)) continue;
    const full = path.join(dir, entry.name);
    const rel = relBase ? `${relBase}/${entry.name}` : entry.name;
    if (entry.isDirectory()) {
      results.push(...(await collectPublishedMarkdown(full, rel)));
    } else if (entry.isFile() && entry.name.endsWith(".md") && entry.name !== "README.md") {
      results.push(rel);
    }
  }
  return results;
}

// 1. Check required artifacts in dist/
const requiredDistFiles = [
  "index.html",
  "download.html",
  "releases.html",
  "products/studio.html",
  "products/vscode.html",
  "products/cli.html",
  "docs/index.html",
  "docs/get-started/quick-start.html",
  "docs/reference/cli.html",
  "docs/reference/schemas.html",
  "docs/reference/exit-codes.html",
  "docs/packages/catalog.html",
  "llms.txt",
  "docs.md",
  "schemas/sdl.schema.json",
  "schemas/placement.schema.json",
  "schemas/routing.schema.json",
  "schemas/intent.schema.json",
  "schemas/ir.schema.json",
  "downloads/texsys-vscode-0.1.1.vsix",
  "downloads/checksums.json",
  "install.sh",
  "install.ps1",
  "registry/index.json",
  "registry/packages/aidc-vendor-pdk/0.1.0/package.json",
  "registry/packages/aidc-vendor-pdk/0.1.0/artifact.texpkg",
];

for (const rel of requiredDistFiles) {
  const full = path.join(distDir, rel);
  const st = await stat(full).catch(() => null);
  if (!st || !st.isFile() || st.size === 0) {
    fail(`Missing or empty build artifact: dist/${rel}`);
  }
}

// 2. Check every published markdown page has a non-empty .md mirror
const publishedMd = await collectPublishedMarkdown(docsSiteDir);
for (const rel of publishedMd) {
  const mirror = path.join(distDir, rel);
  const st = await stat(mirror).catch(() => null);
  if (!st || !st.isFile() || st.size === 0) {
    fail(`Missing or empty AI markdown mirror: dist/${rel}`);
  }
}

// 2b. Verify internal paths referenced in release-manifest.json resolve in dist/
const releaseManifest = JSON.parse(
  await readFile(path.join(docsSiteDir, ".vitepress", "data", "release-manifest.json"), "utf8"),
);
const manifestPaths = [
  releaseManifest?.tracks?.vscode?.vsix?.href,
  releaseManifest?.tracks?.cli?.scripts?.shHref,
  releaseManifest?.tracks?.cli?.scripts?.ps1Href,
  releaseManifest?.tracks?.cli?.registry?.indexHref,
];
for (const p of manifestPaths) {
  if (typeof p === "string" && p.startsWith("/")) {
    const full = path.join(distDir, p.slice(1));
    const st = await stat(full).catch(() => null);
    if (!st || !st.isFile() || st.size === 0) {
      fail(`Missing release-manifest asset in dist: ${p}`);
    }
  }
}

// 3. Check typography constraint (font-weight <= 600, no bold/<b>) in theme CSS & Vue
const themeFiles = await walkAll(
  themeDir,
  (_full, name) => name.endsWith(".css") || name.endsWith(".vue"),
);

for (const file of themeFiles) {
  const raw = await readFile(file, "utf8");
  const rel = path.relative(docsSiteDir, file);
  if (file.endsWith(".vue") && /:global\(\s*\.dark\b/.test(raw)) {
    fail(
      `Scoped CSS violation (${rel}): do not chain :global(.dark) in <style scoped>; use CSS custom properties in tokens.css.`,
    );
  }
  if (/<b(?:\s|>)/i.test(raw) || /<\/b>/i.test(raw)) {
    fail(`Typography violation (${rel}): forbidden <b> tag detected.`);
  }
  const fwMatches = raw.matchAll(/font-weight\s*:\s*([^;}{]+)[;}]/gi);
  for (const m of fwMatches) {
    const val = m[1]
      .trim()
      .replace(/!important/i, "")
      .trim();
    if (/^(?:bold|bolder)$/i.test(val)) {
      fail(`Typography violation (${rel}): forbidden font-weight '${val}'.`);
    }
    const num = Number(val);
    if (!Number.isNaN(num) && num > 600) {
      fail(`Typography violation (${rel}): font-weight ${num} exceeds max 600.`);
    }
  }
}

// 4. Check forbidden marketing hype words across .md and .vue
const contentFiles = [
  ...(await walkFiles(docsSiteDir, (_f, name) => name.endsWith(".md"))),
  ...(await walkAll(themeDir, (_f, name) => name.endsWith(".vue"))),
];

for (const file of contentFiles) {
  const raw = await readFile(file, "utf8");
  const rel = path.relative(docsSiteDir, file);
  for (const word of FORBIDDEN_HYPE_WORDS) {
    if (raw.includes(word)) {
      fail(`Brand copy violation (${rel}): forbidden marketing phrase '${word}'.`);
    }
  }
}

// 5. Check internal links across built HTML files
function resolveDistRoute(rawUrl) {
  const withoutHash = rawUrl.split("#")[0].split("?")[0];
  if (!withoutHash) return true;
  let decoded;
  try {
    decoded = decodeURIComponent(withoutHash);
  } catch {
    return false;
  }
  if (!decoded.startsWith("/")) return true;
  const rel = decoded.slice(1);
  if (!rel) return existsSync(path.join(distDir, "index.html"));

  const candidates = [];
  if (rel.endsWith("/")) {
    candidates.push(path.join(distDir, rel, "index.html"));
  } else {
    candidates.push(path.join(distDir, rel));
    if (!path.extname(rel)) {
      candidates.push(path.join(distDir, `${rel}.html`));
      candidates.push(path.join(distDir, rel, "index.html"));
    }
  }
  return candidates.some((c) => existsSync(c));
}

const htmlFiles = await walkAll(distDir, (_f, name) => name.endsWith(".html"));
let checkedLinks = 0;
for (const htmlFile of htmlFiles) {
  const html = await readFile(htmlFile, "utf8");
  const relHtml = path.relative(distDir, htmlFile);
  const attrMatches = html.matchAll(/\b(?:href|src)="([^"]+)"/g);
  for (const m of attrMatches) {
    const target = m[1];
    if (
      !target ||
      target.startsWith("http://") ||
      target.startsWith("https://") ||
      target.startsWith("mailto:") ||
      target.startsWith("data:") ||
      target.startsWith("javascript:") ||
      target.startsWith("#")
    ) {
      continue;
    }
    if (target.startsWith("/")) {
      checkedLinks += 1;
      if (!resolveDistRoute(target)) {
        fail(`Broken internal link in dist/${relHtml}: ${target}`);
      }
    }
  }
}

if (errors.length > 0) {
  console.error(`docs-site check failed with ${errors.length} error(s):`);
  for (const err of errors) {
    console.error(`- ${err}`);
  }
  process.exit(1);
}

console.log(
  `docs-site check passed: ${htmlFiles.length} HTML pages, ${publishedMd.length} AI Markdown mirrors, ${checkedLinks} internal links verified.`,
);
