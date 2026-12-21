#!/usr/bin/env node
import assert from "node:assert/strict";
import { browserForPreview, pdfContext, convert } from "./animation-preview.mjs";
import { timeline } from "../viewer/animation.mjs";
const b = await browserForPreview();
try {
  const tab = await pdfContext(b);
  const deck = await convert(tab, "build/keyframes-demo.pdf", 960, true);
  const plans = deck.map((p, i) => timeline(p, deck[i - 1]));
  assert.deepEqual(
    plans.flatMap((s) => s.warnings),
    [],
  );
  assert.deepEqual(plans[0].groups, [2.5]);
  assert.equal(plans[1].items.find((i) => i.layer.fx?.id === "arm").parent.layer.fx.id, "rig");
  assert.deepEqual(plans[1].groups, [2]);
  assert.deepEqual(
    plans[2].events.map((e) => e.effect),
    ["line"],
  );
  const failures = await tab.evaluate(async (d) => {
    const { preparePage, createPlayer, timeline, paint } = await import("/animation.mjs");
    const pages = await Promise.all(d.map(preparePage));
    const c = document.createElement("canvas");
    const ctx = c.getContext("2d", { willReadFrequently: true });
    let cb;
    window.requestAnimationFrame = (fn) => {
      cb = fn;
      return 1;
    };
    window.cancelAnimationFrame = () => {
      cb = null;
    };
    const p = createPlayer(c, pages);
    const failures = [];
    function expect(v, what) {
      if (!v) failures.push(what);
    }
    function red() {
      const pixels = ctx.getImageData(0, 0, c.width, c.height).data;
      let x = 0,
        y = 0,
        n = 0;
      for (let i = 0; i < pixels.length; i += 4)
        if (pixels[i] - pixels[i + 1] > 40 && pixels[i] - pixels[i + 2] > 40) {
          x += (i / 4) % c.width;
          y += Math.floor(i / 4 / c.width);
          n++;
        }
      return [x / n, y / n, n];
    }
    function near(pt, x, y) {
      return Math.hypot(pt[0] - x, pt[1] - y) < 2;
    }
    p.seek(0, 0, 0);
    const [x, y] = red();
    p.scrub(1);
    const color = ctx.getImageData(Math.round(x + 240), Math.round(y - 130), 1, 1).data;
    expect(color[1] > 90 && color[0] < 65, "keyframe xy/color/opacity " + color);
    p.seek(1, 0, 0);
    const [ax, ay] = red();
    const l = pages[1].layers.find((l) => l.fx?.id === "arm");
    p.scrub(2);
    expect(near(red(), ax + 200 - l.w / 2, ay + l.w / 2), "moving pivot " + red());
    p.scrub(0);
    expect(near(red(), ax, ay), "parent rewind");
    p.seek(2, 0, 0);
    const [dx] = red();
    p.scrub(1);
    expect(red()[0] > dx + 330, "custom velocity");
    p.show(3);
    cb(0);
    cb(2500);
    expect(p.state().looping, "continuous loop");
    const before = c.toDataURL();
    p.next();
    expect(p.state().group === 1, "advance while looping");
    cb(2500);
    cb(3000);
    const mid = c.toDataURL();
    p.next();
    cb(3000);
    cb(3400);
    expect(p.state().group === 2 && before !== mid && mid !== c.toDataURL(), "loop across groups");
    p.pause();
    const snapshot = p.capture(),
      after = c.toDataURL();
    p.show(3);
    p.restore(snapshot);
    expect(after === c.toDataURL(), "restore loop phase");
    p.reduce(true);
    expect(!p.state().playing, "reduced motion");
    p.reduce(false);
    p.seek(4, 0);
    const [wx, wy] = red();
    p.seek(4, 1);
    expect(near(red(), wx + 100, wy + 60), "parent + child translation " + red());
    const l2 = pages[4].layers.find((l) => l.fx?.id === "wheel");
    l2.fx.parent = "wheel";
    expect(
      timeline(pages[4]).warnings.some((s) => s.includes("循環")),
      "parent cycle",
    );
    p.destroy();
    return failures;
  }, deck);
  assert.deepEqual(failures, []);
  console.log(
    "PASS keyframes, tint, custom easing, nested pivot, transforms, continuous loops and clock transfer",
  );
} finally {
  await b.close();
}
