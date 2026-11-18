import { readFile } from "node:fs/promises";
import path from "node:path";
import { renderer } from "./paths.mjs";

export const appUrl = "studio://app/";
export const previewUrl = "studio://preview/html";
const types = new Map(
  Object.entries({
    "index.html": "text/html",
    "studio.js": "text/javascript",
    "studio.css": "text/css",
    "studio-editor-worker.js": "text/javascript",
    "studio-json-worker.js": "text/javascript",
    "studio-codicon.ttf": "font/ttf",
    "favicon.svg": "image/svg+xml",
  }),
);
const appPolicy =
  "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob: https://open-vsx.org https://openvsx.eclipsecontent.org; font-src 'self' data:; connect-src 'self' https://open-vsx.org https://openvsx.eclipsecontent.org; frame-src studio://preview; worker-src 'self' blob:; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'";
const previewPolicy =
  "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; font-src data:; media-src data: blob:; frame-src 'none'; connect-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors studio://app; sandbox allow-scripts";
export async function serveAsset(request) {
  const url = new URL(request.url);
  const preview = url.href === previewUrl;
  const name = preview ? "preview.html" : url.pathname.slice(1) || "index.html";
  if (request.method !== "GET" || (!preview && (url.hostname !== "app" || !types.has(name))))
    return new Response(null, { status: 404 });
  const bytes = await readFile(path.join(renderer, name));
  return new Response(bytes, {
    headers: {
      "Content-Type": preview ? "text/html; charset=utf-8" : types.get(name),
      "Content-Security-Policy": preview ? previewPolicy : appPolicy,
      "X-Content-Type-Options": "nosniff",
      "Referrer-Policy": "no-referrer",
    },
  });
}
