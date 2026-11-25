import { createHash } from "node:crypto";
import { execFileSync } from "node:child_process";
import { cp, mkdir, readFile, rm, stat, writeFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

const scriptsDir = fileURLToPath(new URL(".", import.meta.url));
const docsSiteDir = path.resolve(scriptsDir, "..");
const repoRoot = path.resolve(docsSiteDir, "..");
const distDir = path.join(docsSiteDir, ".vitepress", "dist");
const downloadsDir = path.join(distDir, "downloads");
const registryDistDir = path.join(distDir, "registry");
const manifestPath = path.join(docsSiteDir, ".vitepress", "data", "release-manifest.json");

const manifest = JSON.parse(await readFile(manifestPath, "utf8"));
const vsixInfo = manifest.tracks.vscode.vsix;
const vsixSource = path.join(repoRoot, vsixInfo.sourceRelPath);

await mkdir(downloadsDir, { recursive: true });

async function fileDigestInfo(filePath, publicHref) {
  const bytes = await readFile(filePath);
  return {
    filename: path.basename(filePath),
    href: publicHref,
    sizeBytes: bytes.length,
    sha256: createHash("sha256").update(bytes).digest("hex"),
  };
}

const checksums = {
  version: manifest.version,
  channel: manifest.channel,
  generatedAt: new Date().toISOString(),
  artifacts: [],
  remoteAssets: [],
};

try {
  const fileStat = await stat(vsixSource);
  if (!fileStat.isFile()) {
    throw new Error(`Expected VSIX file at ${vsixSource}`);
  }
  const dest = path.join(downloadsDir, vsixInfo.filename);
  await cp(vsixSource, dest);
  const vsixDigest = await fileDigestInfo(dest, vsixInfo.href);
  checksums.artifacts.push(vsixDigest);
  console.log(
    `Synced ${vsixInfo.filename} (${vsixDigest.sizeBytes} bytes, sha256=${vsixDigest.sha256.slice(0, 12)}...)`,
  );
} catch (error) {
  throw new Error(
    `Failed to sync VSIX artifact from ${vsixSource}. Run 'node integrations/vscode/package-vsix.mjs' first. Cause: ${error.message}`,
    { cause: error },
  );
}

for (const scriptName of ["install.sh", "install.ps1"]) {
  const scriptDest = path.join(distDir, scriptName);
  const scriptStat = await stat(scriptDest).catch(() => null);
  if (!scriptStat?.isFile()) {
    throw new Error(`Missing installer script in dist output: ${scriptDest}`);
  }
  checksums.artifacts.push(await fileDigestInfo(scriptDest, `/${scriptName}`));
}

const releaseDir = path.join(repoRoot, "build", "release", `v${manifest.version}`);
const prebuiltRegistry = path.join(releaseDir, "registry");
const prebuiltIndex = path.join(prebuiltRegistry, "index.json");

await rm(registryDistDir, { recursive: true, force: true });
const hasPrebuiltRegistry = await stat(prebuiltIndex)
  .then((st) => st.isFile())
  .catch(() => false);

if (hasPrebuiltRegistry) {
  await cp(prebuiltRegistry, registryDistDir, { recursive: true });
  console.log(`Synced prebuilt static TPM registry from ${prebuiltRegistry}`);
} else {
  execFileSync(
    "uv",
    ["run", "--locked", "tools/export_static_registry.py", "--output", registryDistDir],
    { cwd: repoRoot, stdio: "inherit" },
  );
}

const releaseAssetsPath = path.join(releaseDir, "release-assets.json");
const hasReleaseAssets = await stat(releaseAssetsPath)
  .then((st) => st.isFile())
  .catch(() => false);

if (hasReleaseAssets) {
  const releaseAssets = JSON.parse(await readFile(releaseAssetsPath, "utf8"));
  checksums.remoteAssets = releaseAssets.assets ?? [];
}

await writeFile(
  path.join(downloadsDir, "checksums.json"),
  JSON.stringify(checksums, null, 2) + "\n",
  "utf8",
);
