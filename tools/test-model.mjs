#!/usr/bin/env node
import assert from "node:assert/strict";
import { browserForPreview, pdfContext, convert, html } from "./animation-preview.mjs";
const b = await browserForPreview();
try {
  const tab = await pdfContext(b);
  const deck = await convert(tab, "build/model-demo.pdf", 960, true);
  assert.equal(deck[0].layers[1].fx.faces.length, 8);
  assert.equal(deck[1].layers[1].fx.deformed.length, 6);
  await tab.setViewportSize({ width: 960, height: 540 });
  const failures = await tab.evaluate(async (d) => {
    const { createPlayer, preparePage, performanceRecorder, replayPerformance } =
      await import("/animation.mjs");
    const c = document.createElement("canvas");
    document.body.style.margin = "0";
    document.body.replaceChildren(c);
    const errors = [],
      expect = (x, s) => {
        if (!x) errors.push(s);
      };
    let t = 0;
    const p = performanceRecorder(
      createPlayer(c, await Promise.all(d.map(preparePage)), { manual: true }),
      () => t,
    );
    const ctx = c.getContext("2d", { willReadFrequently: true }),
      snap = () => c.toDataURL();
    const area = () => {
      const data = ctx.getImageData(0, 110, 960, 420).data;
      let n = 0;
      for (let i = 0; i < data.length; i += 4) if (data[i + 2] - data[i] > 35) n++;
      return n;
    };
    const first = snap();
    p.advance(1);
    const turned = snap();
    expect(first !== turned && area() > 5000, "rotation");
    p.rotateModel("solid", 45, 90);
    expect(snap() !== turned, "interactive");
    p.seek(1, 0, 0);
    const initial = area();
    p.scrub(3);
    expect(initial > area() * 1.6, "mesh deformation");
    p.show(0);
    p.finish();
    const poster = snap();
    p.startRecording();
    t = 0.2;
    p.ink("start", 0.1, 0.25, 1, "#ff0000", 5);
    t = 0.4;
    p.ink("point", 0.25, 0.35);
    const one = snap();
    t = 0.7;
    p.ink("start", 0.1, 0.35, 1, "#00aa00", 5);
    t = 0.9;
    p.ink("point", 0.25, 0.25);
    const both = snap();
    t = 1;
    p.ink("undo");
    expect(one === snap(), "undo");
    t = 1.1;
    p.ink("clear");
    expect(poster === snap(), "clear");
    const log = p.stopRecording(),
      run = replayPerformance(p, log);
    run.sample(0.1);
    expect(snap() === poster, "blank board");
    run.sample(0.5);
    expect(snap() === one && one !== both, "pen 1");
    run.sample(0.95);
    expect(snap() === both, "pen 2");
    run.stop();
    p.destroy();
    return errors;
  }, deck);
  await tab.screenshot({ path: "build/model-frame.png" });
  assert.deepEqual(failures, []);
  const live = await b.newPage();
  await live.route("**/*", (r) => r.fulfill({ body: html(deck), contentType: "text/html" }));
  await live.goto("https://slides.test/");
  await live.click("#pause");
  await live.click("#pen");
  const c = live.locator("canvas"),
    box = await c.boundingBox(),
    snap = () => c.evaluate((c) => c.toDataURL());
  const poster = await snap();
  await live.mouse.move(box.x + 100, box.y + 130);
  await live.mouse.down();
  await live.mouse.move(box.x + 220, box.y + 100, { steps: 10 });
  await live.mouse.up();
  assert.ok(poster !== (await snap()));
  await live.click("#undo-stroke");
  assert.ok(poster === (await snap()));
  console.log("PASS OBJ, rotating and deforming mesh, hand-drawn strokes, undo, recording and timed replay");
} finally {
  await b.close();
}
