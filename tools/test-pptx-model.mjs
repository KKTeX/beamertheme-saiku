// Playback assertions for the imported project supplied by test-pptx-model.py.
import assert from "node:assert/strict";
import { browserForPreview, convert, pdfContext } from "./animation-preview.mjs";

const browser = await browserForPreview();
try {
  const tab = await pdfContext(browser);
  const pages = await convert(tab, process.argv[2], 960, true);
  const result = await tab.evaluate(async (deck) => {
    const { createPlayer, preparePage } = await import("/animation.mjs");
    const canvas = document.createElement("canvas");
    const player = createPlayer(canvas, await Promise.all(deck.map(preparePage)), { manual: true });
    const ctx = canvas.getContext("2d", { willReadFrequently: true });
    const snap = () => canvas.toDataURL();
    function blue() {
      const pixels = ctx.getImageData(0, 110, 960, 420).data;
      let count = 0;
      for (let i = 0; i < pixels.length; i += 4)
        if (pixels[i + 2] - pixels[i] > 35) count++;
      return count;
    }
    const start = snap();
    player.advance(1);
    const rotated = snap();
    player.rotateModel("solid", 45, 90);
    const dragged = snap();
    player.seek(1, 0, 0);
    const before = blue();
    player.scrub(3);
    const flat = blue();
    player.scrub(6);
    const after = blue();
    player.destroy();
    return { rotation: start !== rotated, interaction: rotated !== dragged, before, flat, after };
  }, pages);
  assert.ok(result.rotation && result.interaction);
  assert.ok(result.before > 5000 && result.before > result.flat * 1.6 && result.before === result.after, JSON.stringify(result));
  console.log("PASS imported model playback", result);
} finally {
  await browser.close();
}
