// Objects that hang on others. The player draws a child inside the pose of
// its parents. PowerPoint moves every shape on its own, so each effect of a
// parent becomes one effect of every shape below it. A turn or a change of
// size takes the child around the middle of the parent.
import { poseOf } from "../../viewer/animation.mjs";
import { poses, sampleMotion } from "./motion.mjs";
import { poseAt, sway, appearance } from "./marks.mjs";

// What the player hands down (see drawItem in viewer/animation.mjs).
const SWAYS = ["shake", "wave", "teeter", "wobble", "bounce", "breathing", "blink", "pendulum"];
const SIZES = ["spin", "grow", "shrink", "vertical-grow", "pulse", "grow-shrink"];
const WHOLE = ["appear", "disappear", "fade", "fly", "rise", "sink", "float", "zoom", "faded-zoom"];

const below = (item, top) => {
  for (let p = item.parent; p; p = p.parent) if (p === top) return true;
  return false;
};
const middle = ({ layer: l }) => [l.x + l.w / 2, l.y + l.h / 2];

// A point on the slide after `item` has taken it along.
function taken(plan, item, event, [x, y]) {
  const pose = poseAt(plan, item, event, event.at), [mx, my] = middle(item);
  const c = Math.cos(pose.rotation), s = Math.sin(pose.rotation), u = (x - mx) * pose.sx, v = (y - my) * pose.sy;
  return [mx + pose.x + u * c - v * s, my + pose.y + u * s + v * c];
}

// The center of `item` from the center of `top`, before `top` moves.
function lever(plan, item, top, event) {
  const pose = poseAt(plan, item, event, event.at), [mx, my] = middle(item);
  let point = [mx + pose.x, my + pose.y];
  for (let p = item.parent; p && p !== top; p = p.parent) point = taken(plan, p, event, point);
  const [x, y] = middle(top);
  return [point[0] - x, point[1] - y];
}

// The opacity just before an effect starts, with that of all parents.
export function faded(plan, item, event) {
  let value = 1;
  for (let p = item; p; p = p.parent) value *= poseAt(plan, p, event, event.at - 1e-6).opacity;
  return value;
}

// A way inside turned or resized parents points elsewhere on the slide.
export function tilt(plan, item, event, result) {
  if (!item.parent || !(result.points || result.frames)) return;
  const at = (x, y) => {
    let point = [x, y];
    for (let p = item.parent; p; p = p.parent) point = taken(plan, p, event, point);
    return point;
  };
  const { w, h } = plan.page, o = at(0, 0), e = at(1, 0), f = at(0, 1);
  const [a, b, c, d] = [e[0] - o[0], e[1] - o[1], f[0] - o[0], f[1] - o[1]];
  if (Math.hypot(a - 1, b, c, d - 1) < 1e-6) return;
  const turn = (x, y) => [(a * x * w + c * y * h) / w, (b * x * w + d * y * h) / h];
  if (result.points) result.points = result.points.map(([x, y]) => turn(x, y));
  if (result.frames) result.frames = result.frames.map((p) => { const [x, y] = turn(p.x, p.y); return { ...p, x, y }; });
  if (result.away) result.away = turn(...result.away);
}

// The importer knows neither parents nor links. The shape gets a way of its own there.
function written(frames, w, h) {
  const [first] = frames, ratio = (960 * h) / w, round = (v) => +v.toFixed(3);
  return { ease: "linear", keyframes: frames.map((p) => [round(p.t / 1000), round((p.x - first.x) * 960),
    round((p.y - first.y) * ratio), round(p.angle), round(p.scale), p.opacity ?? 1]) };
}

const PLAIN = { kind: "action", effect: "none", emphasis: "none", repeat: 1, reverse: false, ease: "linear", direction: "right",
  finish: null, faded: 1, stage: undefined, trigger: undefined };

