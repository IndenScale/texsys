#!/usr/bin/env bun
/** 从已校验的参考设计离线视图及其实际三维模型录制施工时序。 */
import { createHash } from "node:crypto";
import { mkdtemp, mkdir, rename, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { file as bunFile, spawn, write } from "bun";

const root = resolve("examples/datacenter-reference-design/build/delivery");
const out = resolve("build/aidc-demonstration");
const chrome = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const receipt = await bunFile(join(root, "manifest.json")).json();
const source = await bunFile(join(root, "index.html")).text();
if ("sha256:" + createHash("sha256").update(source).digest("hex") !== receipt.files["index.html"])
  throw new Error("离线视图不匹配，请重新构建");
const fps = 24,
  seconds = 30;
const tmp = await mkdtemp(join(tmpdir(), "texsys-movie-"));
await mkdir(out, { recursive: true });

// Executed next to the viewer script in a disposable copy, using its renderer and data.
/* global data, plan, renderer, tasks, palette, it, selection, layers */
function render(indices, rate, snapshot) {
  if (!renderer || data.snapshot !== snapshot) throw new Error("缺少三维场景或快照不符");
  const canvas = document.createElement("canvas"),
    ctx = canvas.getContext("2d");
  canvas.width = 1920;
  canvas.height = 1080;
  const sheet = document.createElement("canvas"),
    scene = sheet.getContext("2d");
  const w = (sheet.width = 1480),
    h = (sheet.height = 864);
  const end = plan.duration_days,
    a = plan.activities;
  const mid = [
    (plan.boundary_m[2] + plan.boundary_m[0]) / 2,
    (plan.boundary_m[3] + plan.boundary_m[1]) / 2,
  ];
  const racks = Object.values(selection.assets).filter(
    (x) => x.family === "liquid-cooled-rack",
  ).length;
  const ink = "#102d40",
    sub = "#456173",
    accent = "#006f69";
  function text(s, x, y, size, color = ink, bold = 500, align = "left", limit = 1350) {
    ctx.fillStyle = color;
    ctx.font = bold + " " + size + 'px "PingFang SC",system-ui,sans-serif';
    ctx.textAlign = align;
    ctx.fillText(s, x, y, limit);
  }
  function rect(x, y, width, height, color) {
    ctx.fillStyle = color;
    ctx.fillRect(x, y, width, height);
  }
  const sequence = [
    [3, a.footing.finish],
    [5, a.cure.finish],
    [8, a.plant.finish],
    [10, a.frame.finish],
    [12, a.supply.finish],
    [13, a.pods.start + 1],
    [18, a.pods.finish],
    [19, a.shell.finish],
    [21, a.fiber.finish],
    [22.5, a.distribution.finish],
    [24, a.water.finish],
    [25, a.hydro.finish],
    [26, a.energize.finish],
    [27, a.integrate.finish],
    [28, end],
  ];
  const easing = (t) => 0.5 - 0.5 * Math.cos(Math.PI * Math.max(0, Math.min(1, t)));
  function at(t) {
    for (let i = 1; i < sequence.length; i++) {
      const [t0, n0] = sequence[i - 1],
        [t1, n1] = sequence[i];
      if (t < t1) return Math.floor(n0 + ((n1 - n0) * (t - t0)) / (t1 - t0));
    }
    return end;
  }
  const result = [];
  for (const i of indices) {
    const time = i / rate,
      intro = time < 3,
      day = intro ? end : at(time);
    const close = intro ? 0 : easing((time - 8.5) / 4.5) - easing((time - 17.6) / 2.7);
    const yaw = intro
      ? -0.47 + time * 0.064
      : -0.47 + 0.54 * easing((time - 3) / 14) - 0.52 * easing((time - 17) / 13);
    const pitch = intro ? 0.69 : 0.67 + 0.22 * close - 0.13 * easing((time - 20) / 10);
    const c = Math.cos(yaw),
      s = Math.sin(yaw),
      d = Math.cos(pitch),
      f = Math.sin(pitch);
    const scale = Math.min(
      (w - 32) / (mid[0] * 2 * c + mid[1] * 2 * Math.abs(s)),
      (h - 20) / ((mid[0] * 2 * Math.abs(s) + mid[1] * 2 * c) * f + 10 * d),
    );
    const enclosed = !intro && day >= a.shell.finish && day < a.fiber.finish;
    scene.clearRect(0, 0, w, h);
    const visible = renderer.draw({
      ctx: scene,
      w,
      h,
      pan: [0, 0],
      hidden: new Set(enclosed ? [] : ["roof", "shell"]),
      selected: null,
      day,
      center: [mid[0] - 16.5 * close, mid[1] - 12 * close, 2],
      scale: scale * (1 + close * 0.94),
      rotation: [c, s, d, f],
      mid,
      colors: palette,
      dark: false,
    });
    if (!visible) throw new Error("模型缺失");
    rect(0, 0, 1920, 1080, "#e8eff2");
    ctx.drawImage(sheet, 0, 108);
    rect(0, 0, 1920, 108, "#ffffff");
    rect(0, 0, 12, 108, accent);
    text("TexSys", 48, 68, 39, accent, 750);
    text("液冷智算中心", 232, 68, 38, ink, 700);
    text(
      it / 1000 + " MW    /    " + racks + " 柜    /    " + end + " 天施工推演",
      520,
      66,
      27,
      sub,
    );
    text("合成场地     ·     方案阶段     ·     待专业复核", 1876, 65, 24, sub, 500, "right");
    rect(1480, 108, 440, 864, "#f9fcfc");
    text(intro ? "全站预览" : "第 " + day + " 天", 1510, 174, 39, accent, 650);
    text(
      intro
        ? "第 " + a.footing.finish + " 天起回放"
        : tasks.filter((x) => x.finish <= day).length + " / " + tasks.length + " 项完成",
      1884,
      170,
      23,
      sub,
      500,
      "right",
    );
    const current = tasks.filter((x) => day > x.start && day <= x.finish);
    tasks.forEach((task, n) => {
      const active = !intro && current.includes(task),
        done = task.finish <= day;
      const y = 230 + n * 44;
      if (active) rect(1480, y - 31, 440, 42, "#d7eeea");
      text(String(task.start + 1).padStart(2, "0"), 1510, y, 20, active ? accent : sub, 600);
      text(
        task.name,
        1563,
        y,
        22,
        active ? accent : done ? ink : sub,
        active ? 700 : 500,
        "left",
        297,
      );
      const ratio = Math.max(0, Math.min(1, (day - task.start) / task.days));
      rect(1866, y - 15, 26, 9, "#dde5e8");
      rect(1866, y - 15, 26 * ratio, 9, active ? accent : "#6c9a9b");
    });
    rect(0, 972, 1920, 108, "#fff");
    rect(0, 972, (1920 * day) / end, 6, accent);
    text(
      day <= a.pods.start ? "分步安装" : enclosed ? "围护封闭" : "剖开屋面和围护",
      46,
      1038,
      24,
      ink,
      650,
    );
    text(visible.toLocaleString("en-US") + " 个可见图元", 282, 1038, 24, sub);
    let x = 594;
    for (const key of ["rack", "plant", "power", "supply", "return", "fiber", "steel"]) {
      rect(x, 1019, 18, 18, palette(key));
      text(layers[key][0], x + 28, 1038, 23);
      x += layers[key][0].length * 23 + 62;
    }
    text("版本 " + snapshot.slice(7, 17), 1876, 1038, 22, sub, 500, "right");
    result.push(canvas.toDataURL("image/jpeg", 0.955).split(",")[1]);
  }
  document.body.textContent = "FRAMES_BEGIN" + JSON.stringify(result) + "FRAMES_END";
}

async function command(argv) {
  const proc = spawn(argv, { stdout: "pipe", stderr: "pipe", timeout: 180000 });
  const [value, err, code] = await Promise.all([
    new Response(proc.stdout).text(),
    new Response(proc.stderr).text(),
    proc.exited,
  ]);
  if (code !== 0) throw new Error(err.slice(-1000));
  return value;
}

try {
  const page = join(tmp, "recorder.html");
  const preview = process.argv.includes("--preview");
  const frames = preview
    ? [1, 3.5, 10, 14, 17, 19.5, 22, 24, 29].map((x) => x * fps)
    : Array.from({ length: fps * seconds }, (_, i) => i);
  for (let start = 0; start < frames.length; start += 48) {
    const indices = frames.slice(start, start + 48);
    await write(
      page,
      source
        .replace("<head>", () => '<head><base href="' + pathToFileURL(root + "/").href + '">')
        .replace(
          "</body>",
          () =>
            "<script>try {(" +
            render.toString() +
            ")(" +
            JSON.stringify(indices) +
            "," +
            fps +
            "," +
            JSON.stringify(receipt.snapshot) +
            ")} catch(e){document.body.textContent=String(e)}</script></body>",
        ),
    );
    const dom = await command([
      chrome,
      "--headless=new",
      "--no-first-run",
      "--disable-background-networking",
      "--user-data-dir=" + join(tmp, "profile"),
      "--dump-dom",
      pathToFileURL(page).href,
    ]);
    const match = dom.match(/<body[^>]*>FRAMES_BEGIN(\[.*?\])FRAMES_END/);
    if (!match) throw new Error("Chrome 未返回完整的三维画面 " + dom.slice(-230));
    const images = JSON.parse(match[1]);
    if (images.length !== indices.length) throw new Error("帧数不足");
    for (const [n, i] of indices.entries()) {
      const frame = join(preview ? out : tmp, "view-" + String(i).padStart(4, "0") + ".jpg");
      await write(frame, Buffer.from(images[n], "base64"));
    }
    console.log(start + indices.length + " / " + frames.length);
  }
  if (!preview) {
    const video = join(tmp, "installation.mp4");
    await command([
      "ffmpeg",
      "-nostdin",
      "-loglevel",
      "error",
      "-framerate",
      String(fps),
      "-i",
      join(tmp, "view-%04d.jpg"),
      "-c:v",
      "libx264",
      "-crf",
      "16",
      "-preset",
      "fast",
      "-pix_fmt",
      "yuv420p",
      "-movflags",
      "+faststart",
      "-metadata",
      "comment=" + receipt.snapshot,
      video,
    ]);
    const check = JSON.parse(
      await command(["ffprobe", "-v", "error", "-show_streams", "-of", "json", video]),
    ).streams[0];
    if (+check.nb_frames !== frames.length || check.width !== 1920 || check.height !== 1080)
      throw new Error("录制结果不完整");
    await rename(video, join(out, "installation.mp4"));
  }
} finally {
  await rm(tmp, { recursive: true, force: true });
}
