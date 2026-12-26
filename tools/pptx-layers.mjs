// Adapter for saiku-pptx.py. Resolve scheduling, overlays, editor changes and
// motion paths with the same code as the offline player.
import fs from "node:fs";
import path from "node:path";
import { browserForPreview, convert, pdfContext } from "./animation-preview.mjs";
import { timeline, offset, eventOrigin } from "../viewer/animation.mjs";
import { progress, sampleMotion } from "./saikupptx/motion.mjs";
import { carry, dims, entrances, faded, focus, links, tilt, unseen } from "./saikupptx/kin.mjs";
import { ROUGH, appearance, hasMarks, marks, placement, sway, sways } from "./saikupptx/marks.mjs";

// Opacity and color of keyframes, over one pass.
function shades(f) {
  const last = f.frames.at(-1).t, out = {};
  if (f.frames.some((p) => p.opacity !== 1)) {
    const steps = f.ease === "linear" ? 1 : 12;
    out.veil = [[0, f.frames[0].opacity]];
    for (const [i, b] of f.frames.slice(1).entries()) {
      const a = f.frames[i];
      if (b.t > a.t) for (let j = 1; j <= (a.opacity === b.opacity ? 1 : steps); j++) {
        const u = j / steps, end = a.opacity === b.opacity;
        out.veil.push([(a.t + (b.t - a.t) * (end ? 1 : u)) / last, a.opacity + (b.opacity - a.opacity) * (end ? 1 : progress(u, f.ease))]);
      }
    }
  }
  if (f.frames.some((p) => p.color)) {
    out.pace = f.ease;
    // One color at the end of a stretch holds for all of it.
    out.tones = f.frames.slice(1).map((b, i) => [f.frames[i].t / last, b.t / last, f.frames[i].color || b.color, b.color || f.frames[i].color])
      .filter(([a, b, from]) => b > a && from).map(([a, b, ...c]) => [a, b, ...c.map((v) => v.replace("#", "").toUpperCase())]);
  }
  return out;
}

function effect(plan, event) {
  const item = plan.items[event.layer];
  const track = item?.tracks.find((t) => t[event.kind] === event);
  if (!track && event.kind === "focus") return null;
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
    // "until-end" sets only the second one. Both never stop on their own.
    loop: !!(event.loop || event.ambient), ambient: !!event.ambient,
  };
  // Store the original parameters too. A PowerPoint polyline cannot identify
  // the analytic curve it samples, nor can a fallback fade identify the
  // original effect. The importer checks these against the native timing.
  const original = { ease: f.ease, finish: result.finish };
  result.original = original;
  // What is left of the object when the effect starts. Fades multiply.
  result.faded = faded(plan, item, event);
  const pose = placement(plan, item, event);
  // Shares of the object's size stay valid on a page of another format.
  result.base = { ...pose, x: pose.x / l.w, y: pose.y / l.h };
  if (event.kind !== "action") {
    original[event.kind === "enter" ? "in" : "out"] = event.effect;
    original.direction = f.direction;
    Object.assign(result, appearance(plan, item, f, event));
    if (ROUGH.has(result.effect)) plan.warnings.push(result.effect + " → " + (result.filter?.[2] ?? "fade").split("(")[0]);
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
  if (f.trace && f.color !== "#F29B32") original.color = f.color;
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
  if (f.frames) Object.assign(result, shades(f));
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
  result.marks = marks(plan, item, track, event, result.duration, reverse);
  const still = !result.points && !result.frames;
  if (sways(f.emphasis)) {
    result.sway = sway(item, f);
    result.emphasis = "none";
  } else if (hasMarks(f.emphasis)) {
    // The object itself rests. Only its marks move.
    result.emphasis = "none";
    result.quiet = still;
  }
  tilt(plan, item, event, result);
  if (f.count) plan.warnings.push(event.id + " の count は静止状態で出力");
  if (f.orient && f.reverse) plan.warnings.push(event.id + " の帰り道の向きは行きと同じ");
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

// --plain: geometry and timing only. --pages 3,8: pictures of those pages.
const [pdf, folder, width, mode, list] = process.argv.slice(2);
const browser = await browserForPreview();
try {
  const tab = await pdfContext(browser);
  const preview = pdf === "--model-preview";
  const only = mode === "--pages" ? list.split(",").map(Number) : null;
  const pages = preview ? [] : await convert(tab, pdf, +width, true, { plain: mode === "--plain", only });
  if (only) {
    const found = pages.map((p, n) => p.layers.map((l, j) => {
      if (l.src) fs.writeFileSync(path.join(folder, only[n] - 1 + "-" + j + ".png"), Buffer.from(l.src.split(",")[1], "base64"));
      return { x: l.x, y: l.y, w: l.w, h: l.h };
    }));
    fs.writeFileSync(path.join(folder, "pictures.json"), JSON.stringify(found));
  }
  const slides = only ? [] : pages.map((p, i) => {
    const plan = timeline(p, pages[i - 1]);
    let events = entrances(plan, plan.events.flatMap((e) => {
      const own = effect(plan, e);
      return own ? [...(plan.items[own.layer].layer.virtual ? [] : [own]), ...carry(plan, e, own)] : [];
    }));
    events = unseen(plan, [...events, ...links(plan), ...dims(plan), ...focus(plan)]);
    const layers = plan.items.map(({ layer: l, parent, model, modelClock }, j) => {
      const { x, y, w, h, fx, virtual } = l;
      if (fx?.vertices && fx.faces && fx.turn && !model) {
        // Repeated overlays can have no scheduled action on this page.
        const end = !fx.reverse && fx.finish !== "reset";
        const view = (fx.view || [-20, 25, 0]).map((v, k) => end ? (v + fx.turn[k]) % 360 : v);
        model = { vertices: end && fx.deformed || fx.vertices, faces: fx.faces, color: fx.color,
          view, turn: [0, 0, 0], duration: fx.duration };
      }
      if (!virtual && !model && l.src) {
        const png = Buffer.from(l.src.split(",")[1], "base64");
        fs.writeFileSync(path.join(folder, i + "-" + j + ".png"), png);
        delete l.src;
      }
      if (fx?.draggable || fx?.bind || fx?.video || fx?.exclusive)
        plan.warnings.push((fx.id || j) + " の連動や操作は静止状態で出力");
      return { x, y, w, h, virtual, model, modelClock, id: fx?.id, jump: fx?.jump, animated: !!fx || !!l.parent, parent: parent?.index };
    });
    return { w: p.w, h: p.h, layers, transition: p.transition, events, links: p.links,
      warnings: [...new Set(plan.warnings)] };
  });
  if (preview) {
    const layers = JSON.parse(fs.readFileSync(0, "utf8"));
    for (const [i, layer] of layers.entries()) await poster(tab, layer, path.join(folder, i + ".png"));
  } else if (!only) {
    for (const [i, slide] of slides.entries())
      for (const [j, layer] of slide.layers.entries())
        if (layer.model && !layer.virtual) await poster(tab, layer, path.join(folder, i + "-" + j + ".png"));
    fs.writeFileSync(path.join(folder, "slides.json"), JSON.stringify(slides));
  }
} finally {
  await browser.close();
}