// \saikuconnect: a line between two objects moves, turns and stretches with them
// (see linkTransform in viewer/animation.mjs).
export function links(plan) {
  const out = [], { w, h } = plan.page;
  for (const [layer, item] of plan.items.entries()) {
    if (!item.ends) continue;
    const id = item.layer.fx.id || item.layer.fx.key, [cx, cy] = middle(item);
    const ends = item.ends.map((p) => plan.items.indexOf(p));
    const near = plan.events.filter((e) => ends.includes(e.layer));
    if (near.some((e) => e.trigger || e.loop || e.ambient)) {
      plan.warnings.push(id + " の線は、クリック対象や終わらない動きには付いていかない");
      continue;
    }
    const at = (group, time) => {
      const [a, b] = item.ends.map((p) => ({ l: p.layer, m: middle(p), pose: poseOf(plan.page, p, group, time, new Map()) }));
      const [x, y] = [b.m[0] - a.m[0], b.m[1] - a.m[1]], [u, v] = [x + b.pose.x - a.pose.x, y + b.pose.y - a.pose.y];
      const d = Math.hypot(x, y), far = Math.hypot(u, v);
      const radius = ({ l }, x, y, length, sx = 1, sy = 1) => 0.5 * length * Math.min((l.w * sx) / Math.abs(x), (l.h * sy) / Math.abs(y));
      const left = radius(a, x, y, d), start = radius(a, u, v, far, a.pose.sx, a.pose.sy);
      const scale = (far - start - radius(b, u, v, far, b.pose.sx, b.pose.sy)) / (d - left - radius(b, x, y, d));
      const from = Math.atan2(y, x), to = Math.atan2(v, u);
      // The middle of the line along and beside its shaft.
      const [p, q] = [cx - a.m[0], cy - a.m[1]], along = p * Math.cos(from) + q * Math.sin(from), beside = q * Math.cos(from) - p * Math.sin(from);
      const s = start + (along - left) * scale;
      return { x: (a.m[0] + a.pose.x + s * Math.cos(to) - beside * Math.sin(to) - cx) / w,
        y: (a.m[1] + a.pose.y + s * Math.sin(to) + beside * Math.cos(to) - cy) / h, angle: ((to - from) * 180) / Math.PI, scale, opacity: 1 };
    };
    const shown = near.filter((e) => e.kind === "enter").sort((a, b) => a.group - b.group || a.at - b.at).at(-1);
    if (shown && !plan.events.some((e) => e.layer === layer && e.kind === "enter"))
      out.push({ ...PLAIN, id, layer, group: shown.group, at: shown.at, duration: 0.001, kind: "enter", effect: "appear", base: { x: 0, y: 0, opacity: 1 } });
    const gone = near.filter((e) => e.kind === "exit").sort((a, b) => a.group - b.group || a.at + a.duration - b.at - b.duration)[0];
    for (const group of [...new Set(near.filter((e) => e.kind === "action").map((e) => e.group))].sort((a, b) => a - b)) {
      const moves = near.filter((e) => e.kind === "action" && e.group === group);
      const begin = Math.min(...moves.map((e) => e.at)), end = Math.max(...moves.map((e) => e.at + e.duration));
      const ms = Math.max(1, Math.round((end - begin) * 1000)), first = at(group, begin - 1e-6);
      if (![first, at(group, end)].every((p) => p.scale > 0.001 && Number.isFinite(p.x + p.y))) continue;
      const sample = (time) => {
        const p = at(group, begin + time / 1000);
        return { ...p, t: time, angle: p.angle - first.angle, scale: Math.max(0.001, p.scale / first.scale) };
      };
      const cuts = new Set(Array.from({ length: 16 }, (_, i) => Math.round((ms * (i + 1)) / 16)));
      for (const e of moves) for (const t of [e.at, e.at + e.duration]) cuts.add(Math.round((t - begin) * 1000));
      const frames = poses(sample, cuts, plan.page);
      out.push({ ...PLAIN, id, layer, group, at: begin, duration: ms / 1000, frames, original: written(frames, w, h) });
    }
    if (gone) out.push({ ...PLAIN, id, layer, group: gone.group, at: gone.at + gone.duration, duration: 0.001, kind: "exit", effect: "disappear", base: { x: 0, y: 0, opacity: 1 } });
  }
  return out;
}

// The importer writes such a change of light as keyframes.
const lights = (e, was, rows) => ({ ease: "linear", finish: null,
  keyframes: rows.map(([t, v]) => [+(t * e.duration).toFixed(3), 0, 0, 0, 1, +(was * v).toFixed(3)]) });

