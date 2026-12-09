import fs from "node:fs";
import path from "node:path";
import { parse as parseToml } from "smol-toml";

const MANIFEST_NAME = "texsys.toml";
const SKIP_DIRS = new Set([
  ".git",
  ".hg",
  ".svn",
  ".venv",
  "venv",
  "node_modules",
  "__pycache__",
  "build",
  "dist",
  "target",
  ".mypy_cache",
  ".pytest_cache",
  ".ruff_cache",
]);

function toPosix(relativePath) {
  return relativePath ? relativePath.split(path.sep).join("/") : "";
}

function inside(root, candidate) {
  const relative = path.relative(root, candidate);
  return relative !== ".." && !relative.startsWith(".." + path.sep) && !path.isAbsolute(relative);
}

function readManifestName(dir) {
  const fallback = path.basename(dir) || dir;
  try {
    const text = fs.readFileSync(path.join(dir, MANIFEST_NAME), "utf8");
    const parsed = parseToml(text);
    return typeof parsed?.name === "string" && parsed.name.trim() ? parsed.name.trim() : fallback;
  } catch {
    return fallback;
  }
}

export function hasManifest(dir) {
  if (!dir) return false;
  const stat = fs.lstatSync(path.join(dir, MANIFEST_NAME), { throwIfNoEntry: false });
  return Boolean(stat && stat.isFile() && !stat.isSymbolicLink());
}

/**
 * Shallowly discover texsys projects inside a workspace folder.
 * Excludes hidden directories, build caches, virtualenvs, and symlinks.
 */
export function discoverProjects(root, { maxDepth = 2, maxDirs = 400, maxProjects = 32 } = {}) {
  if (!root) return { rootHasManifest: false, projects: [] };
  const rootHasManifest = hasManifest(root);
  const projects = [];
  if (rootHasManifest) {
    projects.push({ name: readManifestName(root), path: "" });
  }

  let visited = 0;
  const queue = [{ dir: root, depth: 0 }];
  while (queue.length && visited < maxDirs && projects.length < maxProjects) {
    const current = queue.shift();
    if (current.depth >= maxDepth) continue;
    let entries;
    try {
      entries = fs.readdirSync(current.dir, { withFileTypes: true });
    } catch {
      continue;
    }
    entries.sort((a, b) => a.name.localeCompare(b.name));
    for (const entry of entries) {
      if (visited >= maxDirs || projects.length >= maxProjects) break;
      if (entry.isSymbolicLink() || !entry.isDirectory()) continue;
      if (entry.name.startsWith(".") || SKIP_DIRS.has(entry.name)) continue;
      visited += 1;
      const childDir = path.join(current.dir, entry.name);
      if (hasManifest(childDir)) {
        projects.push({
          name: readManifestName(childDir),
          path: toPosix(path.relative(root, childDir)),
        });
      }
      if (current.depth + 1 < maxDepth) {
        queue.push({ dir: childDir, depth: current.depth + 1 });
      }
    }
  }

  return { rootHasManifest, projects };
}

export function resolveWorkspaceProjectDir(root, relativePath = "") {
  if (!root) throw Object.assign(new Error("Open a workspace folder first."), { status: 400 });
  if (typeof relativePath !== "string")
    throw Object.assign(new Error("Invalid project path."), { status: 400 });
  const cleaned = relativePath
    .trim()
    .replace(/\\/g, "/")
    .replace(/^\/+|\/+$/g, "");
  const realRoot = fs.realpathSync(root);
  const candidate = cleaned ? path.resolve(realRoot, cleaned) : realRoot;
  if (!inside(realRoot, candidate))
    throw Object.assign(new Error("Project path is outside the workspace."), { status: 403 });
  const stat = fs.lstatSync(candidate, { throwIfNoEntry: false });
  if (!stat || stat.isSymbolicLink() || !stat.isDirectory())
    throw Object.assign(new Error("Project directory does not exist."), { status: 404 });
  const realTarget = fs.realpathSync(candidate);
  if (!inside(realRoot, realTarget))
    throw Object.assign(new Error("Project path is outside the workspace."), { status: 403 });
  return {
    absolutePath: realTarget,
    relativePath: toPosix(path.relative(realRoot, realTarget)),
  };
}

function manifestText(name) {
  return (
    `schema = 1\n` +
    `name = ${JSON.stringify(name)}\n\n` +
    `[layout]\n` +
    `source = "src"\n` +
    `assets = "assets"\n` +
    `build = "build"\n`
  );
}

/**
 * Initialize a minimal texsys project without overwriting existing files.
 * Matches `texsys init` layout conventions in `src/texsys/project.py`.
 */
export function initializeTexsysProject(root, relativePath = "") {
  const target = resolveWorkspaceProjectDir(root, relativePath);
  const dir = target.absolutePath;
  const layoutDirs = ["src", "assets", "build"];
  for (const name of layoutDirs) {
    const p = path.join(dir, name);
    const st = fs.lstatSync(p, { throwIfNoEntry: false });
    if (st && !st.isDirectory()) {
      throw Object.assign(new Error(`Layout path '${name}' is not a directory.`), { status: 409 });
    }
  }
  const gitignorePath = path.join(dir, ".gitignore");
  const gitignoreStat = fs.lstatSync(gitignorePath, { throwIfNoEntry: false });
  if (gitignoreStat && !gitignoreStat.isFile()) {
    throw Object.assign(new Error("Expected a file at .gitignore."), { status: 409 });
  }

  const created = [];
  const manifestPath = path.join(dir, MANIFEST_NAME);
  if (!fs.existsSync(manifestPath)) {
    const projectName = path.basename(dir) || "texsys-project";
    fs.writeFileSync(manifestPath, manifestText(projectName), { flag: "wx", encoding: "utf8" });
    created.push(MANIFEST_NAME);
  }
  for (const name of layoutDirs) {
    const p = path.join(dir, name);
    if (!fs.existsSync(p)) {
      fs.mkdirSync(p, { recursive: true });
      created.push(`${name}/`);
    }
  }
  if (!fs.existsSync(gitignorePath)) {
    fs.writeFileSync(gitignorePath, "/build/\n", { flag: "wx", encoding: "utf8" });
    created.push(".gitignore");
  }
  return { ...target, created };
}
