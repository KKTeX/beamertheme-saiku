// Sample the actual transforms presented to drawImage, including pivots.
// No raster matching or access to the player's private easing functions.
import fs from "node:fs";
import { browserForPreview, convert, pdfContext } from "./animation-preview.mjs";

const [output, ...files] = process.argv.slice(2);
const browser = await browserForPreview();
try {
  const tab = await pdfContext(browser);
  const results = [];
  for (const file of files) {
    const [page] = await convert(tab, file, 1920, true);
    results.push(await tab.evaluate(async (page) => {
      const { paint, preparePage, timeline } = await import("/animation.mjs");
      const plan = timeline(await preparePage(page));
      if (plan.warnings.length) throw Error(plan.warnings.join(", "));
      const canvas = document.createElement("canvas");
      canvas.width = page.w;
      canvas.height = page.h;
      const ctx = canvas.getContext("2d");
      const layers = new Map(plan.items.map(({ layer }) => [layer.image, layer]));
      const samples = {};
      ctx.drawImage = (image) => {
        const l = layers.get(image);
        if (!l?.fx?.id) return;
        const { a, b, e, f } = ctx.getTransform();
        const angle = Math.atan2(b, a) * 180 / Math.PI;
        (samples[l.fx.id] ??= []).push([
          (e - l.x - l.w / 2) * 960 / page.w,
          (f - l.y - l.h / 2) * 960 / page.w,
          angle, Math.hypot(a, b),
        ]);
      };
      for (let ms = 0; ms <= 1200; ms += 5) paint(ctx, plan, 0, ms / 1000);
      return samples;
    }, page));
  }
  fs.writeFileSync(output, JSON.stringify(results));
} finally {
  await browser.close();
}
