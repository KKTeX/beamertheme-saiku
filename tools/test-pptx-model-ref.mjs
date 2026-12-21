// Render the original model-demo PDF with the viewer's manual clock. No desktop capture.
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { browserForPreview, convert, pdfContext } from "./animation-preview.mjs";

const out = process.argv[3] || "build/tests/native-pp/model-ref";
const source = process.argv[2] || path.join(out, "model-demo.pdf");
const browser = await browserForPreview();
try {
  const tab = await pdfContext(browser);
  const pages = await convert(tab, source, 960, true);
  assert.equal(pages.length, 2);
  const samples = [];
  for (const [index, page] of pages.entries()) {
    const id = ["solid", "flatten"][index];
    const data = await tab.evaluate(async ({ page, id }) => {
      const { preparePage, createPlayer, paint, timeline, drawModel } = await import("/animation.mjs");
      const prepared = await preparePage(page);
      const plan = timeline(prepared);
      const layer = prepared.layers.find((l) => l.fx?.id === id);
      const { x, y, w, h, fx } = layer;
      if (plan.groups[0] !== 6 || fx.ease !== "linear" || fx.repeat !== 1 || fx.delay !== 0)
        throw Error("Expected a single linear six-second action");
      function surface(width, height) {
        const canvas = document.createElement("canvas");
        canvas.width = width;
        canvas.height = height;
        return canvas.getContext("2d", { willReadFrequently: true });
      }
      const screen = surface(page.w, page.h);
      const player = createPlayer(screen.canvas, [prepared], { manual: true });
      // PDF.js may pad the bottom edge by a pixel. Preserve the pixel origin
      // and remove only that padding when exporting a 16:9 reference.
      const W = 960, H = 540;
      if (page.w !== W || ![H, H + 1].includes(page.h)) throw Error("Unexpected paper size");
      const frame = surface(W, H);
      const check = surface(page.w, page.h);
      const mask = surface(W, H);
      const png = (ctx) => ctx.canvas.toDataURL("image/png").split(",")[1];
      const frames = [];
      for (let tick = 0; tick <= 60; tick++) {
        const time = tick / 10;
        player.scrub(time);
        frame.drawImage(screen.canvas, 0, 0);
        const ratio = time / 6;
        const phase = fx.reverse ? 1 - Math.abs(2 * ratio - 1) : ratio;
        const [rx, ry, rz] = (fx.view || [-20, 25, 0]).map((v, i) => v + fx.turn[i] * phase);
        paint(check, plan, 0, time, new Set([layer]));
        const bg = check.getImageData(x, y, w, h).data;
        // Verify the reported phase independently against every pixel drawn
        // by createPlayer, including perspective, interpolation and antialiasing.
        check.save();
        check.translate(x + w / 2, y + h / 2);
        drawModel(check, layer, phase);
        check.restore();
        const expected = check.getImageData(x, y, w, h).data;
        const rgba = screen.getImageData(x, y, w, h).data;
        const binary = mask.createImageData(w, h);
        let area = 0, left = W, top = H, right = 0, bottom = 0, sx = 0, sy = 0;
        for (let i = 0; i < rgba.length; i += 4) {
          let delta = 0;
          for (let j = i; j < i + 3; j++) {
            if (rgba[j] !== expected[j]) throw Error(id + " pose mismatch at " + time);
            delta = Math.max(delta, Math.abs(rgba[j] - bg[j]));
          }
          binary.data[i + 3] = 255;
          if (delta < 32) continue;
          binary.data.fill(255, i, i + 3);
          const u = x + (i / 4) % w, v = y + Math.floor(i / 4 / w);
          area++;
          sx += u + 0.5;
          sy += v + 0.5;
          left = Math.min(left, u);
          top = Math.min(top, v);
          right = Math.max(right, u + 1);
          bottom = Math.max(bottom, v + 1);
        }
        if (!area) throw Error("Empty frame at " + time);
        mask.fillStyle = "black";
        mask.fillRect(0, 0, W, H);
        mask.putImageData(binary, x, y);
        frames.push({
          tick, time_s: time, phase, rx, ry, rz, left, top, right, bottom,
          width: right - left, height: bottom - top, area, cx: sx / area, cy: sy / area,
          image: png(frame), silhouette: png(mask),
        });
      }
      player.destroy();
      return frames;
    }, { page, id });
    assert.equal(data.length, 61);
    assert.notEqual(data[0].image, data[30].image);
    if (index === 1) {
      assert.equal(data[0].image, data[60].image);
      assert.ok(data[30].area < data[0].area / 2);
    }
    for (const folder of ["frames", "masks"])
      fs.mkdirSync(path.join(out, folder, id), { recursive: true });
    for (const { image, silhouette, ...sample } of data) {
      const file = id + "/" + String(sample.tick).padStart(3, "0") + ".png";
      const frame = "frames/" + file, mask = "masks/" + file;
      fs.writeFileSync(path.join(out, frame), Buffer.from(image, "base64"));
      fs.writeFileSync(path.join(out, mask), Buffer.from(silhouette, "base64"));
      samples.push({ page: index + 1, id, ...sample, frame, mask });
    }
    console.log(id, data.length, "frames, areas at t=0,3,6:", [0, 30, 60].map((n) => data[n].area));
  }
  const rows = [Object.keys(samples[0]), ...samples.map((s) => Object.values(s))];
  fs.writeFileSync(path.join(out, "reference.csv"), rows.map((r) => r.join(",")).join("\n") + "\n");
  fs.writeFileSync(path.join(out, "reference.json"), JSON.stringify(samples, null, 2) + "\n");
} finally {
  await browser.close();
}
