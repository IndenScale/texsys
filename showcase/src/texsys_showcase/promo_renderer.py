"""Promotional-film Cycles Metal GPU & CAD-backed showcase pipeline for TexSys."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_CAD_GLB_DIR = REPO_ROOT / "build" / "cad-cache" / "glb"
DEFAULT_PROMO_DIR = REPO_ROOT / "output" / "showcase-promo-2026-12-10"
BLENDER_STILLS_SCRIPT = REPO_ROOT / "tools" / "render_blender_promo.py"
BLENDER_COLOSSUS_SCRIPT = REPO_ROOT / "tools" / "render_colossus2_promo.py"


def find_blender_executable() -> str:
  for cand in (
    shutil.which("blender"),
    "/opt/homebrew/bin/blender",
    "/Applications/Blender.app/Contents/MacOS/Blender",
  ):
    if cand and Path(cand).exists():
      return str(cand)
  raise FileNotFoundError("Blender 5.x CLI not found on PATH.")


def ensure_compiled_pdk_glbs(
  *,
  cad_glb_dir: Path | str = DEFAULT_CAD_GLB_DIR,
  slugs: list[str] | None = None,
) -> dict[str, Path]:
  """Ensure required OpenSCAD parametric PBR GLBs exist (compiling missing entries automatically)."""
  glb_dir = Path(cad_glb_dir).expanduser().resolve()
  required = slugs or [
    "supermicro-4u-hgx-h100-dlc",
    "supermicro-4u-hgx-h200-dlc",
    "supermicro-4u-hgx-b200-dlc",
    "supermicro-48u-dlc2-rack",
    "nvidia-gb200-nvl72-rack",
    "nvidia-gb300-nvl72-rack",
    "nvidia-sn5600-switch",
    "carrier-30xv-500t-air-chiller",
    "tesla-megapack-2xl-bess",
    "solar-smt130-mobile-turbine",
    "cat-3516e-3000kw-genset",
    "vertiv-liebert-cw-300kw-crah",
    "vertiv-liebert-xdu1350-cdu",
  ]
  missing = [s for s in required if not (glb_dir / f"{s}.glb").is_file()]
  if missing:
    compiler = REPO_ROOT / "packages" / "aidc-vendor-pdk" / "tools" / "compile_scad_pdk.py"
    if not compiler.is_file():
      raise FileNotFoundError(f"Missing CAD compiler script: {compiler}")
    cmd = [os.environ.get("PYTHON", "python3"), str(compiler)]
    for s in missing:
      cmd.extend(["--slug", s])
    subprocess.run(cmd, cwd=REPO_ROOT, check=True, timeout=300)
  return {s: glb_dir / f"{s}.glb" for s in required}


def build_colossus2_promo_spec(repo_root: Path | str = REPO_ROOT) -> dict[str, Any]:
  """Build authoritative hero-PBR + white-model scene manifest for Colossus 2 promotional film."""
  from texsys_showcase.satellite_twin import (
    DEFAULT_COLOSSUS2_ORTHO,
    HALL_CX,
    HALL_CY,
    HALL_H,
    HALL_L,
    HALL_W,
    HALL_X0,
    HALL_X1,
    HALL_Y0,
    HALL_Y1,
    TRESTLE_Y,
    _colossus2_base_arrays,
    _colossus2_interior_clusters,
    build_colossus2_act2_cutaway_trace,
  )

  root = Path(repo_root).expanduser().resolve()
  arrays = _colossus2_base_arrays(root)
  clusters = _colossus2_interior_clusters(root)
  act2 = build_colossus2_act2_cutaway_trace(root, offline=not DEFAULT_COLOSSUS2_ORTHO.is_file())

  return {
    "schema_version": 1,
    "project": "xAI Colossus 2 · 5420 Tulane Rd Memphis",
    "style_contract": "hero-pbr-over-white-model-clay",
    "ortho_path": str(DEFAULT_COLOSSUS2_ORTHO) if DEFAULT_COLOSSUS2_ORTHO.is_file() else "",
    "hall": {
      "x0": HALL_X0,
      "x1": HALL_X1,
      "y0": HALL_Y0,
      "y1": HALL_Y1,
      "cx": HALL_CX,
      "cy": HALL_CY,
      "w": HALL_W,
      "l": HALL_L,
      "h": HALL_H,
      "trestle_y": TRESTLE_Y,
    },
    "exterior_arrays": arrays,
    "interior_clusters": clusters,
    "sector_b_units": act2["morph_entities"],
    "sector_b_pipes": act2["pipe_entities"],
    "meta": {
      "chillers": len(arrays["chillers"]),
      "megapacks": len(arrays["megapacks"]),
      "solar_turbines": len(arrays["solar_turbines"]),
      "cat_gensets": len(arrays["cat_gensets"]),
      "cooling_cells": len(arrays["cooling_cells"]),
      "sector_b_racks": act2["meta"]["racks_placed"],
      "sector_b_cdus": act2["meta"]["cdus_placed"],
      "sector_b_crahs": act2["meta"]["crah_count"],
    },
  }


def render_pdk_hero_stills(
  output_dir: Path | str = DEFAULT_PROMO_DIR / "stills",
  *,
  samples: int = 64,
  width: int = 1920,
  height: int = 1080,
) -> dict[str, Any]:
  """Render 4 studio Cycles Metal GPU macro stills of compiled OpenSCAD PDK assemblies."""
  blender_bin = find_blender_executable()
  ensure_compiled_pdk_glbs()
  out = Path(output_dir).expanduser().resolve()
  out.mkdir(parents=True, exist_ok=True)
  rep_json = out / "stills_report.json"

  env = dict(os.environ)
  src_dir = f"{(REPO_ROOT / 'showcase' / 'src').resolve()}:{(REPO_ROOT / 'src').resolve()}"
  env["PYTHONPATH"] = f"{src_dir}:{env.get('PYTHONPATH', '')}".rstrip(":")
  proc = subprocess.run(
    [
      blender_bin,
      "-b",
      "--python",
      str(BLENDER_STILLS_SCRIPT),
      "--",
      "--glb-dir",
      str(DEFAULT_CAD_GLB_DIR),
      "--out-dir",
      str(out),
      "--samples",
      str(samples),
      "--width",
      str(width),
      "--height",
      str(height),
      "--report",
      str(rep_json),
    ],
    cwd=REPO_ROOT,
    env=env,
    capture_output=True,
    text=True,
    check=False,
    timeout=600,
  )
  if proc.returncode != 0 or not rep_json.is_file():
    raise RuntimeError(f"Blender studio still render failed:\n{proc.stderr}\n{proc.stdout}")
  return json.loads(rep_json.read_text(encoding="utf-8"))


def render_colossus2_promo(
  output_dir: Path | str = DEFAULT_PROMO_DIR,
  *,
  mode: str = "stills",
  shot: str = "",
  samples: int = 32,
  width: int = 1920,
  height: int = 1080,
) -> dict[str, Any]:
  """Render Hero PBR + Architectural White-Model Colossus 2 master stills or cinematic MP4 shots."""
  blender_bin = find_blender_executable()
  ensure_compiled_pdk_glbs()
  out = Path(output_dir).expanduser().resolve()
  out.mkdir(parents=True, exist_ok=True)
  spec_json = out / "colossus2_promo_spec.json"
  rep_json = out / f"colossus2_{mode}_report.json"

  spec = build_colossus2_promo_spec(REPO_ROOT)
  spec_json.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")

  env = dict(os.environ)
  src_dir = f"{(REPO_ROOT / 'showcase' / 'src').resolve()}:{(REPO_ROOT / 'src').resolve()}"
  env["PYTHONPATH"] = f"{src_dir}:{env.get('PYTHONPATH', '')}".rstrip(":")
  proc = subprocess.run(
    [
      blender_bin,
      "-b",
      "--python",
      str(BLENDER_COLOSSUS_SCRIPT),
      "--",
      "--spec",
      str(spec_json),
      "--glb-dir",
      str(DEFAULT_CAD_GLB_DIR),
      "--out-dir",
      str(out),
      "--mode",
      mode,
      "--shot",
      shot,
      "--samples",
      str(samples),
      "--width",
      str(width),
      "--height",
      str(height),
      "--report",
      str(rep_json),
    ],
    cwd=REPO_ROOT,
    env=env,
    capture_output=True,
    text=True,
    check=False,
    timeout=3600,
  )
  if proc.returncode != 0 or not rep_json.is_file():
    raise RuntimeError(f"Blender Colossus 2 promo render failed:\n{proc.stderr}\n{proc.stdout}")
  return json.loads(rep_json.read_text(encoding="utf-8"))


def _render_editorial_title_card_png(
  out_png: Path,
  *,
  index_label: str,
  headline: str,
  subline: str,
  width: int = 1920,
  height: int = 1080,
) -> None:
  """Render an ultra-clean transparent architectural lower-third title overlay PNG via Playwright."""
  node_bin = shutil.which("node")
  if not node_bin:
    raise FileNotFoundError("node not found for lower-third overlay generation.")
  out_png.parent.mkdir(parents=True, exist_ok=True)
  js = r"""