// Lines of code outside the focus are pale (see drawItem in viewer/animation.mjs).
export function focus(plan) {
  const smooth = Array.from({ length: 9 }, (_, i) => [i / 8, (i / 8) ** 2 * (3 - i / 4)]);
  return plan.items.flatMap((item, layer) => {
    let light = 1;
    return (item.focus || []).flatMap(({ event: e, a, b }) => {
      const { line, id, key } = item.layer.fx, was = light;
      light = line >= a && line <= b ? 1 : 0.27;
      const veil = smooth.map(([t, u]) => [t, 1 + (light / was - 1) * u]);
      return was === light ? [] : [{ ...PLAIN, id: id || key, layer, group: e.group, at: e.at, duration: e.duration,
        effect: "dim", faded: was, veil, original: lights(e, was, veil) }];
    });
  });
}

// A list that dims what came before: the last step fades with the next one.
export function dims(plan) {
  return plan.items.flatMap((item, layer) => {
    const e = item.dim, veil = [[0, 1], [1, 0.31]];
    return e && !item.layer.virtual ? [{ ...PLAIN, id: item.layer.fx.id || item.layer.fx.key, layer, group: e.group, stage: e.stage, trigger: e.trigger,
      at: e.at, duration: Math.max(0.001, e.duration), effect: "dim", veil, original: lights(e, 1, veil) }] : [];
  });
}

// PowerPoint shows an object from the start if anything moves it before its
// entrance. The object appears where those effects would have taken it.
export function unseen(plan, events) {
  const out = [...events], { w, h } = plan.page, key = (e) => (e.group ?? 0) * 1e6 + e.at;
  for (const [layer, item] of plan.items.entries()) {
    const own = events.filter((e) => e.layer === layer);
    if (item.model || own.some((e) => e.trigger)) continue;
    const enter = own.filter((e) => e.kind !== "action").sort((a, b) => key(a) - key(b))[0];
    if (enter?.kind !== "enter") continue;
    // The entrance comes first in the list, too.
    const lead = out.findIndex((e) => e.layer === layer), place = out.indexOf(enter);
    if (lead < place) out.splice(lead, 0, ...out.splice(place, 1));
    const early = own.filter((e) => e.kind === "action" && key(e) < key(enter));
    if (!early.length) continue;
    const spot = (group, time) => {
      let point = middle(item), angle = 0, scale = 1;
      const [x, y] = point;
      for (let p = item; p; p = p.parent) {
        const pose = poseOf(plan.page, p, group, time, new Map()), [mx, my] = middle(p);
        const c = Math.cos(pose.rotation), s = Math.sin(pose.rotation), u = (point[0] - mx) * pose.sx, v = (point[1] - my) * pose.sy;
        point = [mx + pose.x + u * c - v * s, my + pose.y + u * s + v * c];
        angle += (pose.rotation * 180) / Math.PI;
        scale *= Math.abs(pose.sx);
      }
      return { x: (point[0] - x) / w, y: (point[1] - y) / h, angle, scale };
    };
    // An entrance has its own size at its start.
    const inner = enter.effect.includes("zoom") || enter.table;
    const now = spot(enter.group ?? 0, enter.at + (inner ? enter.duration : 0)), was = spot(0, -1);
    const hold = { x: now.x - was.x, y: now.y - was.y, angle: now.angle - was.angle, scale: inner ? 1 : now.scale / (was.scale || 1) };
    for (const e of early) {
      const legs = e.repeat * (e.reverse ? 2 : 1), here = (e.group ?? 0) === (enter.group ?? 0), at = out.indexOf(e);
      if (e.ambient || (e.loop && here)) out[at] = { ...e, group: enter.group, at: enter.at, original: { ...e.original } };
      else if (!here || e.at + e.duration * legs <= enter.at + 0.002) out.splice(at, 1);
      else {
        // Together, the paths begin at the entrance (see together.py). The rest is cut here.
        const gone = enter.at - e.at, ms = gone * 1000;
        if (e.frames && legs === 1) {
          const k = e.frames.findIndex((p) => p.t >= ms), a = e.frames[Math.max(0, k - 1)], b = e.frames[k], u = (ms - a.t) / Math.max(1, b.t - a.t);
          const mid = Object.fromEntries(["x", "y", "angle", "scale", "opacity"].map((n) => [n, (a[n] ?? 1) + ((b[n] ?? 1) - (a[n] ?? 1)) * u]));
          const frames = [{ ...mid, t: 0 }, ...e.frames.slice(k).filter((p) => p.t > ms).map((p) => ({ ...p, t: p.t - ms }))];
          for (const p of frames) { p.angle -= mid.angle; p.scale /= mid.scale; }
          out[at] = { ...e, at: enter.at, duration: e.duration - gone, frames, original: null };
        }
      }
    }
    if (Math.max(Math.abs(hold.x), Math.abs(hold.y)) * 960 < 0.05 && Math.abs(hold.angle) < 0.01 && Math.abs(hold.scale - 1) < 1e-4) continue;
    const at = out.indexOf(enter);
    const travels = ["fly", "rise", "sink", "float"].includes(enter.effect) && !hold.angle && hold.scale === 1;
    const pose = { x: 0, y: 0, angle: hold.angle, scale: hold.scale, opacity: 1 };
    out.splice(at, 1, { ...enter, hold }, ...(travels ? [] : [{ ...PLAIN, id: enter.id, layer, group: enter.group, stage: enter.stage, at: enter.at,
      duration: 0.001, companion: true, base: enter.base, frames: [{ ...pose, t: 0 }, { ...pose, t: 1 }] }]));
  }
  return out;
}

