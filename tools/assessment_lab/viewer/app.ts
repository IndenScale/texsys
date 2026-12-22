import { get, all, icon, s, outputError, alertUser } from "./base";
import { auditMatrix } from "./study";
import { lab } from "./experiment";
import { catalog } from "./catalog";
import { library } from "./library";
import { assembly } from "./assembly";
import { review } from "./review";

const host = get("#app");
const nav = {
  study: ["横向评估", "chart"],
  catalog: ["资料目录", "stack"],
  library: ["工程复核", "grid"],
  matrix: ["能力审计", "audit"],
  assembly: ["装配回放", "cube"],
  review: ["交付评阅", "check"],
};
const short: Record<string, string> = {
  study: "实验",
  catalog: "资料",
  library: "复核",
  matrix: "能力",
  assembly: "回放",
  review: "评阅",
};
const logo = `<svg width="31" height="31" viewBox="0 0 32 32" aria-hidden="true" fill="currentColor">
<path d="M2 3h28v6H2zm0 9h12v17H8V18H2zm16 0h12v6h-6v11h-6z"/></svg>`;
host.innerHTML = `<a class="skip" href="#content">跳到主内容</a>
<header class="shell"><div class="top">
<a href="#study" class="identity">${logo}<strong>TexSys</strong></a>
<nav aria-label="工作区">${Object.entries(nav)
  .map(
    ([key, [title, shape]]) =>
      `<a data-route="${key}" href="#${key}" aria-label="${s(title)}">${icon(shape, 16)}<span class="long">${s(title)}</span><span class="compact">${short[key]}</span></a>`,
  )
  .join("")}</nav>
<div class="utilities"><button id="find" class="square" aria-label="查找资料" title="查找资料">${icon("search", 19)}</button><button id="theme" class="square"></button></div>
</div></header>
<main id="content" tabindex="-1"></main><div id="notice" role="status"></div>`;
const theme = get("#theme");
const dark = matchMedia("(prefers-color-scheme: dark)");
function color(mode: string) {
  document.documentElement.dataset.theme = mode;
  const title = mode === "dark" ? "使用浅色" : "使用深色";
  theme.innerHTML = icon(mode === "dark" ? "sun" : "moon");
  theme.setAttribute("aria-label", title);
  theme.title = title;
}
let manual = false;
try {
  const saved = localStorage.getItem("texsys.review.theme");
  if (saved === "dark" || saved === "light") {
    manual = true;
    color(saved);
  }
} catch {
  manual = false;
}
if (!manual) color(dark.matches ? "dark" : "light");
dark.onchange = () => {
  if (!manual) color(dark.matches ? "dark" : "light");
};
theme.onclick = () => {
  manual = true;
  const next = document.documentElement.dataset.theme === "light" ? "dark" : "light";
  color(next);
  try {
    localStorage.setItem("texsys.review.theme", next);
  } catch {
    alertUser("主题已切换，本次打开有效。");
  }
};
let active = "";
let lastTask = "library/R01/transfer";
let disposer = () => {};
let pending = false;
const main = get("#content");
function find() {
  pending = true;
  if (active === "catalog") {
    get("#query")?.focus();
    pending = false;
  } else location.hash = "catalog";
}
get("#find").onclick = find;
document.addEventListener("keydown", (e) => {
  if (e.key.toLowerCase() === "k" && (e.ctrlKey || e.metaKey)) {
    e.preventDefault();
    find();
  }
});
get(".skip").onclick = (e) => {
  e.preventDefault();
  main.focus();
  main.scrollIntoView();
};
async function route() {
  const [page, ...args] = location.hash.slice(1).split("/");
  const id = Object.hasOwn(nav, page) ? (page as keyof typeof nav) : "study";
  if (id === "library" && !args[0]) {
    location.replace("#" + lastTask);
    return;
  }
  const prior = active;
  get("#notice").classList.remove("on");
  get("#notice").textContent = "";
  disposer();
  disposer = () => {};
  active = id;
  if (id === "library") lastTask = [id, ...args].join("/");
  main.replaceChildren();
  window.scrollTo({ top: 0, left: 0, behavior: "instant" });
  const node = document.createElement("div");
  main.append(node);
  const label = nav[id][0];
  document.title = label + " · TexSys";
  all("[data-route]").forEach((el) => {
    if (el.dataset.route === "library") el.setAttribute("href", "#" + lastTask);
    if (el.dataset.route === id) {
      el.setAttribute("aria-current", "page");
      el.scrollIntoView({ block: "nearest", inline: "nearest" });
    } else el.removeAttribute("aria-current");
  });
  if (prior) main.focus({ preventScroll: true });
  try {
    if (id === "study") await lab(node, args);
    if (id === "catalog") catalog(node, args, prior);
    if (id === "library") await library(node, args);
    if (id === "matrix") auditMatrix(node);
    if (id === "assembly") disposer = assembly(node, args);
    if (id === "review") disposer = review(node);
  } catch (e) {
    outputError(node, e);
    console.error(e);
  }
  if (pending && active === "catalog") {
    get("#query")?.focus();
    pending = false;
  }
}
window.onhashchange = route;
window.history.scrollRestoration = "manual";
void route();
