// Render transparent frames in the same isolated Chromium context as PDF export.
import fs from "node:fs";
import path from "node:path";
import { browserForPreview, pdfContext } from "../animation-preview.mjs";

const folder = process.argv[2];
const input = JSON.parse(fs.readFileSync(0, "utf8"));
const browser = await browserForPreview();
try {
  const tab = await pdfContext(browser);
  await tab.evaluate(async ({ model, w, h, phases }) => {
    const { drawModel } = await import("/animation.mjs");
    const canvas = document.createElement("canvas");
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext("2d", { willReadFrequently: true });
    ctx.translate(w / 2, h / 2);
    const layer = { w, h, fx: model };
    window.frameBatch = (start) => phases.slice(start, start + 12).map((t) => {
      ctx.clearRect(-w / 2, -h / 2, w, h);
      drawModel(ctx, layer, t);
      return canvas.toDataURL("image/png").split(",")[1];
    });
  }, input);
  for (let start = 0; start < input.phases.length; start += 12) {
    const batch = await tab.evaluate((n) => window.frameBatch(n), start);
    for (const [index, png] of batch.entries())
      fs.writeFileSync(path.join(folder, (start + index) + ".png"), Buffer.from(png, "base64"));
  }
} finally {
  await browser.close();
}
