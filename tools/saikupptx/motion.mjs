// Build one synchronized series for the properties Office cannot express
// with a single native clock. Keep ordinary paths editable as one path.
import { eventOrigin, poseOf } from "../../viewer/animation.mjs";

const mix = (a, b, t) => a + (b - a) * t;

// Match the player's scalar timing for rotation and scale. Position, including
// pivot compensation and moving targets, comes directly from the player.
export function progress(t, kind) {
  if (t <= 0 || t >= 1) return Math.max(0, Math.min(1, t));
  if (Array.isArray(kind)) {
    const [x1, y1, x2, y2] = kind;
    const cubic = (a, b, s) => 3 * s * (1 - s) * ((1 - s) * a + s * b) + s ** 3;
    let lo = 0, hi = 1;
    for (let i = 0; i < 22; ++i) {
      const s = (lo + hi) / 2;
      if (cubic(x1, x2, s) < t) lo = s;
      else hi = s;
    }
    return cubic(y1, y2, (lo + hi) / 2);
  }
  if (kind === "in") return t ** 3;
  if (kind === "out") return 1 - (1 - t) ** 3;
  if (kind === "spring") return 1 - Math.cos(t * 10) * Math.exp(-6 * t);
  return kind === "linear" ? t : t * t * (3 - 2 * t);
}

function transform(f, t) {
  let angle = 0, scale = 1, opacity = 1;
  if (f.frames) {
    const at = t * f.frames.at(-1).t;
    let i = 1;
    while (i < f.frames.length - 1 && f.frames[i].t < at) ++i;
    const a = f.frames[i - 1], b = f.frames[i];
    const v = progress((at - a.t) / (b.t - a.t), f.ease);
    angle = mix(a.angle, b.angle, v);
    scale = mix(a.scale, b.scale, v);
    opacity = mix(a.opacity, b.opacity, v);
  }
  const u = progress(t, f.ease);
  if (f.emphasis === "spin") angle += f.angle * u;
  if (f.emphasis === "grow") scale *= mix(1, f.scale, u);
  if (f.emphasis === "shrink") scale *= mix(1, 1 / f.scale, u);
  if (f.emphasis === "pulse" || f.emphasis === "grow-shrink")
    scale *= mix(1, f.emphasis === "pulse" ? 1.14 : f.scale, Math.sin(Math.PI * u));
  return { angle, scale, opacity };
}

// Poses at the cuts, and as many between them as straight lines need. Use
// shared integral millisecond boundaries. Quarter points catch symmetric
// eases whose midpoint lies exactly on the chord.
export function poses(sample, cuts, { w, h }) {
  const frames = [sample(0)];
  function segment(a, b, depth) {
    if (depth && b.t - a.t > 1) {
      for (const v of [0.5, 0.25, 0.75]) {
        const p = sample(Math.round(mix(a.t, b.t, v)));
        const err = (k) => Math.abs(p[k] - mix(a[k], b[k], (p.t - a.t) / (b.t - a.t)));
        if (960 * Math.hypot(err("x"), err("y") * h / w) > 0.3 || err("angle") > 0.15 || err("scale") > 0.001) {
          const mid = v === 0.5 ? p : sample(Math.round((a.t + b.t) / 2));
          segment(a, mid, depth - 1);
          segment(mid, b, depth - 1);
          return;
        }
      }
    }
    frames.push(b);
  }
  const depth = Math.max(0, Math.floor(Math.log2(512 / cuts.size)));
  for (const end of [...cuts].sort((a, b) => a - b))
    if (end) segment(frames.at(-1), sample(end), depth);
  // The shorter way round between neighbours.
  for (const [i, p] of frames.entries()) if (i) p.angle -= 360 * Math.round((p.angle - frames[i - 1].angle) / 360);
  return frames;
}

