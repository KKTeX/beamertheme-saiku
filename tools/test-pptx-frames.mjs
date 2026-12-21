// Compare the two independently compiled PDFs through the actual presenter.
import assert from "node:assert/strict";
import { browserForPreview, pdfContext, convert } from "./animation-preview.mjs";

const browser = await browserForPreview();
try {
  const tab = await pdfContext(browser);
  const decks = [];
  for (const file of process.argv.slice(2)) decks.push(await convert(tab, file, 1440, true));
  assert.equal(decks.length, 2);
  assert.equal(decks[0].length, decks[1].length);
  const { times, errors } = await tab.evaluate(async (decks) => {
    const { timeline, preparePage, paint } = await import("/animation.mjs");
    const canvas = document.createElement("canvas");
    canvas.width = 1440;
    canvas.height = 810;
    const ctx = canvas.getContext("2d", { willReadFrequently: true });
    const times = [], errors = [];
    for (let i = 0; i < decks[0].length; i++) {
      const pair = await Promise.all(decks.map(async (d) => timeline(await preparePage(d[i]), d[i - 1])));
      times.push(pair.map((p) => ({
        warnings: p.warnings, groups: p.groups, transition: p.page.transition?.type,
        duration: p.page.transition?.duration, events: p.events.map(
          ({ group, at, duration, effect, trigger, stage }) => ({ group, at, duration, effect, trigger, stage }),
        ),
      })));
      function compare(group, time) {
        const [a, b] = pair.map((p) => {
          paint(ctx, p, group, time);
          return ctx.getImageData(0, 0, 1440, 810).data;
        });
        let delta = 0;
        for (let j = 0; j < a.length; j += 4)
          for (let c = 0; c < 3; c++) delta += Math.abs(a[j + c] - b[j + c]);
        errors.push(delta / (1440 * 810 * 3 * 255));
      }
      pair[0].groups.forEach((duration, group) => {
        for (const t of new Set([0, 0.5 * duration, duration])) compare(group, t);
      });
      for (const [key, { duration }] of pair[0].triggers) {
        for (const t of [duration / 2, duration]) {
          for (const p of pair) p.triggerTimes.set(key, t);
          compare(0, 0);
        }
      }
    }
    return { times, errors };
  }, decks);
  for (const [before, after] of times) {
    assert.deepEqual(before.warnings, []);
    assert.deepEqual(before, after);
  }
  const max = Math.max(...errors), mean = errors.reduce((a, b) => a + b, 0) / errors.length;
  console.log(errors.length, "frames, mean RGB error", mean.toFixed(6), "max", max.toFixed(6));
  assert.ok(max < 0.025, "large visual change");
} finally {
  await browser.close();
}
