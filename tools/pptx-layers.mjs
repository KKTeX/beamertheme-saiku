// Adapter for saiku-pptx.py. Resolve scheduling, overlays, editor changes and
// motion paths with the same code as the offline player.
import fs from "node:fs";
import path from "node:path";
import { browserForPreview, convert, pdfContext } from "./animation-preview.mjs";
import { timeline, offset, eventOrigin } from "../viewer/animation.mjs";
import { sampleMotion } from "./saikupptx/motion.mjs";

function effect(plan, event) {
  const item = plan.items[event.layer];
  const track = item?.tracks.find((t) => t[event.kind] === event);
  if (!track) {
    plan.warnings.push(event.effect + " は PowerPoint で再生できません");
    return null;
  }
  const f = track.f;
  const { w, h } = plan.page, l = item.layer;
  const [ox, oy] = event.kind === "action" && (f.frames || f.path !== "none" || f.home)
    ? eventOrigin(plan, event) : [l.x + l.w / 2, l.y + l.h / 2];
  // p:animMotion uses layout coordinates relative to the *original*
  // center. saiku offsets start at the current pose on this click.
  const originX = ox - l.x - l.w / 2, originY = oy - l.y - l.h / 2;
  const repeat = event.kind === "action" || (!track.action && !(track.enter && track.exit && event.kind === "exit"))
    ? f.repeat : 1;
  const reverse = event.kind === "action" && f.reverse;
  const result = {
    ...event, repeat, reverse, ease: f.ease, direction: f.direction,
    duration: event.duration / repeat / (reverse ? 2 : 1),
    finish: (track.exit || track.action || track.enter) === event ? f.finish : null,
  };
  // Store the original parameters too. A PowerPoint polyline cannot identify
  // the analytic curve it samples, nor can a fallback fade identify the
  // original effect. The importer checks these against the native timing.
  const original = { ease: f.ease, finish: result.finish };
  result.original = original;
  if (event.kind !== "action") {
    original[event.kind === "enter" ? "in" : "out"] = event.effect;
    original.direction = f.direction;
    return result;
  }
  if (f.vertices && f.faces && f.turn) {
    // Keep the actual click group separate from the embedded GLB so the
    // PowerPoint timeline can drive a native 3D Turntable on the same cue.
    item.modelClock = { group: event.group ?? event.stage ?? 0 };
    if (event.at > 3600 || result.duration > 3600)
      plan.warnings.push(event.id + " の 3D の開始待ち、または所要時間を 3600 秒に制限");
    item.model = {
      vertices: f.vertices, faces: f.faces, deformed: f.deformed,
      turn: f.turn, view: f.view || [-20, 25, 0], color: f.color,
      duration: Math.min(3600, result.duration), reverse,
      repeat: f.ambient ? "until-end" : f.loop ? "until-click" : repeat,
      ease: f.ease, start: event.group > 0 || event.trigger ? "click" : "with",
      delay: Math.min(3600, event.at), trigger: event.trigger, finish: result.finish,
    };
    if (!f.frames && f.path === "none" && !f.home && f.emphasis === "none") return null;
  }
  if (f.emphasis !== "none") {
    original.emphasis = f.emphasis;
    if (f.emphasis === "spin") original.angle = f.angle;
    if (f.scale !== 1.3) original.scale = f.scale;
    if (f.color !== "#F29B32") original.color = f.color;
  }
  for (const field of ["pivot", "home", "orient", "smooth", "trace", "to", "follow"]) {
    if (f[field]) original[field] = f[field];
  }
  if (f.path !== "none") {
    if (f.path === "custom") original.route = f.route.map((p) => p.map((n) => n * 960 / f.units));
    else {
      original.path = f.path;
      if (!f.to && !f.follow) Object.assign(original, { dx: f.dx * 960 / f.units, dy: f.dy * 960 / f.units });
    }
  }
  Object.assign(result, { emphasis: f.emphasis, scale: f.scale, angle: f.angle, color: f.color });
  if (f.frames) {
    original.keyframes = f.frames.map((p) => [p.t, p.x * 960 / f.units, p.y * 960 / f.units,
      p.angle, p.scale, p.opacity, ...(p.color ? [p.color] : [])]);
  }
  sampleMotion(plan, item, track, result);
  if (!result.frames && (f.path !== "none" || f.home)) {
    const unit = w / f.units;
    const target = f.home ? l : track.target;
    const route = target ? { ...f, path: f.home ? "line" : f.path,
      dx: (target.x + target.w / 2 - ox) / unit, dy: (target.y + target.h / 2 - oy) / unit } : f;
    const points = route.path === "custom" && !route.smooth ? [[0, 0], ...route.route] :
      route.path === "line" ? [[0, 0], [route.dx, route.dy]] :
      Array.from({ length: 121 }, (_, n) => offset(route, n / 120));
    result.points = points.map(([x, y]) => [(originX + x * unit) / w, (originY + y * unit) / h]);
  }
  for (const key of ["trace", "orient", "count"]) {
    if (f[key]) plan.warnings.push(event.id + " の " + key + " は位置のみ、または静止状態で出力");
  }
  if (f.follow && (event.trigger || f.reverse || f.repeat > 1))
    plan.warnings.push(event.id + " の追従は最初の往路を使用");
  return result;
}

