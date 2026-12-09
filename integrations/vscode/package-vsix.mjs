import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(here, "..", "..");
const pkg = JSON.parse(fs.readFileSync(path.join(here, "package.json"), "utf8"));

// Ensure dist and schemas are freshly built
execFileSync(process.execPath, [path.join(here, "build.mjs")], { stdio: "inherit" });

const outDir = path.join(here, "build");
fs.mkdirSync(outDir, { recursive: true });
const vsixPath = path.join(outDir, `${pkg.name}-${pkg.version}.vsix`);

const pythonCandidates = [
  path.join(
    repoRoot,
    ".venv",
    process.platform === "win32" ? "Scripts" : "bin",
    process.platform === "win32" ? "python.exe" : "python",
  ),
  "python3",
];
const py = pythonCandidates.find((c) => c === "python3" || fs.existsSync(c)) ?? "python3";

const pyScript = `
import json, pathlib, sys, zipfile

ext_dir = pathlib.Path(sys.argv[1])
out_file = pathlib.Path(sys.argv[2])
pkg = json.loads((ext_dir / "package.json").read_text(encoding="utf-8"))

content_types = """<?xml version="1.0" encoding="utf-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension=".json" ContentType="application/json"/>
  <Default Extension=".js" ContentType="application/javascript"/>
  <Default Extension=".css" ContentType="text/css"/>
  <Default Extension=".map" ContentType="application/json"/>
  <Default Extension=".md" ContentType="text/markdown"/>
  <Default Extension=".vsixmanifest" ContentType="text/xml"/>
</Types>
"""

manifest = f"""<?xml version="1.0" encoding="utf-8"?>
<PackageManifest Version="2.0.0" xmlns="http://schemas.microsoft.com/developer/vsx-schema/2011">
  <Metadata>
    <Identity Language="en-US" Id="{pkg['name']}" Version="{pkg['version']}" Publisher="{pkg['publisher']}"/>
    <DisplayName>{pkg['displayName']}</DisplayName>
    <Description xml:space="preserve">{pkg['description']}</Description>
    <Categories>{",".join(pkg.get("categories", []))}</Categories>
  </Metadata>
  <Installation>
    <InstallationTarget Id="Microsoft.VisualStudio.Code"/>
  </Installation>
  <Dependencies/>
  <Assets>
    <Asset Type="Microsoft.VisualStudio.Code.Manifest" Path="extension/package.json" Addressable="true"/>
    <Asset Type="Microsoft.VisualStudio.Services.Content.Details" Path="extension/README.md" Addressable="true"/>
  </Assets>
</PackageManifest>
"""

files = [
  ext_dir / "package.json",
  ext_dir / "README.md",
  *(ext_dir / "dist").glob("*"),
  *(ext_dir / "schemas").glob("*.json"),
]

with zipfile.ZipFile(out_file, "w", compression=zipfile.ZIP_DEFLATED) as zf:
  zf.writestr("[Content_Types].xml", content_types)
  zf.writestr("extension.vsixmanifest", manifest)
  for f in sorted(files):
    if f.is_file():
      zf.write(f, f"extension/{f.relative_to(ext_dir).as_posix()}")

print(f"Packaged VSIX: {out_file} ({out_file.stat().st_size} bytes)")
`;

execFileSync(py, ["-c", pyScript, here, vsixPath], { stdio: "inherit" });
