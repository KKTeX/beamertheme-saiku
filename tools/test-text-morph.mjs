#!/usr/bin/env node
import assert from "node:assert/strict";
import { timeline, matchTerms } from "../viewer/animation.mjs";
import { browserForPreview, pdfContext, convert } from "./animation-preview.mjs";
const b = await browserForPreview();
try {
  const tab = await pdfContext(b);
  const d = await convert(tab, "build/text-morph-demo.pdf", 960, true);
  const plans = d.map((p, i) => timeline(p, d[i - 1]));
  assert.deepEqual(
    plans.flatMap((p) => p.warnings),
    [],
  );
  const ids = (i, key) => d[i].layers.map((l) => l.fx?.id).filter((s) => s?.startsWith(key));
  for (const [i, key, order] of [
    [0, "text.letters", [2, 0, 1, 3]],
    [0, "text.words", [2, 1, 0]],
    [0, "text.phrases", [1, 0, 2]],
    [2, "code.call", [0, 1, 4, 3, 2, 5]],
  ]) {
    const a = ids(i, key);
    assert.equal(a.length, order.length);
    assert.deepEqual(
      ids(i + 1, key),
      order.map((j) => a[j]),
    );
  }
  const math = (i) => d[i].layers.filter((l) => l.fx?.id.startsWith("math."));
  const pairs = matchTerms(math(4), math(5));
  assert.equal(pairs.length, 1);
  assert.equal(pairs[0][0].fx.id, "math.eq.named.inner.1");
  assert.ok(pairs[0][0].w > pairs[0][1].w * 3);
  assert.deepEqual(
    plans[6].events.map((e) => e.group),
    [1, 1, 2, 2],
  );
  const tests = await tab.evaluate(async (d) => {
    const { preparePage, createPlayer } = await import("/animation.mjs");
    const c = document.createElement("canvas"),
      p = createPlayer(c, await Promise.all(d.map(preparePage)), { manual: true });
    const results = [];
    for (const i of [1, 3, 5]) {
      p.show(i - 1);
      const first = c.toDataURL();
      p.show(i, true);
      p.advance(0.65);
      const half = c.toDataURL();
      p.finish();
      results.push(first !== half && half !== c.toDataURL());
    }
    return results;
  }, d);
  assert.ok(tests.every(Boolean));
  console.log(
    "PASS glyph, word, Japanese phrase and code token moves, explicit formula mappings and nested paragraphs",
  );
} finally {
  await b.close();
}
