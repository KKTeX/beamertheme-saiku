#!/usr/bin/env node
// Generate one offline HTML file. Only the build step needs PDF.js and
// Playwright. The browser context can read only the explicit local assets.
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { createRequire } from "node:module";
const root = fileURLToPath(new URL("../", import.meta.url));
const local = requireFrom(root);
function requireFrom(dir) {
  return createRequire(path.resolve(dir, "package.json"));
}
const host = process.env.TEX64_DIR || path.resolve(root, "../TeX64-Pro");
function playwright() {
  for (const req of [local, requireFrom(host)]) {
    for (const name of ["playwright", "playwright-core"]) {
      try {
        return req(name);
      } catch (e) {
        if (e.code !== "MODULE_NOT_FOUND") throw e;
      }
    }
  }
  throw new Error("Install playwright, or set TEX64_DIR.");
}
export async function browserForPreview() {
  const { chromium } = playwright();
  const options = { headless: true };
  if (process.env.CHROME_PATH) options.executablePath = process.env.CHROME_PATH;
  else if (!fs.existsSync(chromium.executablePath())) options.channel = "chrome";
  return chromium.launch(options);
}

export async function pdfContext(browser) {
  const bundled = path.join(host, "Resources/web/pdfjs");
  const pdfDir =
    process.env.PDFJS_DIR ||
    (fs.existsSync(path.join(bundled, "pdf.min.mjs"))
      ? bundled
      : path.dirname(local.resolve("pdfjs-dist/build/pdf.min.mjs")));
  const tab = await browser.newPage();
  const origin = "http://saiku.local";
  await tab.route("**/*", (route) => {
    const url = new URL(route.request().url()),
      name = url.pathname.slice(1);
    if (url.origin !== origin) return route.abort();
    if (!name) return route.fulfill({ body: "<!doctype html><html></html>", contentType: "text/html" });
    if (["pdf-layers.mjs", "animation.mjs"].includes(name))
      return route.fulfill({ path: path.join(root, "viewer", name), contentType: "text/javascript" });
    if (["pdf.min.mjs", "pdf.worker.min.mjs"].includes(name))
      return route.fulfill({ path: path.join(pdfDir, name), contentType: "text/javascript" });
    if (/^(cmaps|standard_fonts|wasm)\/[\w.-]+$/.test(name)) {
      const asset = [pdfDir, path.dirname(pdfDir)]
        .map((d) => path.join(d, name))
        .find((p) => fs.existsSync(p) && fs.statSync(p).isFile());
      if (asset) return route.fulfill({ path: asset });
    }
    return route.abort();
  });
  await tab.goto(origin);
  return tab;
}

// With { plain: true } the layers carry no pictures. { only: [1, 5] } names pages.
export async function convert(tab, pdf, width = 1600, strict = false, { plain = false, only = null } = {}) {
  const bytes = fs.readFileSync(pdf).toString("base64");
  return tab.evaluate(
    async ({ bytes, width, strict, plain, only }) => {
      const pdfjs = await import("/pdf.min.mjs");
      pdfjs.GlobalWorkerOptions.workerSrc = "/pdf.worker.min.mjs";
      const { extractPage } = await import("/pdf-layers.mjs");
      const task = pdfjs.getDocument({
        data: Uint8Array.from(atob(bytes), (c) => c.charCodeAt(0)),
        cMapUrl: location.origin + "/cmaps/",
        cMapPacked: true,
        standardFontDataUrl: location.origin + "/standard_fonts/",
        wasmUrl: location.origin + "/wasm/",
        isEvalSupported: false,
      });
      const doc = await task.promise,
        slides = [];
      try {
        for (const i of only || Array.from({ length: doc.numPages }, (_, i) => i + 1)) {
          const page = await doc.getPage(i);
          slides.push(
            await extractPage(page, pdfjs, {
              doc,
              width,
              plain,
              direct: plain,
              onFallback: (err) => {
                if (strict) throw err;
                console.warn("Static fallback on page " + i + ": " + err.message);
              },
            }),
          );
          page.cleanup();
          if (plain) for (const layer of slides.at(-1).layers) delete layer.image;
        }
      } finally {
        await task.destroy();
      }
      return slides;
    },
    { bytes, width, strict, plain, only },
  );
}

const assetTypes = {
  mp3: "audio/mpeg",
  wav: "audio/wav",
  ogg: "audio/ogg",
  m4a: "audio/mp4",
  webm: "video/webm",
  mp4: "video/mp4",
};
export function parseArgs(args) {
  const files = Object.create(null),
    assets = Object.create(null),
    pos = [];
  let recording = null,
    includePDF = false;
  for (const arg of args) {
    if (arg.startsWith("--asset=")) {
      const m = /^--asset=([A-Za-z0-9_.-]{1,64})=(.+)$/.exec(arg);
      const type = m && assetTypes[path.extname(m[2]).slice(1).toLowerCase()];
      if (!type || typeof type !== "string")
        throw Error("Expected --asset=id=media.wav|mp3|ogg|m4a|webm|mp4");
      const [, id, file] = m;
      files[id] = path.resolve(file);
      assets[id] = "data:" + type + ";base64," + fs.readFileSync(file).toString("base64");
    } else if (arg.startsWith("--recording=")) recording = JSON.parse(fs.readFileSync(arg.slice(12), "utf8"));
    else if (arg === "--include-pdf") includePDF = true;
    else if (arg.startsWith("--")) throw Error("Unknown option " + arg);
    else pos.push(arg);
  }
  return { pos, assets, files, includePDF, recording };
}
export function html(slides, assets = {}, recording = null, sourcePDF = null) {
  const template = fs.readFileSync(path.join(root, "viewer/player.html"), "utf8");
  const player = fs.readFileSync(path.join(root, "viewer/animation.mjs"), "utf8");
  const editor = fs.readFileSync(path.join(root, "viewer/timeline-editor.mjs"), "utf8");
  return template
    .replace("/* EXTRAS */ {}", () =>
      JSON.stringify({ assets, recording, sourcePDF }).replaceAll("<", "\\u003c"),
    )
    .replace("// EDITOR_SOURCE", () => editor)
    .replace("// PLAYER_SOURCE", () => player)
    .replace("/* SLIDES */ []", () => JSON.stringify(slides).replaceAll("<", "\\u003c"));
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const { pos, assets, recording, includePDF } = parseArgs(process.argv.slice(2));
  const [input, output, width = "1600"] = pos;
  if (
    !input ||
    !/\.pdf$/i.test(input) ||
    (output && !/\.html$/i.test(output)) ||
    !(+width >= 320 && +width <= 8192)
  )
    throw new Error("Usage: node tools/animation-preview.mjs slides.pdf [output.html] [width]");
  const dest = output || input.replace(/\.pdf$/i, ".html");
  const browser = await browserForPreview();
  try {
    const tab = await pdfContext(browser);
    tab.on("console", (msg) => {
      if (msg.type() === "warning") console.warn(msg.text());
    });
    const slides = await convert(tab, input, +width);
    fs.writeFileSync(
      dest,
      html(slides, assets, recording, includePDF ? fs.readFileSync(input).toString("base64") : null),
    );
    console.log(
      dest,
      slides.length,
      "pages,",
      slides.reduce((n, p) => n + p.layers.filter((l) => l.fx).length, 0),
      "objects",
    );
  } finally {
    await browser.close();
  }
}