// The effects of the shapes below the object of `event`.
export function carry(plan, event, result) {
  const top = plan.items[event.layer], track = top?.tracks.find((t) => t[event.kind] === event);
  if (!track) return [];
  const out = [], f = track.f, { w, h } = plan.page;
  for (const [layer, item] of plan.items.entries()) {
    if (item.layer.virtual || !below(item, top)) continue;
    // 0 is no parent in the Python code.
    const e = { ...result, layer, carried: event.layer + 1, marks: null, quiet: false, faded: faded(plan, item, event) };
    const arm = lever(plan, item, top, event);
    const far = Math.hypot(...arm) > 0.5;
    e.base = { ...result.base, x: (result.base.x * top.layer.w) / item.layer.w, y: (result.base.y * top.layer.h) / item.layer.h };
    if (event.kind !== "action") {
      if (result.table) Object.assign(e, appearance(plan, top, f, event, { layer: item.layer, arm }));
      else if (["fly", "zoom", "faded-zoom"].includes(result.effect)) {
        e.frame = { x: top.layer.x, y: top.layer.y, w: top.layer.w, h: top.layer.h, arm };
      } else if (!WHOLE.includes(result.effect)) plan.warnings.push(event.id + " の " + result.effect + " は子ごとに再生");
      out.push(e);
      continue;
    }
    const k = f.emphasis;
    if (SWAYS.includes(k)) e.sway = sway(top, f, { layer: item.layer, arm });
    else e.sway = null;
    if (![...SIZES, "transparency"].includes(k)) e.emphasis = "none";
    const turns = SIZES.includes(k) || f.home || f.orient || f.pivot || f.frames?.some((p) => p.angle || p.scale !== 1);
    if (turns && far) {
      e.emphasis = result.frames ? result.emphasis : k;
      e.ease = f.ease;
      sampleMotion(plan, top, track, e, arm);
      // The way in `result` points right already.
      tilt(plan, top, event, e);
      e.original = { ...written(e.frames, w, h), finish: result.finish };
    }
    if (e.points || e.frames || e.sway || e.veil || e.tones || e.emphasis !== "none" || ["hide", "next-hide", "dim"].includes(e.finish)) out.push(e);
  }
  return out;
}

// A child shows up when it and all its parents have. PowerPoint would show
// it at the first of these entrances.
export function entrances(plan, events) {
  const last = new Map(), drop = new Set();
  for (const e of events) {
    if (e.kind !== "enter" || e.trigger || !plan.items[e.layer].parent) continue;
    const old = last.get(e.layer), key = (x) => (x.group ?? 0) * 1e6 + x.at;
    // A second entrance of the same object after an exit is another matter.
    if (!old) last.set(e.layer, e);
    else if (old.carried === e.carried) continue;
    else if (key(e) > key(old) || (key(e) === key(old) && old.carried)) { drop.add(old); last.set(e.layer, e); }
    else drop.add(e);
  }
  return events.filter((e) => !drop.has(e));
}
