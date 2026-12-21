#!/usr/bin/env node
// Exercise the development presenter and PDF.js with a recorded TeX build.
// Only the engine's HTTP replies are fixtures. No resident TeX process.
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";
import { execFileSync } from "node:child_process";
import { browserForPreview } from "./animation-preview.mjs";

const root = path.resolve(process.env.TDOM_ENGINE_DIR || "../TeX64関連/tdom-saiku");
const host = path.resolve(process.env.TEX64_DIR || "../TeX64-Pro", "Resources/web");
const { buildSlideMap } = await import(pathToFileURL(path.join(root, "engine/checkpoint/slide-map.js")));
const origin = "http://127.0.0.1:4659";
const errors = [];
let id = 0, slides, source, pdf, pdfRequests = 0, broken = false;
function select(name, enabled = true) {
  pdf = "build/" + name + ".pdf";
  source = fs.readFileSync("examples/" + name + ".tex", "utf8");
  if (!enabled) source = source.replaceAll("saiku", "regular").replaceAll("\\saiku", "\\user");
  slides = { id: ++id, rev: id, ...buildSlideMap(fs.readFileSync("build/" + name + ".nav", "utf8"), source) };
  assert.equal(!!slides.saiku, enabled);
}
select("studio-demo");
const browser = await browserForPreview();
try {
  const ctx = await browser.newContext({ viewport: { width: 1360, height: 810 }, reducedMotion: "no-preference" });
  ctx.on("page", p => {
    p.on("pageerror", e => { console.error(e); errors.push(e); });
    p.on("console", m => { if (m.type() === "warning" && !broken) console.log(m.text()); });
    p.setDefaultTimeout(10000);
  });
  await ctx.route("**/*", route => {
    const url = new URL(route.request().url());
    if (url.origin !== origin) return route.abort();
    const name = url.pathname;
    const json = obj => route.fulfill({ json: obj });
    if (name === "/canonical/slides") return slides ? json(slides) : route.fulfill({ status: 404 });
    if (name === "/editor") {
      const html = fs.readFileSync(path.join(root, "web/index.html"), "utf8");
      return route.fulfill({ contentType: "text/html", body: html.replace(/<script src="\/app.js"><\/script>/, "") });
    }
    if (name === "/slides/source") return json({ slides, text: source, documentEpoch: id });
    if (name === "/present/timings") return json({ slides: [] });
    if (name === "/present/events") return route.fulfill({ status: 204 });
    if (name === "/canonical.pdf") {
      pdfRequests++;
      if (broken || +url.searchParams.get("c") !== id) return route.fulfill({ status: 404 });
      return route.fulfill({ path: pdf, contentType: "application/pdf" });
    }
    const n = name.match(/^\/canonical\/(\d+)\.svg$/)?.[1];
    if (n) return route.fulfill({ contentType: "image/svg+xml",
      body: execFileSync("pdftocairo", ["-svg", "-f", n, "-l", n, pdf, "-"]) });
    const file = name.startsWith("/host/web/pdfjs/") ? path.join(host, name.slice(10))
      : path.join(root, "web", name === "/present" ? "present.html" : name);
    if (!fs.existsSync(file)) return route.abort();
    return route.fulfill({ path: file, ...(/\.m?js$/.test(file) ? { contentType: "text/javascript" } : {}) });
  });
  const p = await ctx.newPage();
  const ready = (tab, page, group = 0) =>
    tab.locator('canvas[data-page="' + page + '"][data-group="' + group + '"]:visible').waitFor();
  const waitEnd = tab => tab.locator('canvas[data-playing="false"]:visible').waitFor();
  const pixels = tab => tab.locator("canvas").evaluate(el => el.toDataURL());
  const editor = await ctx.newPage();
  await editor.goto(origin + "/editor");
  await editor.evaluate(async () => {
    const el = document.querySelector("#editor-slides");
    window.deck = TdomSlideSteps.createDeck(el, {
      changed() {}, present(pos) { window.talk = pos; }, source() {}, picture() {},
      editMotion(doc, patch) { window.edited = patch; return true; },
    });
    deck.setMap(await TdomPresent.readMap());
    deck.toggle(4,"ja");
  });
  await ready(editor,4);
  await waitEnd(editor);
  await editor.click("#slide-edit-motion");
  await editor.waitForSelector("#saiku-editor dialog");
  await editor.click("#saiku-editor #close");
  await editor.waitForSelector("#saiku-editor dialog", {state:"detached"});
  await editor.evaluate(()=>deck.goto(1));
  await ready(editor,1);
  await editor.click("#slide-edit-motion");
  await editor.fill("#saiku-editor #duration","1.6");
  await editor.press("#saiku-editor #duration","Tab");
  await editor.click("#saiku-editor #apply");
  await editor.waitForFunction(()=>window.edited);
  assert.match(await editor.evaluate(()=>window.edited.replacement), /\\saikuEdit\{1\}.*duration=1\.6/);
  await editor.evaluate(()=>deck.goto(4));
  await ready(editor,4);
  console.log("PASS TeX64 slide editor opens and supplies an undoable source replacement");
  await editor.keyboard.press("ArrowRight");
  await ready(editor,5);
  await editor.click("#slide-present-now");
  assert.deepEqual(await editor.evaluate(()=>window.talk), {frame:4,step:2});
  select("studio-demo");
  await editor.evaluate(async () => deck.setMap(await TdomPresent.readMap()));
  await ready(editor,5);
  assert.equal(await editor.evaluate(()=>deck.page()),5);
  await editor.keyboard.press("Escape");
  assert.equal(await editor.evaluate(()=>deck.active()),false);
  const countBefore = pdfRequests;
  select("studio-demo",false);
  await editor.evaluate(async () => {
    deck.setMap(await TdomPresent.readMap());
    deck.toggle(5,"en");
  });
  await editor.waitForSelector(".slide-stage img[src]");
  await editor.keyboard.press("ArrowDown");
  assert.equal(await editor.evaluate(()=>deck.page()),7);
  assert.equal(pdfRequests,countBefore);
  slides = null;
  const imported = await editor.evaluate(async () => {
    const doc = { canonical:{id:16,rev:1,pageCount:3},previewPolicy:"shipping-exact",layoutSrcRev:1,
      source:"\\\\documentclass[aspectratio=169]{beamer}\\n\\\\usepackage{saiku}" };
    const map = await TdomPresent.readMap(16,null,doc);
    doc.source = "% \\\\documentclass{beamer}\\n\\\\documentclass{article}";
    deck.setMap(await TdomPresent.readMap(16,null,doc));
    return [map.saiku,map.sourcePaired,map.frames.length,deck.active(),deck.snapshot()];
  });
  assert.deepEqual(imported,[true,false,3,false,null]);
  await editor.close();
  select("studio-demo");
  console.log("PASS editor playback, overlay retention, ordinary Beamer, imported PDF and article reset");
  await p.goto(origin + "/present?theme=light");
  await ready(p, 1);
  const first = await pixels(p);
  await p.waitForTimeout(400);
  assert.notEqual(first, await pixels(p));
  await p.keyboard.press("ArrowRight");
  await waitEnd(p);
  await p.keyboard.press("ArrowDown");
  await ready(p, 2);
  await p.keyboard.press("ArrowDown");
  await ready(p, 3);
  await waitEnd(p);
  await p.keyboard.press("ArrowRight");
  await ready(p, 3, 1);
  const popup = ctx.waitForEvent("page");
  await p.click("#open-audience");
  const a = await popup;
  await ready(a, 3, 1);
  await Promise.all([waitEnd(p), waitEnd(a)]);
  assert.equal(await pixels(p) === await pixels(a), true);
  await a.keyboard.press("ArrowLeft");
  await ready(p, 3, 0);
  await p.keyboard.press("ArrowDown");
  await Promise.all([ready(p, 4), ready(a, 4)]);
  await waitEnd(p);
  await p.keyboard.press("ArrowRight");
  await Promise.all([ready(p, 5), ready(a, 5)]);
  assert.match(p.url(), /frame=4&step=2/);
  await p.keyboard.press("r");
  await waitEnd(a);
  console.log("PASS drawing, groups, late audience, reverse, overlay and replay");
  await Promise.all([p,a].map(tab=>tab.emulateMedia({ reducedMotion:"reduce" })));
  await p.keyboard.press("Home");
  await Promise.all([ready(p, 1), ready(a, 1)]);
  await p.keyboard.press("ArrowDown");
  await Promise.all([ready(p, 2), ready(a, 2)]);
  for (const tab of [p,a]) assert.equal(await tab.locator("canvas").getAttribute("data-playing"), "false");
  assert.equal(await pixels(p) === await pixels(a), true);
  await Promise.all([p,a].map(tab=>tab.emulateMedia({ reducedMotion:"no-preference" })));
  await p.keyboard.press("ArrowDown");
  await p.keyboard.press("ArrowDown");
  await Promise.all([ready(p, 4), ready(a, 4)]);
  console.log("PASS reduced motion and immediate page changes");
  select("advanced-demo");
  await p.waitForFunction(() => document.querySelector("#place").textContent.endsWith("/ 6"));
  await Promise.all([ready(p, 6), ready(a, 6)]);
  await p.keyboard.press("g");
  await p.click('#overview-grid [data-frame="4"]');
  await Promise.all([ready(p, 6), ready(a, 6)]);
  await Promise.all([waitEnd(p), waitEnd(a)]);
  const initial = await pixels(p);
  const canvas = p.locator("canvas");
  const box = await canvas.boundingBox();
  const w = Math.min(box.width, box.height * 16 / 9);
  const hint = () => canvas.click({ position: { x: (box.width - w) / 2 + w * .16, y: w * .36 } });
  await hint();
  await Promise.all([waitEnd(p), waitEnd(a)]);
  await ready(p, 6);
  assert.notEqual(initial === await pixels(p), true);
  assert.equal(await pixels(p) === await pixels(a), true);
  await hint();
  await waitEnd(p);
  assert.equal(initial === await pixels(p), true);
  console.log("PASS interactive hit test and synchronized toggle");
  select("interaction-demo");
  await p.waitForFunction(() => document.querySelector("#place").textContent.endsWith("/ 3"));
  await p.keyboard.press("Home");
  await Promise.all([ready(p,1),ready(a,1)]);
  const point = (x,y) => canvas.click({position:{x:(box.width-w)/2+x*w/960,y:y*w/960}});
  await point(351,232);
  await Promise.all([waitEnd(p),waitEnd(a)]);
  const hinted=await pixels(p);
  await point(333,394);
  await Promise.all([ready(p,2),ready(a,2)]);
  await point(480,333);
  await Promise.all([ready(p,1),ready(a,1)]);
  await a.waitForFunction(src=>document.querySelector("canvas").toDataURL()===src,hinted);
  assert.ok((await pixels(p))===hinted);
  console.log("PASS branching to a supplement and returning with an open hint on both displays");
  // The static image can be visible before PDF.js has even requested the failed generation.
  const fallback = Promise.all([p, a].map(tab => tab.waitForEvent("console", msg =>
    msg.type() === "warning" && msg.text().includes("saiku: showing the static page"))));
  broken = true;
  select("studio-demo");
  await p.waitForSelector("#now canvas", { state: "hidden" });
  await p.waitForSelector("#now img:visible");
  await a.waitForSelector("#audience-only canvas", { state: "hidden" });
  await a.waitForSelector("#audience-only img:visible");
  await fallback;
  const count = pdfRequests;
  select("animation-demo", false);
  await p.waitForFunction(() => document.querySelector("#place").textContent.endsWith("/ 4"));
  await p.keyboard.press("Home");
  await p.waitForSelector("#now img:visible");
  assert.equal(pdfRequests, count);
  assert.deepEqual(errors, []);
  console.log("PASS generation switch, failed PDF and ordinary slides");
} finally {
  await browser.close();
}
