#!/usr/bin/env node
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { browserForPreview, pdfContext, convert, html } from "./animation-preview.mjs";
import { timeline } from "../viewer/animation.mjs";
import { motionSourceEdit } from "../viewer/timeline-editor.mjs";
const dir = path.resolve("build/tests/editor");
fs.mkdirSync(dir, { recursive: true });
const original = fs.readFileSync("examples/editor-demo.tex", "utf8");
function compile(source) {
  fs.writeFileSync(dir + "/deck.tex", source);
  execFileSync("lualatex", ["-halt-on-error", "-interaction=batchmode", "deck.tex"], {
    cwd: dir,
    env: { ...process.env, TEXINPUTS: path.resolve("tex") + "//:" },
  });
  return dir + "/deck.pdf";
}
const b = await browserForPreview();
try {
  const tab = await pdfContext(b),
    errors = [];
  const initial = await convert(tab, compile(original), 960, true);
  const p = await b.newPage({ viewport: { width: 1360, height: 840 } });
  p.setDefaultTimeout(3800);
  p.on("pageerror", (e) => errors.push(e.message));
  const editor = p.locator("#saiku-editor");
  const click = (id) => editor.locator("#" + id).click();
  const fill = async (id, v) => {
    const x = editor.locator("#" + id);
    await x.fill(v);
    await x.press("Tab");
  };
  const open = async (i) => {
    await p.selectOption("#page", String(i));
    await p.click("#edit");
    await editor.locator("dialog").waitFor();
  };
  const read = async (source) => {
    await click("tex");
    await editor
      .locator("#file")
      .setInputFiles({ name: "deck.tex", mimeType: "text/plain", buffer: Buffer.from(source) });
    await editor.locator("#download").waitFor();
    const [download] = await Promise.all([p.waitForEvent("download"), click("download")]);
    const result = fs.readFileSync(await download.path(), "utf8");
    await click("dismiss");
    return result;
  };
  await p.setContent(html(initial));
  await open(0);
  const row = editor.locator(".row");
  await row.nth(2).locator("button").dragTo(row.nth(0));
  assert.match(await row.first().innerText(), /c ・ wipe/);
  await click("undo");
  assert.match(await row.first().innerText(), /a ・ rise/);
  await click("redo");
  await row
    .nth(1)
    .locator("button")
    .click({ modifiers: ["Shift"] });
  await fill("duration", "1.25");
  assert.equal(await editor.locator(".selected").count(), 2);
  const handle = await row.first().locator("i").boundingBox();
  await p.mouse.move(handle.x + 4, handle.y + 3);
  await p.mouse.down();
  await p.mouse.move(handle.x - 70, handle.y + 3, { steps: 4 });
  await p.mouse.up();
  const changed = +(await editor.locator("#duration").inputValue());
  assert.ok(changed < 1.25 && changed > 0);
  await row.first().locator("button").click();
  await click("copy");
  await row.nth(2).locator("button").click();
  await click("paste");
  await editor.locator("#after").selectOption("l1.enter");
  await fill("at", ".25");
  await click("solo");
  const source = await read(original);
  assert.match(source, /\\saikuEdit\{1\}/);
  await click("apply");
  await open(1);
  await click("route");
  const box = await editor.locator("canvas").boundingBox();
  const pos = { x: box.width * 0.61, y: box.height * 0.32 };
  await editor.locator("canvas").click({ position: pos });
  await p.mouse.move(box.x + pos.x, box.y + pos.y);
  await p.mouse.down();
  await p.mouse.move(box.x + pos.x + 28, box.y + pos.y + 14, { steps: 4 });
  await p.mouse.up();
  await p.screenshot({ path: dir + "/route.png" });
  const updated = await read(source);
  assert.match(updated, /\\saikuEdit\{2\}/);
  await click("apply");
  const result = await convert(tab, compile(updated), 960, true);
  const first = timeline(result[0]),
    second = timeline(result[1]);
  assert.deepEqual(first.warnings, []);
  assert.deepEqual(
    first.events.map((e) => e.id),
    ["c", "a", "b"],
  );
  assert.equal(first.events[0].duration, changed);
  assert.equal(first.events[1].duration, changed);
  assert.equal(first.events[2].effect, "wipe");
  assert.equal(first.events[2].at, changed + 0.25);
  assert.equal(second.items.find((i) => i.layer.fx?.id === "ball").tracks[0].f.route.length, 4);
  assert.equal(motionSourceEdit(updated, 1, result[0].edits).text, updated);
  await p.setContent(html(result));
  await open(0);
  const rect = await editor.locator("canvas").boundingBox(),
    a = result[0].layers.find((l) => l.fx?.id === "a");
  await editor
    .locator("canvas")
    .click({
      position: { x: ((a.x + a.w / 2) * rect.width) / 960, y: ((a.y + a.h / 2) * rect.height) / result[0].h },
    });
  assert.match(await editor.locator("#title").innerText(), /^a /);
  await p.setViewportSize({ width: 390, height: 780 });
  assert.ok(await editor.locator("dialog").evaluate((d) => d.scrollWidth <= d.clientWidth + 1));
  assert.deepEqual(errors, []);
  console.log(
    "PASS reorder, undo/redo, multi-resize, copy, dependency, live path, TeX round-trip, object picking and mobile",
  );
} finally {
  await b.close();
}
