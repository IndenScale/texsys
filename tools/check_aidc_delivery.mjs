#!/usr/bin/env bun
/** 对真实离线包用全新 Google Chrome 配置执行操作并输出明暗与窄屏验收图。 */
import { mkdtemp, mkdir, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { file as bunFile, spawn, write } from "bun";

const root = resolve(process.argv[2] || "examples/datacenter-reference-design/build/delivery");
const chrome = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const output = resolve("build/aidc-delivery-inspection");
const source = await bunFile(join(root, "index.html")).text();
const base = pathToFileURL(root + "/").href;
const tmp = await mkdtemp(join(tmpdir(), "texsys-delivery-"));
await mkdir(output, { recursive: true });

function prepare() {
  window.auditErrors = [];
  const original = console.error;
  console.error = (...args) => {
    window.auditErrors.push(args.join(" "));
    original.apply(console, args);
  };
  window.addEventListener(
    "error",
    (e) => window.auditErrors.push(e.message || "资源加载错误"),
    true,
  );
  window.addEventListener("unhandledrejection", (e) => window.auditErrors.push(String(e.reason)));
}
function inspect(dark, finish, width, height) {
  const get = (id) => document.getElementById(id);
  const check = (ok, what) => {
    if (!ok) {
      document.documentElement.dataset.failure = what;
      if (window !== window.parent) window.parent.postMessage({ failure: what }, "*");
      throw new Error(what);
    }
  };
  if (window !== window.parent)
    check(innerWidth === width && innerHeight === height, "窄屏实际视口尺寸错误");
  const navigate = (id) => document.querySelector('[data-page="' + id + '"]').click();
  const anchor = () => get("theme").getBoundingClientRect().x;
  const top = () =>
    document.querySelector(".view:not([hidden]) article").getBoundingClientRect().top;
  const x = anchor(),
    y = top();
  const key = (id, name) => get(id).dispatchEvent(new KeyboardEvent("keydown", { key: name }));
  if (dark) get("theme").click();
  const { printed, plan } = JSON.parse(get("data").textContent);
  const downloads = [...document.querySelectorAll("a[data-print]")];
  check(
    downloads.length === 2 &&
      downloads.every((a) =>
        printed
          ? !a.hidden && a.getAttribute("href") === a.dataset.print
          : a.hidden && !a.hasAttribute("href"),
      ),
    "打印文件入口与交付清单不一致",
  );
  check(!document.querySelector('select,input[type="range"],input[type="date"]'), "出现未定制控件");
  for (const view of ["build", "cae", "atlas", "book", "library", "review"]) {
    navigate(view);
    check(document.documentElement.scrollWidth <= innerWidth, "页面横向溢出 " + view);
    check(x === anchor() && y === top(), "切换后工具栏或画布跳位 " + view);
    check(!get(view).hidden, "页面切换未生效 " + view);
    if (view === "build") {
      const scene = get("scene");
      check(scene.dataset.mode === "usd", "未使用综合模型的三维几何");
      key("day", "Home");
      check(get("day").getAttribute("aria-valuenow") === "0", "无法回到开工");
      check(scene.dataset.visible === "0", "开工前已显示尚未安装的图元");
      get("tasks").children[1].click();
      check(+get("day").getAttribute("aria-valuenow") > 0, "任务未定位");
      key("day", "End");
      const cutaway = +scene.dataset.visible;
      get("roof").click();
      get("walls").click();
      check(
        +scene.dataset.visible === plan.installation.visible_at_end &&
          cutaway > 0 &&
          cutaway < +scene.dataset.visible,
        "完工几何或围护切换与 USD 清单不符",
      );
      get("roof").click();
      get("walls").click();
      get("camera").click();
      get("camera").click();
      get("fit").click();
      check(get("scene").width > 0, "画布缺失");
    }
    if (view === "cae") {
      const before = get("values").innerText;
      get("cases").children[1].click();
      check(
        before !== get("values").innerText && get("caseNotes").innerText.includes("越界"),
        "压力工况未更新",
      );
      key("second", "End");
      check(get("graph").querySelectorAll("polyline").length === 2, "热量轨迹缺失");
    }
    if (view === "atlas") {
      const input = get("find");
      input.focus();
      for (const term of ["主", "主机", "主机房", ""]) {
        input.value = term;
        input.dispatchEvent(new Event("input"));
        check(document.activeElement === input, "输入焦点丢失");
      }
      get("sheets").children[4].click();
      check(get("drawing").src.endsWith("architecture-l01.svg"), "建筑图未加载");
    }
    if (view === "book") {
      for (const el of get("contents").children) el.click();
      check(get("chapter").querySelectorAll("tbody tr").length > 0, "计算书未更新");
    }
    if (view === "library" || view === "review") {
      const id = view === "library" ? "catalogTabs" : "reviewTabs";
      for (const el of get(id).children) {
        el.click();
        check(get(view).querySelectorAll("tbody tr").length > 0, "目录为空");
      }
      if (view === "review") {
        check(get("rules").querySelectorAll("tbody tr").length === 14, "七种试算未完全显示");
        check(get("rules").innerText.includes("事故池容积"), "增储未触发事故池容量复核");
        check(get("rules").innerText.includes("平均负载率"), "备用定额反例未呈现");
      }
      if (view === "library") {
        get(id).children[5].click();
        const input = get("assetSearch");
        input.focus();
        input.value = "IT01/Rack01";
        input.dispatchEvent(new Event("input"));
        check(
          document.activeElement === input && get("assetDetail").innerText.includes(input.value),
          "实例查找失效",
        );
        get("locate").click();
        check(
          !get("build").hidden && get("object").innerText.includes(input.value),
          "实例与施工模型未联动",
        );
        get("fit").click();
        get("camera").click();
        key("day", "End");
        navigate(view);
      }
    }
    check(!/undefined|NaN|\bInfinity\b/.test(get(view).innerText), "出现无效数据 " + view);
  }
  navigate(finish);
  setTimeout(() => {
    check(get("drawing").naturalWidth > 0, "图纸缺失");
    check(window.auditErrors.length === 0, window.auditErrors.join(" / "));
    document.documentElement.dataset.audit = "passed";
    if (window !== window.parent) window.parent.postMessage({ audit: "passed" }, "*");
  }, 350);
}
try {
  for (const [id, w, h, dark, page] of [
    ["model", 1440, 900, false, "build"],
    ["thermal", 1440, 900, true, "cae"],
    ["plan", 1440, 900, false, "atlas"],
    ["component", 1440, 900, false, "library"],
    ["options", 1440, 900, false, "review"],
    ["compact", 390, 844, true, "build"],
  ]) {
    const file = join(tmp, id + ".html");
    const html = source
      .replace(
        "<head>",
        '<head><base href="' + base + '"><script>(' + prepare.toString() + ")()</script>",
      )
      .replace(
        "</body>",
        "<script>(" +
          inspect.toString() +
          ")(" +
          dark +
          ',"' +
          page +
          '",' +
          w +
          "," +
          h +
          ")</script></body>",
      );
    if (w < 500) {
      // Chrome on macOS can impose a 500 px minimum window width. Exercise a true CSS viewport.
      const frame = id + "-frame.html";
      await write(join(tmp, frame), html);
      await write(
        file,
        `<!doctype html><html lang="zh-CN"><meta charset="utf-8">
        <style>*{margin:0;border:0}body{overflow:hidden}iframe{display:block}</style>
        <script>window.addEventListener("message",e=>{
          if(e.source!==window.frames[0])return;
          if(e.data.failure)document.documentElement.dataset.failure=e.data.failure;
          if(e.data.audit==="passed")document.documentElement.dataset.audit="passed";
        })</script><iframe src="${frame}" width="${w}" height="${h}"></iframe></html>`,
      );
    } else await write(file, html);
    const screenshot = join(output, id + ".png");
    await rm(screenshot, { force: true });
    const proc = spawn(
      [
        chrome,
        "--headless=new",
        "--no-first-run",
        "--disable-background-networking",
        "--user-data-dir=" + join(tmp, id),
        "--window-size=" + w + "," + h,
        "--virtual-time-budget=3000",
        "--screenshot=" + screenshot,
        "--dump-dom",
        pathToFileURL(file).href,
      ],
      { stdout: "pipe", stderr: "pipe", timeout: 60000 },
    );
    const [dom, err, code] = await Promise.all([
      new Response(proc.stdout).text(),
      new Response(proc.stderr).text(),
      proc.exited,
    ]);
    if (
      code !== 0 ||
      (!dom.includes('<html lang="zh-CN" data-audit="passed"') &&
        !/<html[^>]*data-audit="passed"/.test(dom)) ||
      !(await bunFile(join(output, id + ".png")).exists())
    ) {
      throw new Error(
        id +
          " 未通过 Chrome 验收 " +
          (dom.match(/data-failure="([^"]+)"/)?.[1] || err.slice(-1000)),
      );
    }
    console.log(id, "交互与布局通过");
  }
} finally {
  await rm(tmp, { recursive: true, force: true });
}