const fs = require("fs");
const os = require("os");
const path = require("path");
function loadPlaywright() {
  for (const cand of [
    path.join(process.cwd(), "node_modules", "playwright"),
    path.join(path.dirname(process.execPath), "..", "lib", "node_modules", "playwright"),
  ]) {
    if (fs.existsSync(cand)) return require(cand);
  }
  return require("playwright");
}
function findChromium(pw) {
  try {
    const p = pw.chromium.executablePath();
    if (p && fs.existsSync(p)) return p;
  } catch {}
  const cacheDir = path.join(os.homedir(), "Library", "Caches", "ms-playwright");
  if (fs.existsSync(cacheDir)) {
    for (const d of fs.readdirSync(cacheDir).sort().reverse()) {
      for (const bin of [
        path.join(cacheDir, d, "chrome-mac-arm64", "Google Chrome for Testing.app", "Contents", "MacOS", "Google Chrome for Testing"),
        path.join(cacheDir, d, "chrome-headless-shell-mac-arm64", "chrome-headless-shell"),
      ]) {
        if (fs.existsSync(bin)) return bin;
      }
    }
  }
  return undefined;
}
(async () => {
  const [outPng, idx, head, sub, wStr, hStr] = process.argv.slice(2);
  const w = Number(wStr), h = Number(hStr);
  const pw = loadPlaywright();
  const executablePath = findChromium(pw);
  const browser = await pw.chromium.launch({ headless: true, ...(executablePath ? { executablePath } : {}) });
  const page = await browser.newPage({ viewport: { width: w, height: h }, deviceScaleFactor: 1 });
  const html = `<!doctype html><html><body style="margin:0;width:${w}px;height:${h}px;background:transparent;overflow:hidden;font-family:-apple-system,BlinkMacSystemFont,'PingFang SC','Inter',sans-serif;">
    <div style="position:absolute;left:72px;bottom:64px;display:flex;align-items:stretch;gap:18px;background:rgba(20,24,30,0.72);backdrop-filter:blur(10px);padding:16px 28px 16px 20px;border-left:4px solid #c98216;border-radius:4px;box-shadow:0 12px 32px rgba(0,0,0,0.28);">
      <div style="font-size:28px;font-weight:700;color:#e5a93b;letter-spacing:0.08em;line-height:1.1;align-self:center;">${idx}</div>
      <div style="width:1px;background:rgba(255,255,255,0.20);"></div>
      <div>
        <div style="font-size:22px;font-weight:600;color:#f8fafc;letter-spacing:0.06em;margin-bottom:4px;">${head}</div>
        <div style="font-size:14px;font-weight:400;color:#cbd5e1;letter-spacing:0.05em;">${sub}</div>
      </div>
    </div>
    <div style="position:absolute;right:64px;top:48px;font-size:12px;font-weight:600;color:rgba(24,28,36,0.78);background:rgba(244,242,236,0.82);padding:7px 14px;border-radius:3px;letter-spacing:0.12em;">
      TEXSYS · OPENSCAD CAD + CYCLES PBR · CONCEPT TWIN
    </div>
  </body></html>`;
  await page.setContent(html, { waitUntil: "domcontentloaded" });
  await page.screenshot({ path: outPng, omitBackground: true });
  await browser.close();
})();
"""
  tmp_js = out_png.with_suffix(".cjs")
  tmp_js.write_text(js, encoding="utf-8")
  try:
    subprocess.run(
      [node_bin, str(tmp_js), str(out_png), index_label, headline, subline, str(width), str(height)],
      cwd=REPO_ROOT,
      check=True,
      capture_output=True,
      text=True,
      timeout=60,
    )
  finally:
    tmp_js.unlink(missing_ok=True)


def stitch_colossus2_promo_film(
  promo_dir: Path | str = DEFAULT_PROMO_DIR,
  output_mp4: Path | str | None = None,
  *,
  fps: int = 24,
  fade_sec: float = 0.6,
) -> dict[str, Any]:
  """Encode 4 Cycles shot frame sequences with minimal architectural lower-thirds & xfade dissolves."""
  ffmpeg_bin = shutil.which("ffmpeg")
  if not ffmpeg_bin:
    raise FileNotFoundError("ffmpeg executable not found.")
  root_dir = Path(promo_dir).expanduser().resolve()
  out_mp4 = Path(output_mp4).expanduser().resolve() if output_mp4 else (root_dir / "colossus2-promo-film.mp4")
  out_mp4.parent.mkdir(parents=True, exist_ok=True)

  shot_meta = [
    ("shot1_campus_aerial", "01", "5420 TULANE MEMPHIS · CAMPUS DIGITAL TWIN", "White-Model Parcel & 517×182 m Legacy Shell · 112 Carrier 30XV Chillers · 68 Megapacks"),
    ("shot2_cutaway_retrofit", "02", "BROWNFIELD RETROFIT · ARCHITECTURAL CUTAWAY", "Alabaster Structural H-Beams & Open-Web Roof Trusses Framing PBR Compute Pod B"),
    ("shot3_hall_aisle_macro", "03", "SECTOR B SUPERPOD · OPENSCAD PBR & FLANGED MEP", "Supermicro 48U DLC-2 (H100/H200/B200) · NVIDIA NVL72 · SN5600 · +1.30 m Orthogonal U-Bends"),
    ("shot4_power_yard_glide", "04", "BRIDGE POWER & 212 M TRESTLE INFRASTRUCTURE", "6× Solar SMT-130 Mobile Turbines · 8× CAT 3516E Corrugated Gensets · Open-Web Steel Bridge"),
  ]

  clip_paths: list[Path] = []
  durations: list[float] = []
  clips_dir = root_dir / "clips"
  clips_dir.mkdir(parents=True, exist_ok=True)

  for sid, num, head, sub in shot_meta:
    fdir = root_dir / "frames" / sid
    frames = sorted(fdir.glob("frame_*.png"))
    if not frames:
      raise FileNotFoundError(f"Missing rendered frames for {sid} in {fdir}")
    dur = len(frames) / float(fps)
    durations.append(dur)
    plate = clips_dir / f"{sid}_title.png"
    _render_editorial_title_card_png(plate, index_label=num, headline=head, subline=sub)
    clip = clips_dir / f"{sid}.mp4"
    # Fade lower-third cleanly in/out within shot duration
    fade_out_t = max(0.5, dur - 0.5)
    subprocess.run(
      [
        ffmpeg_bin,
        "-y",
        "-framerate",
        str(fps),
        "-i",
        str(fdir / "frame_%04d.png"),
        "-loop",
        "1",
        "-i",
        str(plate),
        "-filter_complex",
        f"[1:v]format=rgba,fade=t=in:st=0.2:d=0.4:alpha=1,fade=t=out:st={fade_out_t:.2f}:d=0.4:alpha=1[ov];[0:v][ov]overlay=0:0:shortest=1[v]",
        "-map",
        "[v]",
        "-c:v",
        "libx264",
        "-crf",
        "17",
        "-pix_fmt",
        "yuv420p",
        str(clip),
      ],
      check=True,
      capture_output=True,
      text=True,
      timeout=180,
    )
    clip_paths.append(clip)

  # Cross-dissolve all 4 clips cleanly into master promotional MP4
  cmd = [ffmpeg_bin, "-y"]
  for c in clip_paths:
    cmd.extend(["-i", str(c)])
  filter_parts: list[str] = []
  cur = "[0:v]"
  acc_dur = durations[0]
  for i in range(1, len(clip_paths)):
    off = max(0.2, acc_dur - fade_sec)
    nxt = f"[v{i}]" if i < len(clip_paths) - 1 else "[vout]"
    filter_parts.append(f"{cur}[{i}:v]xfade=transition=fade:duration={fade_sec:.2f}:offset={off:.3f}{nxt}")
    cur = nxt
    acc_dur = off + durations[i]
  cmd.extend([
    "-filter_complex",
    ";".join(filter_parts),
    "-map",
    "[vout]",
    "-c:v",
    "libx264",
    "-crf",
    "17",
    "-pix_fmt",
    "yuv420p",
    "-movflags",
    "+faststart",
    str(out_mp4),
  ])
  subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=180)
  return {
    "output_mp4": str(out_mp4),
    "bytes": out_mp4.stat().st_size,
    "duration_sec": round(acc_dur, 2),
    "shots": len(clip_paths),
  }


