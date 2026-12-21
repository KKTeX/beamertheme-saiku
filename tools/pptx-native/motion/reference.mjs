// Recompute poses from the actual player draw calls, with no native playback.
import fs from "node:fs";
import assert from "node:assert/strict";
import { browserForPreview, pdfContext, convert } from "../../animation-preview.mjs";

const colors = Object.fromEntries([...fs.readFileSync("motion-ref.tex", "utf8")
  .matchAll(/\\definecolor\{(\w+)\}\{HTML\}\{([\dA-F]{6})\}/g)]
  .map(([, id, hex]) => [id, "#" + hex]));

const browser = await browserForPreview();
try {
  const tab = await pdfContext(browser);
  const pages = await convert(tab, "motion-ref.pdf", 3840, true);
  assert.equal(pages.length, 1);
  const record = await tab.evaluate(async ({page, colors}) => {
    const { preparePage, timeline, paint } = await import("/animation.mjs");
    const plan = timeline(await preparePage(page));
    if (plan.warnings.length || plan.events.length !== 7 || plan.groups.length !== 1
        || plan.events.some(e => e.at !== 0 || e.duration !== 3 || e.group !== 0 || e.trigger))
      throw Error("Unexpected clock " + JSON.stringify([plan.warnings, plan.events]));
    const canvas = document.createElement("canvas");
    canvas.width = page.w;
    canvas.height = page.h;
    const ctx = canvas.getContext("2d");
    const width = 960, height = 540;
    const unitX = width / page.w, unitY = height / page.h;
    const markers = {};
    const images = new Map();
    for (const {layer} of plan.items) {
      const id = layer.fx?.id;
      if (!id) continue;
      const color = colors[id];
      images.set(layer.image, id);
      markers[id] = {
        color, rgb: color.match(/[0-9A-F]{2}/g).map(hex => parseInt(hex, 16)),
        width: layer.w * unitX, height: layer.h * unitY, samples: []
      };
    }
    let t = 0;
    ctx.drawImage = (img) => {
      const id = images.get(img);
      if (!id) return;
      const {a, b, c, d, e, f} = ctx.getTransform();
      const sx = Math.hypot(a,b), sy = Math.hypot(c,d);
      if (Math.abs(sx-sy) > 0.00001) throw Error(id + " scaled unequally");
      let angle = Math.atan2(b,a) * 180 / Math.PI;
      const samples = markers[id].samples;
      const previous = samples.at(-1)?.angle ?? 0;
      angle += 360 * Math.round((previous-angle)/360);
      samples.push({t, x:e*unitX, y:f*unitY, angle, scale:sx});
    };
    for (let i = 0; i <= 150; ++i) {
      t = i / 50;
      paint(ctx, plan, 0, t);
    }
    return {width, height, playerPx: [page.w, page.h], pptxEmu: [12192000,6858000],
      duration: 3, dt: 0.02, count: 151,
      coordinates: "slide units, origin at top left, x right, y down; t in seconds, angle in clockwise degrees, scale as factor",
      marker: {body:[28,14], black:[-8,0], white:[8,0], radius:3, axis:"black to white"},
      markers};
  }, {page: pages[0], colors});
  assert.equal(Object.keys(record.markers).length,7);
  for (const [id, marker] of Object.entries(record.markers)) {
    assert.equal(marker.samples.length, record.count);
    console.log(id,marker.color,marker.samples[0],marker.samples.at(-1));
  }
  console.log("player pixels", record.playerPx);
  fs.writeFileSync("reference.json",JSON.stringify(record, (_,v) =>
    typeof v === "number" ? Number(v.toFixed(7)) : v, 2)+"\n");
} finally {
  await browser.close();
}