// Reuse the viewer's exact camera, triangulation, lighting and depth test.
// Two near-transparent pixels preserve the drawing box when PDF.js crops
// the imported poster to its visible pixels on a second export.
async function poster(tab, layer, file) {
  const data = await tab.evaluate(async ({ model, w, h }) => {
    const { drawModel } = await import("/animation.mjs");
    const canvas = document.createElement("canvas");
    const scale = Math.min(1, 1200 / Math.max(w, h));
    canvas.width = w = Math.max(1, Math.round(w * scale));
    canvas.height = h = Math.max(1, Math.round(h * scale));
    const ctx = canvas.getContext("2d");
    ctx.fillStyle = "rgba(0,0,0,0.01)";
    ctx.fillRect(0, 0, 2, 2);
    ctx.fillRect(w - 2, h - 2, 2, 2);
    ctx.translate(w / 2, h / 2);
    drawModel(ctx, { fx: model, w, h }, 0);
    return canvas.toDataURL().split(",")[1];
  }, layer);
  fs.writeFileSync(file, Buffer.from(data, "base64"));
}

const [pdf, folder, width] = process.argv.slice(2);
const browser = await browserForPreview();
try {
  const tab = await pdfContext(browser);
  const preview = pdf === "--model-preview";
  const pages = preview ? [] : await convert(tab, pdf, +width, true);
  const slides = pages.map((p, i) => {
    const plan = timeline(p, pages[i - 1]);
    const events = plan.events.map((e) => effect(plan, e)).filter(Boolean);
    const layers = plan.items.map(({ layer: l, parent, model, modelClock }, j) => {
      const { x, y, w, h, fx, virtual } = l;
      if (fx?.vertices && fx.faces && fx.turn && !model) {
        // Repeated overlays can have no scheduled action on this page.
        const end = !fx.reverse && fx.finish !== "reset";
        const view = (fx.view || [-20, 25, 0]).map((v, k) => end ? (v + fx.turn[k]) % 360 : v);
        model = { vertices: end && fx.deformed || fx.vertices, faces: fx.faces, color: fx.color,
          view, turn: [0, 0, 0], duration: fx.duration };
      }
      if (!virtual && !model) {
        const png = Buffer.from(l.src.split(",")[1], "base64");
        fs.writeFileSync(path.join(folder, i + "-" + j + ".png"), png);
        delete l.src;
      }
      if (fx?.draggable || fx?.bind || fx?.video || fx?.link || fx?.exclusive || fx?.dim)
        plan.warnings.push((fx.id || j) + " の連動や操作は静止状態で出力");
      return { x, y, w, h, virtual, model, modelClock, id: fx?.id, jump: fx?.jump, animated: !!fx || !!l.parent, parent: parent?.index };
    });
    return { w: p.w, h: p.h, layers, transition: p.transition, events, links: p.links,
      warnings: [...new Set(plan.warnings)] };
  });
  if (preview) {
    const layers = JSON.parse(fs.readFileSync(0, "utf8"));
    for (const [i, layer] of layers.entries()) await poster(tab, layer, path.join(folder, i + ".png"));
  } else {
    for (const [i, slide] of slides.entries())
      for (const [j, layer] of slide.layers.entries())
        if (layer.model && !layer.virtual) await poster(tab, layer, path.join(folder, i + "-" + j + ".png"));
    fs.writeFileSync(path.join(folder, "slides.json"), JSON.stringify(slides));
  }
} finally {
  await browser.close();
}