// `rider` is a point that hangs on the object, in pixels from its center. Its
// way comes out instead of that of the center.
export function sampleMotion(plan, item, track, event, rider) {
  const f = track.f;
  const complexEase = !["smooth", "linear"].includes(f.ease);
  const transforms = ["spin", "grow", "shrink", "pulse", "grow-shrink"];
  const prior = item.tracks.slice(0, item.tracks.indexOf(track)).filter(({ action }) => action);
  const reset = f.home && prior.some(({ f }) => f.frames || transforms.includes(f.emphasis));
  const animated = f.frames || f.home || f.path !== "none" || transforms.includes(f.emphasis);
  // On PowerPoint 16.118 the position along a paced path follows distance
  // in slide fractions. Its smooth start/end also differs from smoothstep.
  // Preserve explicitly editable routes, destination anchors and home
  // paths. Free moves use the player's own clock in both axes.
  const free = !f.home && !f.to && f.path !== "none" && f.path !== "custom";
  const parametric = !["none", "line", "custom"].includes(f.path)
    && !(f.to && f.path === "arc" && f.ease === "smooth");
  const smoothMove = free && f.ease === "smooth";
  if (!animated || !(rider || complexEase || parametric || smoothMove || f.frames || f.pivot || f.follow || f.orient || reset)) return;
  const ms = Math.max(1, Math.round(event.duration * 1000));
  const { w, h } = plan.page;
  const l = item.layer;
  // Sample the forward leg once. Repeat, reversal and removal belong to the
  // parent cTn. Exclude later cues even at a shared endpoint.
  const action = { ...event, group: event.group ?? 0, trigger: null, duration: ms / 1000 };
  const current = { ...track, action, f: { ...f, repeat: 1, reverse: false, finish: null } };
  const tracks = prior.map((p) => {
    if (!event.trigger || p.action.trigger !== event.trigger) return p;
    return { ...p, action: { ...p.action, trigger: null, group: p.action.stage < event.stage ? -1 : 0 } };
  });
  const view = { page: plan.page, items: [{ ...item, tracks: [...tracks, current] }] };
  let angle = 0, scale = 1;
  const heading = (time) => (poseOf(plan.page, view.items[0], action.group, time, new Map()).rotation * 180) / Math.PI;
  const before = f.orient ? heading(event.at - 1e-6) : 0;
  if (reset) {
    for (const p of tracks) {
      const a = p.action;
      if (a.trigger || a.group > action.group || (a.group === action.group && a.at + a.duration > event.at)
          || p.f.finish === "reset" || p.f.reverse) continue;
      if (p.f.home) { angle = 0; scale = 1; }
      const end = transform(p.f, 1);
      angle += end.angle;
      scale *= end.scale;
    }
  }
  const sample = (time) => {
    const t = time / ms;
    let [x, y] = eventOrigin(view, { layer: 0, group: action.group, at: event.at + time / 1000 });
    if (rider) {
      const { rotation, sx, sy } = poseOf(plan.page, view.items[0], action.group, event.at + time / 1000, new Map());
      const c = Math.cos(rotation), s = Math.sin(rotation), u = rider[0] * sx, v = rider[1] * sy;
      [x, y] = [x + u * c - v * s - rider[0], y + u * s + v * c - rider[1]];
    }
    const pose = transform(f, t);
    if (f.orient) pose.angle = heading(event.at + time / 1000) - before;
    if (reset) {
      const u = progress(t, f.ease);
      pose.angle -= angle * u;
      if (scale > 0) pose.scale *= mix(1, 1 / scale, u);
    }
    return { t: time, x: (x - l.x - l.w / 2) / w, y: (y - l.y - l.h / 2) / h, ...pose };
  };

  const cuts = new Set([ms]);
  for (const p of f.frames || []) cuts.add(Math.round(ms * p.t / f.frames.at(-1).t));
  if (f.frames && cuts.size < f.frames.length)
    plan.warnings.push(event.id + " の同じミリ秒に重なるキーフレームを統合");
  if (rider || (f.path !== "none" && f.path !== "line"))
    for (let i = 1; i < 16; i++) cuts.add(Math.round(ms * i / 16));
  event.frames = poses(sample, cuts, plan.page);
  event.ease = "linear";
  if (transforms.includes(f.emphasis)) event.emphasis = "none";
}
