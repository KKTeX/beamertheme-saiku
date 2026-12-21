#!/usr/bin/env node
import assert from "node:assert/strict";
import { browserForPreview, pdfContext, convert } from "./animation-preview.mjs";
import { timeline, compileExpression } from "../viewer/animation.mjs";
const vars = new Map([["t", 2]]);
assert.equal(compileExpression("-t^2+max(3,4)*sin(pi/2)+2^-2", vars)(vars), 0.25);
for (const expr of ["this.constructor", "window.open()", "foo", "t=1", "t+()", "2 3", "t".repeat(600)])
  assert.throws(() => compileExpression(expr, vars));
const b = await browserForPreview();
try {
  const tab = await pdfContext(b);
  const deck = await convert(tab, "build/dynamic-demo.pdf", 960, true);
  const plans = deck.map((p, i) => timeline(p, deck[i - 1]));
  assert.deepEqual(
    plans.flatMap((p) => p.warnings),
    [],
  );
  assert.deepEqual(
    plans.map((p) => p.groups.length),
    [1, 1, 3, 1, 4],
  );
  assert.deepEqual(
    plans[4].events.map((e) => e.group),
    [1, 2, 2, 3, 3],
  );
  await tab.setViewportSize({ width: 960, height: 540 });
  const checks = await tab.evaluate(async (deck) => {
    const { createPlayer, preparePage } = await import("/animation.mjs");
    const c = document.createElement("canvas");
    document.body.replaceChildren(c);
    document.body.style.margin = "0";
    const p = createPlayer(c, await Promise.all(deck.map(preparePage))),
      ctx = c.getContext("2d");
    const pixel = (x, y) => ctx.getImageData(Math.round(x), Math.round(y), 1, 1).data;
    const failures = [];
    const check = (ok, why) => {
      if (!ok) failures.push(why);
    };
    const center = (l) => [l.x + l.w / 2, l.y + l.h / 2];
    const [cx, cy] = center(deck[0].layers.find((l) => l.fx?.id === "point"));
    for (const v of [-2, -1, 0, 1, 2]) {
      p.seek(0, 0, v + 2);
      check(p.state().variables.t === v, "t");
      const x = cx + 120 * v,
        y = cy - 40 * v * v;
      const [r, g, b] = pixel(x, y + 5);
      check(v < 0 ? r - b > 100 : b - r > 100, "point " + v);
      const color = pixel(x + 45, y - 30 * v);
      check(Math.abs(color[2] - color[0]) > 60, "tangent " + v + " " + color);
    }
    p.seek(1, 0, 2);
    const [x, y] = center(deck[1].layers.find((l) => l.fx?.id === "b"));
    check(pixel(x + 150, y + 80)[1] < 40, "moving target");
    const bar = deck[2].layers.find((l) => l.fx?.pen);
    const [bx, by] = center(bar),
      zero = by + bar.h / 2;
    p.seek(2, 0);
    check(pixel(bx, zero + 24)[1] - pixel(bx, zero + 24)[0] > 60, "negative");
    p.seek(2, 1);
    check(pixel(bx, zero - 24)[1] - pixel(bx, zero - 24)[0] > 60, "positive");
    for (const page of [2, 3]) {
      p.seek(page, 0, 0);
      const first = c.toDataURL();
      p.seek(page, p.state().groups - 1);
      check(first !== c.toDataURL(), "changed chart");
      p.seek(page, 0, 0);
      check(first === c.toDataURL(), "rewind");
    }
    p.seek(0, 0, 1);
    return failures;
  }, deck);
  await tab.screenshot({ path: "build/dynamic-frame.png" });
  assert.deepEqual(checks, []);
  console.log(
    "PASS math parser, tangent and graph pixels, live target, signed charts, series, category and level builds",
  );
} finally {
  await b.close();
}
