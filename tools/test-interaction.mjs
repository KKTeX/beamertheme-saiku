#!/usr/bin/env node
import assert from "node:assert/strict";
import { browserForPreview, pdfContext, convert, html } from "./animation-preview.mjs";
const b = await browserForPreview();
try {
  const tab = await pdfContext(b),
    deck = await convert(tab, "build/interaction-demo.pdf", 960, true);
  const failures = await tab.evaluate(async (deck) => {
    const { createPlayer, preparePage } = await import("/animation.mjs");
    const c = document.createElement("canvas"),
      p = createPlayer(c, await Promise.all(deck.map(preparePage)), { reducedMotion: true });
    const errors = [],
      expect = (x, s) => {
        if (!x) errors.push(s);
      };
    const frame = () => c.toDataURL();
    const first = frame();
    p.trigger("hint");
    const h1 = frame();
    p.trigger("hint");
    const h2 = frame();
    expect(h1 !== first && h2 !== h1 && p.state().stages.hint === 2, "two clicks");
    p.trigger("hint");
    expect(frame() === first, "close");
    p.trigger("hint");
    p.trigger("a");
    p.trigger("b");
    expect(p.state().activated.join() === "hint,b", "exclusive");
    const quiz = frame();
    p.next();
    p.trigger("hint");
    p.back();
    expect(frame() === quiz, "back to quiz");
    p.trigger("proof");
    expect(p.state().index === 1, "branch");
    p.trigger("return");
    expect(frame() === quiz, "branch return");
    const link = deck[0].links[0],
      id = p.hitTest(link.x + 2, link.y + 5);
    expect(p.trigger(id) && p.state().index === 1, "PDF link");
    p.back();
    expect(frame() === quiz, "link return");
    p.show(2);
    const before = frame();
    const l = deck[2].layers.find((l) => l.fx?.id === "A");
    expect(p.drag("A", 0.1, -0.1) && before !== frame(), "drag");
    expect(p.hitTest(l.x + l.w / 2 + 96, l.y + l.h / 2 - 96) === "A", "drag hit test");
    const after = frame(),
      state = p.capture();
    p.replay();
    p.restore(state);
    expect(frame() === after, "drag restore");
    p.destroy();
    return errors;
  }, deck);
  assert.deepEqual(failures, []);
  const live = await b.newPage();
  await live.route("**/*", (r) => r.fulfill({ body: html(deck), contentType: "text/html" }));
  await live.goto("https://slides.test/");
  await live.selectOption("#page", "2");
  const l = deck[2].layers.find((l) => l.fx?.id === "A"),
    box = await live.locator("canvas").boundingBox();
  const x = box.x + ((l.x + l.w / 2) * box.width) / 960,
    y = box.y + ((l.y + l.h / 2) * box.height) / 540;
  const png = () => live.locator("canvas").evaluate((c) => c.toDataURL());
  const initial = await png();
  await live.mouse.move(x, y);
  await live.mouse.down();
  await live.mouse.move(x + 55, y + 20, { steps: 4 });
  await live.mouse.up();
  assert.ok(initial !== (await png()));
  assert.equal(await live.inputValue("#page"), "2");
  console.log(
    "PASS multi-click hints, quiz, back, PDF destination, branching/return, actual pointer drag and sync",
  );
} finally {
  await b.close();
}
