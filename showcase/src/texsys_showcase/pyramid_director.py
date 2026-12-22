"""PB-09: Headless Hybrid Cinema Director for the 5-Layer Representation Pyramid.

Orchestrates the 30-second 1080p benchmark film combining:
  - Act 1a (5.0s @ 24fps): PB-06 white-background CAD engineering sheet + 4-agent concurrency cursors
    rendered via Bun + headless Google Chrome CDP.
  - Act 1b (7.0s): 2D->3D architectural lift into the real SimReady 36x24x9m Steel Hall & 24x 45-part
    Supermicro 48U DLC-2 racks + ANSI flanged under-beam U-bends via Blender 5.3 Cycles Metal GPU.
  - Act 2  (9.0s): Compound Fault S2 crisis with animated 1D MOC water-hammer shockwave + real NGSolve
    L3 FEM `.vtu` meshes (`coldplate_cht_fields.vtu` & `em_thermal_fields.vtu`).
  - Act 3  (9.0s): Counterfactual Parallel Universe synchronized split-screen (Left Cand A Failing vs
    Right Cand C* Pareto Survivor with glowing cyan AISC DG-2 beam web sleeves & 24 m3 buffer vessel).

Enforces ``validate_pyramid_trace()`` anti-forgery gate before launching any render process.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any

from texsys.cad_sheet_projector import project_cad_sheet_svg
from texsys.pyramid_trace import validate_pyramid_trace


REPO_ROOT = Path(__file__).resolve().parents[3]
BLENDER_BIN = Path("/opt/homebrew/bin/blender")
FFMPEG_BIN = Path("/opt/homebrew/bin/ffmpeg")
BUN_BIN = shutil.which("bun") or "/opt/homebrew/bin/bun"


def render_pyramid_film(
  trace_path: Path,
  output_mp4: Path,
  *,
  work_dir: Path | None = None,
  blender_fps: int = 12,
  output_fps: int = 24,
  samples: int = 16,
  width: int = 1920,
  height: int = 1080,
  stills_only: bool = False,
  cad_svg_path: Path | None = None,
) -> dict[str, Any]:
  """Validate a PyramidSpaceTrace and render the hybrid CAD + Cycles Metal GPU film (or hero stills)."""
  trace_path = trace_path.expanduser().resolve()
  if not trace_path.is_file():
    raise FileNotFoundError(f"PyramidSpaceTrace not found: {trace_path}")

  trace = json.loads(trace_path.read_text(encoding="utf-8"))
  validate_pyramid_trace(trace)

  output_mp4 = output_mp4.expanduser().resolve()
  output_mp4.parent.mkdir(parents=True, exist_ok=True)
  wdir = (work_dir or (output_mp4.parent / "_pyramid_render_work")).expanduser().resolve()
  wdir.mkdir(parents=True, exist_ok=True)

  # 1. Ensure PB-06 CAD plan SVG exists for Candidate A
  if cad_svg_path is None or not cad_svg_path.is_file():
    cad_svg_path = wdir / "mep_plan_cand_a.svg"
    svg_text = project_cad_sheet_svg(trace, kind="mep-plan", candidate_id="cand_a_geo_only")
    cad_svg_path.write_text(svg_text, encoding="utf-8")

  blender_script = REPO_ROOT / "tools" / "render_pyramid_blender.py"
  cad_hud_script = REPO_ROOT / "tools" / "render_cad_hud_overlay.mjs"
  if not BLENDER_BIN.is_file():
    raise RuntimeError(f"Blender binary not found at {BLENDER_BIN}")

  if stills_only:
    stills_dir = output_mp4.parent / "hero_stills"
    report_path = wdir / "stills_report.json"
    subprocess.run(
      [
        str(BLENDER_BIN),
        "--background",
        "--python",
        str(blender_script),
        "--",
        "--trace",
        str(trace_path),
        "--out-dir",
        str(stills_dir),
        "--mode",
        "stills",
        "--samples",
        str(samples),
        "--width",
        str(width),
        "--height",
        str(height),
        "--report",
        str(report_path),
      ],
      check=True,
    )
    return {
      "mode": "stills_only",
      "stills_dir": str(stills_dir),
      "stills": json.loads(report_path.read_text(encoding="utf-8")),
      "cad_svg": str(cad_svg_path),
    }

  # 2. Render Act 1a (5.0s @ output_fps) + 3 transparent Swiss Glass HUD PNGs via Bun + Chrome CDP
  act1a_frames = round(5.0 * output_fps)
  subprocess.run(
    [
      str(BUN_BIN),
      str(cad_hud_script),
      "--trace",
      str(trace_path),
      "--svg",
      str(cad_svg_path),
      "--out-dir",
      str(wdir),
      "--act1a-frames",
      str(act1a_frames),
    ],
    check=True,
  )

  # 3. Render Act 1b, Act 2, Act 3 Left & Right via Blender 5.3 Cycles Metal GPU
  seq_manifest = wdir / "cycles_manifest.json"
  subprocess.run(
    [
      str(BLENDER_BIN),
      "--background",
      "--python",
      str(blender_script),
      "--",
      "--trace",
      str(trace_path),
      "--out-dir",
      str(wdir),
      "--mode",
      "sequence",
      "--samples",
      str(samples),
      "--width",
      str(width),
      "--height",
      str(height),
      "--fps",
      str(blender_fps),
      "--report",
      str(seq_manifest),
    ],
    check=True,
  )

  # 4. Composite each Act with its transparent Swiss Glass HUD PNG & assemble final 24fps H.264 MP4
  seg_1a = wdir / "seg_act1a.mp4"
  seg_1b = wdir / "seg_act1b.mp4"
  seg_2 = wdir / "seg_act2.mp4"
  seg_3 = wdir / "seg_act3.mp4"

  def _run_ff(cmd: list[str]) -> None:
    subprocess.run([str(FFMPEG_BIN), "-y", "-hide_banner", "-loglevel", "error", *cmd], check=True)

  # Act 1a: 2D CAD Sheet (already at output_fps)
  _run_ff([
    "-framerate", str(output_fps),
    "-i", str(wdir / "act1a_cad" / "frame_%04d.png"),
    "-c:v", "libx264", "-crf", "16", "-pix_fmt", "yuv420p",
    str(seg_1a),
  ])

  # Act 1b: Cycles Daylight + HUD overlay (upsample smoothly to output_fps; omit shortest=1 so 1-frame PNG persists)
  _run_ff([
    "-framerate", str(blender_fps),
    "-i", str(wdir / "act1b_daylight" / "frame_%04d.png"),
    "-i", str(wdir / "hud_act1b.png"),
    "-filter_complex", f"[0:v]fps={output_fps}[v0];[v0][1:v]overlay=0:0[out]",
    "-map", "[out]",
    "-c:v", "libx264", "-crf", "16", "-pix_fmt", "yuv420p",
    str(seg_1b),
  ])

  # Act 2: Cycles Crisis + HUD overlay
  _run_ff([
    "-framerate", str(blender_fps),
    "-i", str(wdir / "act2_crisis" / "frame_%04d.png"),
    "-i", str(wdir / "hud_act2.png"),
    "-filter_complex", f"[0:v]fps={output_fps}[v0];[v0][1:v]overlay=0:0[out]",
    "-map", "[out]",
    "-c:v", "libx264", "-crf", "16", "-pix_fmt", "yuv420p",
    str(seg_2),
  ])

  # Act 3: Left Cand A (960x1080) + Right Cand C* (960x1080) hstack + HUD overlay
  _run_ff([
    "-framerate", str(blender_fps),
    "-i", str(wdir / "act3_left_cand_a" / "frame_%04d.png"),
    "-framerate", str(blender_fps),
    "-i", str(wdir / "act3_right_cand_c" / "frame_%04d.png"),
    "-i", str(wdir / "hud_act3.png"),
    "-filter_complex",
    f"[0:v][1:v]hstack=inputs=2,fps={output_fps}[hs];[hs][2:v]overlay=0:0[out]",
    "-map", "[out]",
    "-c:v", "libx264", "-crf", "16", "-pix_fmt", "yuv420p",
    str(seg_3),
  ])

  # Final master assembly with crisp 0.5s cross-dissolves (xfade) between acts
  # Durations: seg_1a=5.0s, seg_1b=7.0s, seg_2=9.0s, seg_3=9.0s -> with 3x 0.5s xfades => 28.5s master film
  _run_ff([
    "-i", str(seg_1a),
    "-i", str(seg_1b),
    "-i", str(seg_2),
    "-i", str(seg_3),
    "-filter_complex",
    "[0:v][1:v]xfade=transition=fade:duration=0.5:offset=4.5[v01];"
    "[v01][2:v]xfade=transition=fade:duration=0.5:offset=11.0[v012];"
    "[v012][3:v]xfade=transition=fade:duration=0.5:offset=19.5[vout]",
    "-map", "[vout]",
    "-c:v", "libx264", "-preset", "slow", "-crf", "17", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
    str(output_mp4),
  ])

  # Extract 4 hero keyframe snapshots directly from the final composited MP4 for QA inspection
  keyframe_dir = output_mp4.parent / "keyframes"
  keyframe_dir.mkdir(parents=True, exist_ok=True)
  keyframes: dict[str, str] = {}
  for label, ts in (
    ("kf_1_act1a_cad", "2.6"),
    ("kf_2_act1b_daylight_3d", "8.2"),
    ("kf_3_act2_crisis_vtu", "15.5"),
    ("kf_4_act3_split_universe", "24.5"),
  ):
    kf_path = keyframe_dir / f"{label}.png"
    _run_ff(["-ss", ts, "-i", str(output_mp4), "-frames:v", "1", str(kf_path)])
    keyframes[label] = str(kf_path)

  return {
    "mode": "film",
    "output_mp4": str(output_mp4),
    "cad_svg": str(cad_svg_path),
    "keyframes": keyframes,
    "duration_s": 28.5,
    "resolution": f"{width}x{height}",
    "fps": output_fps,
  }


def cli_main(argv: list[str] | None = None) -> int:
  p = argparse.ArgumentParser(prog="texsys-showcase", description="Render PB-09 Representation Pyramid benchmark film")
  sub = p.add_subparsers(dest="cmd", required=True)
  rp = sub.add_parser("render-pyramid", help="Render hybrid CAD + Blender Cycles Metal GPU pyramid film")
  rp.add_argument("--trace", required=True, help="Path to *.pyrtrace.json")
  rp.add_argument("--out", required=True, help="Output MP4 path")
  rp.add_argument("--samples", type=int, default=16, help="Cycles samples per frame")
  rp.add_argument("--blender-fps", type=int, default=12, help="Cycles render FPS before 24fps packaging")
  rp.add_argument("--stills-only", action="store_true", help="Only render 4 Cycles hero stills")
  rp.add_argument("--cad-svg", default="", help="Optional pre-compiled PB-06 CAD SVG path")
  args = p.parse_args(argv)

  if args.cmd == "render-pyramid":
    try:
      res = render_pyramid_film(
        Path(args.trace),
        Path(args.out),
        blender_fps=args.blender_fps,
        samples=args.samples,
        stills_only=args.stills_only,
        cad_svg_path=Path(args.cad_svg) if args.cad_svg else None,
      )
      print(json.dumps(res, ensure_ascii=False, indent=2))
      return 0
    except Exception as exc:
      print(f"error: {exc}", file=sys.stderr)
      return 1
  return 2


if __name__ == "__main__":
  raise SystemExit(cli_main())
