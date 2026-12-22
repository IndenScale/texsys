import { chromium } from "playwright-core";
import { mkdir, readdir, writeFile } from "node:fs/promises";
import { basename, join, resolve } from "node:path";
import { pathToFileURL } from "node:url";

const [output, ...folders] = process.argv.slice(2);
if (!folders.length) throw new Error("Missing sheet folders");
const chrome = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const browser = await chromium.launch({ executablePath: chrome, headless: true });
const results = [];
try {
  await mkdir(output, { recursive: true });
  const page = await browser.newPage({
    viewport: { width: 1440, height: 980 },
    colorScheme: "light",
  });
  for (const directory of folders) {
    for (const f of (await readdir(directory)).sort().filter((v) => v.endsWith(".svg"))) {
      await page.goto(pathToFileURL(resolve(directory, f)).href);
      const info = await page.evaluate(async () => {
        await document.fonts.ready;
        const words = [...document.querySelectorAll("text")].map((node) => {
          const { left, top, right, bottom } = node.getBoundingClientRect();
          return { left, top, right, bottom, text: node.textContent };
        });
        const over = words
          .filter((b) => b.left < 25 || b.right > 1415 || b.top < 23 || b.bottom > 957)
          .map((b) => b.text);
        const pairs = [];
        for (let i = 0; i < words.length; i++) {
          const a = words[i];
          for (const b of words.slice(i + 1)) {
            if (
              Math.min(a.right, b.right) - Math.max(a.left, b.left) > 1 &&
              Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 1
            ) {
              pairs.push([a.text, b.text]);
            }
          }
        }
        return {
          words: words.length,
          over,
          pairs,
          targets: new Set(
            [...document.querySelectorAll("[data-target]")].map((n) =>
              n.getAttribute("data-target"),
            ),
          ).size,
        };
      });
      const name = basename(directory) + "-" + f;
      await page.screenshot({ path: join(output, name.replace(".svg", ".png")) });
      results.push({ name, ...info });
      console.log(
        name,
        info.words,
        "texts",
        info.over.length,
        "out of frame",
        info.pairs.length,
        "overlaps",
        info.over.slice(0, 3),
        info.pairs.slice(0, 5),
      );
    }
  }
  await writeFile(
    join(output, "sheets.json"),
    JSON.stringify({ version: browser.version(), sheets: results }, null, 2) + "\n",
  );
  if (
    !results.length ||
    results.some((r) => r.over.length || r.pairs.length || !r.words || !r.targets)
  )
    process.exitCode = 1;
} finally {
  await browser.close();
}
