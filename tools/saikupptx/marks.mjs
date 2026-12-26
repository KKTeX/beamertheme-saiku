// What an effect paints around its object, and motion no native preset has.
// The player's own drawing code runs against a recording context, so the
// geometry in PowerPoint is the geometry of the player. All lengths are
// pixels from the center of the object.
import { applyEntrance, emphasize, offset, poseOf, rand } from "../../viewer/animation.mjs";
import { progress } from "./motion.mjs";

const mix = (a, b, t) => a + (b - a) * t;
const clamp = (x) => Math.max(0, Math.min(1, x));
const round = (v, n = 4) => +v.toFixed(n);

class Recorder {
  constructor() {
    Object.assign(this, { stack: [], items: [], path: [], m: [1, 0, 0, 1, 0, 0], globalAlpha: 1, lineWidth: 1 });
  }
  save() {
    const { m, globalAlpha, lineWidth, strokeStyle, fillStyle } = this;
    this.stack.push({ m, globalAlpha, lineWidth, strokeStyle, fillStyle });
  }
  restore() { Object.assign(this, this.stack.pop()); }
  transform(a, b, c, d, e, f) {
    const [p, q, r, s, t, u] = this.m;
    this.m = [p * a + r * b, q * a + s * b, p * c + r * d, q * c + s * d, p * e + r * f + t, q * e + s * f + u];
  }
  translate(x, y) { this.transform(1, 0, 0, 1, x, y); }
  scale(x, y) { this.transform(x, 0, 0, y, 0, 0); }
  rotate(a) { this.transform(Math.cos(a), Math.sin(a), -Math.sin(a), Math.cos(a), 0, 0); }
  at(x, y) {
    const [a, b, c, d, e, f] = this.m;
    return [a * x + c * y + e, b * x + d * y + f];
  }
  beginPath() { this.path = []; }
  moveTo(x, y) { this.path.push(["M", ...this.at(x, y)]); }
  lineTo(x, y) { this.path.push([this.path.length ? "L" : "M", ...this.at(x, y)]); }
  rect() {}
  arc() {}
  clip() {}
  drawImage() {}
  fillRect(x, y, w, h) {
    this.items.push({ rect: [x, y, x + w, y + h], fill: this.fillStyle, alpha: this.globalAlpha });
  }
  stroke() {
    this.items.push({ path: this.path, line: this.strokeStyle, width: this.lineWidth, alpha: this.globalAlpha });
  }
}

const eased = (f) => (t) => progress(t, f.ease);
// First moment at which an eased clock reaches v, also with an overshoot.
function inverse(f) {
  const n = 2000, table = [0];
  for (let i = 1; i <= n; i++) table.push(Math.max(table[i - 1], progress(i / n, f.ease)));
  return (v) => {
    const i = table.findIndex((u) => u >= v - 1e-9);
    if (i <= 0) return i ? 1 : 0;
    return (i - 1 + (v - table[i - 1]) / (table[i] - table[i - 1])) / n;
  };
}

// Drop the points of a curve that a straight line already reaches.
function thin(rows, tolerance) {
  const far = (a, b, p) => {
    const u = b[0] === a[0] ? 0 : (p[0] - a[0]) / (b[0] - a[0]);
    return Math.abs(p[1] - mix(a[1], b[1], u));
  };
  const keep = (i, j) => {
    let k = 0, worst = tolerance;
    for (let n = i + 1; n < j; n++) if (far(rows[i], rows[j], rows[n]) > worst) worst = far(rows[i], rows[j], rows[(k = n)]);
    return k ? [...keep(i, k), ...keep(k, j)] : [rows[j]];
  };
  return [rows[0], ...keep(0, rows.length - 1)].map(([t, v]) => [round(t), round(v)]);
}
const curve = (fn, tolerance = 0.01, n = 120) =>
  thin(Array.from({ length: n + 1 }, (_, i) => [i / n, fn(i / n)]), tolerance);
const flat = (rows) => rows.every(([t, v]) => Math.abs(v - t) < 0.02);

// Office names three of the player's speed curves. The others become a
// time filter, a list of progress values for the native filter.
function clock(f, back = false) {
  const u = eased(f);
  if (!back && ["linear", "smooth", "in", "out"].includes(f.ease)) return { ease: f.ease };
  const rows = curve((t) => clamp(u(back ? 1 - Math.abs(2 * t - 1) : t)), 0.015, 240);
  return flat(rows) ? { ease: "linear" } : { ease: "linear", time: rows };
}

// ---- Curves ----------------------------------------------------------

const minus = (a, b) => [a[0] - b[0], a[1] - b[1]];
const dot = (a, b) => a[0] * b[0] + a[1] * b[1];
const unit = (a) => {
  const d = Math.hypot(...a) || 1;
  return [a[0] / d, a[1] / d];
};

// Fit few Bézier segments, so that "Edit Points" stays usable in PowerPoint.
export function fitPath(points, tolerance = 0.2) {
  const pts = points.filter((p, i) => !i || Math.hypot(...minus(p, points[i - 1])) > 1e-6);
  if (pts.length < 2) return [["M", ...points[0]], ["L", points[0][0] + 0.01, points[0][1]]];
  const corners = [0];
  for (let i = 1; i < pts.length - 1; i++)
    if (dot(unit(minus(pts[i], pts[i - 1])), unit(minus(pts[i + 1], pts[i]))) < 0.93) corners.push(i);
  corners.push(pts.length - 1);
  const out = [["M", ...pts[0]]];
  const tangent = (i, lo, hi) => unit(minus(pts[Math.min(hi, i + 1)], pts[Math.max(lo, i - 1)]));
  function segment(i, j, lo, hi) {
    const a = pts[i], b = pts[j];
    const chord = unit(minus(b, a));
    let worst = 0;
    for (let k = i + 1; k < j; k++) {
      const p = minus(pts[k], a);
      worst = Math.max(worst, Math.abs(p[0] * chord[1] - p[1] * chord[0]));
    }
    if (worst < tolerance / 4) return out.push(["L", ...b]);
    if (j - i > 1) {
      const s = tangent(i, lo, hi), e = tangent(j, lo, hi);
      const len = [0];
      for (let k = i + 1; k <= j; k++) len.push(len.at(-1) + Math.hypot(...minus(pts[k], pts[k - 1])));
      let t = len.map((v) => v / len.at(-1)), best;
      for (let pass = 0; pass < 6; pass++) {
        // Least squares for the lengths of both handles.
        let c00 = 0, c01 = 0, c11 = 0, x0 = 0, x1 = 0;
        for (let k = i; k <= j; k++) {
          const u = t[k - i], v = 1 - u;
          const p = [s[0] * 3 * u * v * v, s[1] * 3 * u * v * v], q = [-e[0] * 3 * u * u * v, -e[1] * 3 * u * u * v];
          const base = [0, 1].map((n) => a[n] * (v ** 3 + 3 * u * v * v) + b[n] * (u ** 3 + 3 * u * u * v));
          const d = minus(pts[k], base);
          c00 += dot(p, p); c01 += dot(p, q); c11 += dot(q, q); x0 += dot(d, p); x1 += dot(d, q);
        }
        const det = c00 * c11 - c01 * c01;
        let m = (x0 * c11 - x1 * c01) / det, n = (c00 * x1 - c01 * x0) / det;
        if (!(m > 0 && n > 0 && m < 3 * len.at(-1) && n < 3 * len.at(-1))) m = n = len.at(-1) / 3;
        const c = [a, [a[0] + s[0] * m, a[1] + s[1] * m], [b[0] - e[0] * n, b[1] - e[1] * n], b];
        const bez = (u, k) => (1 - u) ** 3 * c[0][k] + 3 * u * (1 - u) ** 2 * c[1][k] + 3 * u * u * (1 - u) * c[2][k] + u ** 3 * c[3][k];
        let error = 0;
        t = t.map((u, k) => {
          const p = [bez(u, 0), bez(u, 1)], d = minus(p, pts[i + k]);
          error = Math.max(error, Math.hypot(...d));
          const v = 1 - u;
          const der = [0, 1].map((n) => 3 * v * v * (c[1][n] - c[0][n]) + 6 * u * v * (c[2][n] - c[1][n]) + 3 * u * u * (c[3][n] - c[2][n]));
          return clamp(u - dot(d, der) / (dot(der, der) || 1));
        });
        if (!best || error < best.error) best = { error, c };
        if (error < tolerance) break;
      }
      if (best.error < tolerance) return out.push(["C", ...best.c[1], ...best.c[2], ...best.c[3]]);
      const mid = (i + j) >> 1;
      segment(i, mid, lo, hi);
      segment(mid, j, lo, hi);
      return;
    }
    out.push(["L", ...b]);
  }
  for (let n = 1; n < corners.length; n++) segment(corners[n - 1], corners[n], corners[n - 1], corners[n]);
  return out;
}

// Cut a stroke where the pen turns back, because a wipe has one direction.
// Every piece carries the wipe that follows the pen and its share of time.
const SIDES = [["left", 0, 1, 8], ["up", 1, 1, 1], ["right", 0, -1, 2], ["down", 1, -1, 4]];
export function strokes(rows, limit = 40) {
  for (let steep = 2.5; ; steep *= 2) {
    const out = [];
    let i = 0;
    while (i < rows.length - 1 && out.length <= limit) {
      let best;
      for (const [side, axis, sign, subtype] of SIDES) {
        let j = i;
        while (j < rows.length - 1) {
          const along = sign * (rows[j + 1][axis + 1] - rows[j][axis + 1]);
          const across = Math.abs(rows[j + 1][2 - axis] - rows[j][2 - axis]);
          if (along < -1e-9 || across > steep * along + 1e-9) break;
          j++;
        }
        if (!best || j > best.j) best = { j, side, axis, sign, subtype };
      }
      const { side, axis, sign, subtype } = best, j = Math.max(i + 1, best.j);
      const part = rows.slice(i, j + 1), from = part[0], to = part.at(-1);
      const span = to[0] - from[0], reach = sign * (to[axis + 1] - from[axis + 1]);
      const time = span > 0 && reach > 0
        ? thin(part.map((p) => [(p[0] - from[0]) / span, clamp((sign * (p[axis + 1] - from[axis + 1])) / reach)]), 0.02)
        : [[0, 0], [1, 1]];
      out.push({ side, subtype, at: from[0], span, time: flat(time) ? null : time, points: part.map((p) => [p[1], p[2]]) });
      i = j;
    }
    if (out.length <= limit || steep > 1e4) return out;
  }
}

// ---- Marks -----------------------------------------------------------

const ANNOTATIONS = {
  encircle: [21, 1, "wheel(1)"],
  brackets: [22, 1, "wipe(up)"],
  squiggle: [22, 8, "wipe(left)"],
  underline: [22, 8, "wipe(left)"],
  highlight: [22, 8, "wipe(left)"],
};
const RECOLOR = ["color", "color-pulse", "color-wave", "brush", "shimmer", "darken", "lighten", "desaturate", "contrast", "complement", "bold"];
const TEMPORARY = ["blast", "glow", "sonar", "crosshair", "sparkles", "echo", "magnify", "scan", "spotlight"];
export const hasMarks = (kind) => kind in ANNOTATIONS || RECOLOR.includes(kind) || TEMPORARY.includes(kind);

function annotation(l, f, reverse) {
  const pen = new Recorder();
  emphasize(pen, l, 1, { ...f, color: f.color }, () => {});
  const [id, subtype, name] = ANNOTATIONS[f.emphasis];
  return pen.items.map((item) => ({
    ...item,
    ...(item.path && item.path.length > 8 ? { path: fitPath(item.path.map((p) => p.slice(1))) } : {}),
    role: f.emphasis, preset: [id, subtype], keep: !reverse,
    cues: [{ do: "show" }, { do: "filter", way: "in", name, span: 1, ...clock(f, reverse) }],
  }));
}

const box = (w, h) => [-w / 2, -h / 2, w / 2, h / 2];
const opacity = (fn, at = 0, span = 1) => ({ do: "opacity", at, span, time: curve((t) => clamp(fn(t))) });

function temporary(page, l, f, pose) {
  const { w, h } = l, m = Math.min(w, h), color = f.color, k = f.emphasis;
  const when = inverse(f), u = eased(f), line = { line: color, width: Math.max(1, 0.035 * m), alpha: 1 };
  const between = (a, b) => ({ at: when(a), span: when(b) - when(a) });
  const show = { do: "show" }, pulse = (t) => Math.sin(Math.PI * clamp(u(t)));
  if (k === "sonar")
    return [0, 1, 2].map((i) => ({
      ...line, ellipse: box(w + 2 * m, h + 2 * m), ...between((0.3 * i) / 1.6, (1 + 0.3 * i) / 1.6), preset: [23, 0],
      cues: [show, { do: "scale", from: [w / (w + 2 * m), h / (h + 2 * m)], to: [1, 1], ease: "linear" },
        opacity((t) => Math.sin(Math.PI * t) * (1 - 0.35 * t))],
    }));
  if (k === "crosshair") {
    const d = 0.08 * m, end = when(5 / 6);
    return [[-1, -1], [1, -1], [1, 1], [-1, 1]].map(([a, b]) => {
      const x = a * (w / 2 + d), y = b * (h / 2 + d), arm = 0.24 * m;
      return { ...line, path: [["M", x - a * arm, y], ["L", x, y], ["L", x, y - b * arm]], preset: [2, 0],
        cues: [show, { do: "move", points: [[a * 0.8 * m, b * 0.8 * m], [0, 0]], span: 0.8, ease: "out" },
          { do: "filter", way: "out", name: "fade", at: end, span: 1 - end, ease: "linear" }] };
    });
  }
  if (k === "sparkles")
    return Array.from({ length: 9 }, (_, i) => {
      const lag = 0.6 * rand(i), a = (2 * Math.PI * i) / 9 + 0.3, r = m * (0.07 + 0.1 * rand(i + 12));
      const place = (t) => [(w / 2 + m * (0.15 + 0.34 * t)) * Math.cos(a), (h / 2 + m * (0.15 + 0.34 * t)) * Math.sin(a)];
      const [x, y] = place(1);
      const tips = [[0, -r], [r, 0], [0, r], [-r, 0], [0, -r]].map(([p, q]) => [x + p, y + q]);
      const third = (p) => [mix(p[0], x, 2 / 3), mix(p[1], y, 2 / 3)];
      return { fill: color, alpha: 1, ...between(lag / 1.6, (1 + lag) / 1.6), preset: [23, 0],
        path: [["M", ...tips[0]], ...tips.slice(1).map((p, n) => ["C", ...third(tips[n]), ...third(p), ...p]), ["Z"]],
        cues: [show, { do: "move", points: [place(0).map((v, n) => v - [x, y][n]), [0, 0]], ease: "linear" },
          { do: "scale", from: [0, 0], to: [1, 1], span: 0.5, ease: "out" },
          { do: "scale", from: [1, 1], to: [0, 0], at: 0.5, span: 0.5, ease: "in" }] };
    });
  if (k === "blast") {
    // The brighter copy grows with the object.
    const { rows: { w: x, h: y }, ease } = table(l, f, (pen, t) => emphasize(pen, l, t, f, () => {}));
    return [{ copy: { kind: k, color }, front: true, preset: [10, 0],
      cues: [show, { do: "table", rows: { w: x, h: y }, ease }, opacity(pulse)] }];
  }
  if (k === "glow")
    return [{ copy: { kind: "glow", color, radius: 0.3 * h }, preset: [10, 0], cues: [show, opacity(pulse)] }];
  if (k === "echo")
    return [3, 2, 1].map((i) => ({
      copy: { kind: "color", color, alpha: 0.22 * (4 - i) }, preset: [10, 0],
      cues: [show, { do: "move", points: [[0, 0], [-0.29 * i * m, -0.06 * i * m]], ...clock(f) }, opacity(pulse)],
    }));
  if (k === "magnify") {
    const r = 0.38 * m, y = -0.08 * h, d = r / Math.SQRT2, c = r * 0.5523, a = when(1 / 6), b = when(5 / 6);
    return [{ ...line, width: 1.4 * line.width, front: true, preset: [23, 0],
      path: [["M", r, y], ["C", r, y + c, c, y + r, 0, y + r], ["C", -c, y + r, -r, y + c, -r, y],
        ["C", -r, y - c, -c, y - r, 0, y - r], ["C", c, y - r, r, y - c, r, y], ["Z"],
        ["M", d, y + d], ["L", 1.7 * d, y + 1.7 * d]],
      cues: [show, { do: "move", points: [[-w / 2, 0], [w / 2, 0]], ...clock(f) },
        { do: "scale", from: [0, 0], to: [1, 1], span: a, ease: "linear" },
        { do: "scale", from: [1, 1], to: [0, 0], at: b, span: 1 - b, ease: "linear" }] }];
  }
  if (k === "scan") {
    const { at, span } = between(0.148, 0.852);
    return [{ rect: box(0.12 * w, h), fill: color, alpha: 0.55, front: true, at, span, preset: [2, 8],
      cues: [show, { do: "move", points: [[-0.44 * w, 0], [0.44 * w, 0]], ease: "linear" },
        { do: "filter", way: "in", name: "fade", span: 0.12, ease: "linear" },
        { do: "filter", way: "out", name: "fade", at: 0.88, span: 0.12, ease: "linear" }] }];
  }
  // The dark sheet leaves a window around the object.
  const x = l.x + w / 2, y = l.y + h / 2, pad = page.w * 0.014, r = 0.7 * pad;
  const a = w * pose.scale[0] / 2 + pad, b = h * pose.scale[1] / 2 + pad, c = r * 0.4477;
  const hole = [["M", -a + r, -b], ["C", -a + c, -b, -a, -b + c, -a, -b + r], ["L", -a, b - r], ["C", -a, b - c, -a + c, b, -a + r, b],
    ["L", a - r, b], ["C", a - c, b, a, b - c, a, b - r], ["L", a, -b + r], ["C", a, -b + c, a - c, -b, a - r, -b], ["Z"]];
  return [{ fill: "#030C14", alpha: 0.68, top: true, fixed: true, preset: [10, 0],
    path: [["M", -x, -y], ["L", page.w - x, -y], ["L", page.w - x, page.h - y], ["L", -x, page.h - y], ["Z"],
      ...hole.map(([op, ...v]) => [op, ...v.map((n, i) => n + (i % 2 ? pose.y : pose.x))])],
    cues: [show, opacity((t) => {
      const s = clamp(Math.min(u(t), 1 - u(t)) * 5);
      return s * s * (3 - 2 * s);
    })] }];
}

// PowerPoint ignores the color effects of a group. A recolored copy shows
// the same picture. A single shape changes its own colors (see marks.py).
function recolored(l, f, reverse) {
  const k = f.emphasis, when = inverse(f), u = eased(f);
  const part = { copy: { kind: k, color: f.color, alpha: 1 }, front: true, keep: !reverse, preset: [10, 0] };
  const show = { do: "show" };
  if (k === "color-pulse")
    return [{ ...part, keep: false, twice: true, cues: [show, opacity((t) => Math.sin(Math.PI * u(t)))] }];
  if (k === "color-wave" || k === "shimmer") {
    // A band runs over the object: its front lets the copy in, its end takes it away.
    const edge = (way, lag) => {
      const at = when(lag / 1.28), span = when((1 + lag) / 1.28) - at;
      return { do: "filter", way, name: "wipe(left)", at, span, ease: "linear",
        time: curve((t) => clamp(1.28 * u(at + t * span) - lag)) };
    };
    return [{ ...part, keep: false, twice: true, preset: [22, 8], cues: [show, edge("in", 0), edge("out", 0.28)] }];
  }
  if (k === "bold")
    return [{ ...part, preset: [1, 0], cues: [show,
      { do: "move", points: [[0, 0], [Math.max(1, 0.025 * l.h), 0]], ...clock(f, reverse) }] }];
  const name = k === "brush" ? "wipe(left)" : "fade";
  return [{ ...part, preset: k === "brush" ? [22, 8] : [10, 0],
    cues: [show, { do: "filter", way: "in", name, span: 1, ...clock(f, reverse) }] }];
}

function clocksFor(event, time) {
  const clocks = new Map(event.trigger ? [[event.trigger, time]] : []);
  clocks.stages = new Map(event.trigger ? [[event.trigger, event.stage ?? 1]] : []);
  clocks.valuesByName = new Map();
  return clocks;
}
export function poseAt(plan, item, event, time) {
  return poseOf(plan.page, item, event.group ?? 0, time, clocksFor(event, time));
}

function trace(plan, item, event, f, duration, reverse) {
  const legs = f.repeat * (reverse ? 2 : 1), l = item.layer;
  const time = event.at + (event.duration * (1 - 1e-9)) / (reverse ? legs : 1);
  const stroke = poseAt(plan, item, event, time).traces.at(-1);
  if (!stroke) return [];
  const at = (u) => {
    const [x, y] = offset(stroke.path, u);
    return [stroke.x + x * stroke.unit, stroke.y + y * stroke.unit];
  };
  // Even steps catch every curve. The corners of a route are exact.
  const cuts = new Set(Array.from({ length: 241 }, (_, i) => i / 240));
  if (stroke.path.path === "custom" && !stroke.path.smooth) {
    const route = [[0, 0], ...stroke.path.route];
    let total = 0;
    const sums = route.map((p, i) => (total += i ? Math.hypot(...minus(p, route[i - 1])) : 0));
    for (const s of sums) if (total) cuts.add(s / total);
  } else if (stroke.path.path === "line") {
    cuts.clear();
    for (let i = 0; i <= 16; i++) cuts.add(i / 16);
  }
  const when = inverse(f);
  const rows = [...cuts].sort((a, b) => a - b).map((u) => [when(u), ...at(u)]);
  const drawn = strokes(rows);
  if (drawn.length > 40) plan.warnings.push(event.id + " の軌跡は一度に表示");
  return drawn.map((p) => {
    const part = { role: "trace", still: true, path: fitPath(p.points), line: f.color, width: 2.4 * stroke.unit, alpha: 1,
      preset: [22, p.subtype] };
    const name = "wipe(" + p.side + ")";
    const inner = p.time || [[0, 0], [1, 1]];
    if (reverse) {
      // The pen takes the line back on the way home, in one filter.
      const span = 2 - 2 * p.at;
      const there = inner.map(([t, v]) => [(t * p.span) / span, v]);
      const back = inner.map(([t, v]) => [1 - (t * p.span) / span, v]).reverse();
      const time = [...there, ...back].map(([t, v]) => [round(t), round(v)]);
      return { ...part, cues: [{ do: "show", at: p.at / 2 },
        { do: "filter", way: "in", name, at: p.at / 2, span: span / 2, ease: "linear", time }] };
    }
    return { ...part, keep: true, once: true, at: p.at, span: p.span,
      cues: [{ do: "show" }, { do: "filter", way: "in", name, ease: "linear", time: p.time }] };
  });
}

// The marks of one cue. `leg` is the time one way takes, in seconds.
export function marks(plan, item, track, event, leg, reverse) {
  const f = track.f, l = item.layer, k = f.emphasis, out = [];
  const pose = placement(plan, item, event);
  if (f.trace && f.path !== "none") out.push(...trace(plan, item, event, f, leg, reverse));
  if (k in ANNOTATIONS) out.push(...annotation(l, f, reverse));
  else if (RECOLOR.includes(k)) out.push(...recolored(l, f, reverse));
  else if (TEMPORARY.includes(k)) out.push(...temporary(plan.page, l, f, pose).map((p) => ({ ...p, twice: true })));
  if (!out.length) return null;
  return {
    size: [l.w, l.h], pose, parent: ancestry(plan, item, event).slice(1).reduce(([x, y], p) => [x + p.x, y + p.y], [0, 0]),
    parts: out.map((p) => ({
      role: k, at: 0, span: 1, ...p,
      // Two passes of a passing effect look like the way there and back.
      leg: reverse && !p.twice ? 2 * leg : leg,
      cues: p.cues.map((c) => ({ at: 0, span: 1, ...c })),
    })),
  };
}

const ancestry = (plan, item, event) => {
  const chain = [];
  for (let p = item; p; p = p.parent) chain.push(poseAt(plan, p, event, event.at));
  return chain;
};

// Where the object is when a cue starts, with the groups around it.
export function placement(plan, item, event) {
  const pose = { x: 0, y: 0, angle: 0, scale: [1, 1], opacity: 1 };
  for (const p of ancestry(plan, item, event)) {
    pose.x += p.x;
    pose.y += p.y;
    pose.angle += (p.rotation * 180) / Math.PI;
    pose.scale = [pose.scale[0] * p.sx, pose.scale[1] * p.sy];
    pose.opacity *= p.opacity;
    for (const { f, t } of p.styles) if (f.emphasis === "transparency") pose.opacity *= 1 - 0.65 * t;
  }
  return pose;
}

// ---- Motion without a preset -----------------------------------------

const SWAY = {
  breathing: [6, 0], pendulum: [32, 0], wave: [34, 0], shake: [32, 0], teeter: [32, 0], swing: [32, 0], wobble: [32, 0],
  bounce: [34, 0], heartbeat: [6, 0], pop: [6, 0], blast: [14, 0], blink: [35, 0], flash: [26, 0], flicker: [35, 0],
};
const ARRIVE = {
  magnet: [23, 528], domino: [38, 0], elastic: [26, 0], stamp: [23, 32], bar: [17, 4], crawl: [7, 0], drift: [30, 0],
  glide: [54, 0], arc: [52, 0], "grow-turn": [31, 0], spin: [49, 0], spiral: [15, 0], "faded-swivel": [45, 0],
  swivel: [19, 10], flip: [56, 0], fold: [58, 0], unfold: [40, 0], bounce: [26, 0], drop: [38, 0], boomerang: [25, 0],
  swing: [26, 0], slingshot: [48, 0], "light-speed": [34, 0], whip: [41, 0], credits: [28, 0], compress: [50, 0],
  expand: [55, 0], stretch: [17, 10], contract: [23, 288], shimmer: [10, 0], flash: [11, 0],
};
export const sways = (kind) => kind in SWAY;

// Sample a transform of the player. The rows hold the shape of the effect
// and the clock its speed. Only an unusual speed goes into the rows.
// A rider is a shape that hangs on the object, with the way to its middle.
function table(l, f, draw, even = false, { layer = l, arm = [0, 0] } = {}) {
  const n = 240, rows = { x: [], y: [], w: [], h: [], r: [], k: [], o: [] };
  const u = eased(f), named = !even && ["linear", "smooth", "in", "out"].includes(f.ease);
  let last = 0;
  for (let i = 0; i <= n; i++) {
    const t = i / n, pen = new Recorder(), faded = new Recorder();
    draw(pen, named || even ? t : u(t));
    draw(faded, even ? t : u(t));
    const [a, b, c, d, e, f] = pen.m;
    // A mirror image is a negative width in both programs, not half a turn.
    const turned = Math.abs(b) > 1e-9 || (Math.abs(c) > 1e-9 && Math.abs(a) < 1e-9);
    let angle = turned ? Math.atan2(b, a) : 0;
    const sx = turned ? Math.hypot(a, b) : a;
    if (turned) {
      while (Math.abs(angle - last) > Math.PI) angle += angle > last ? -2 * Math.PI : 2 * Math.PI;
      last = angle;
    }
    const sy = Math.abs(sx) > 1e-9 ? (a * d - b * c) / sx : d;
    const shear = Math.abs(sx) > 1e-9 && Math.abs(sy) > 1e-9 ? (a * c + b * d) / (sx * sy) : 0;
    const [p, q] = arm, x = e + a * p + c * q - p, y = f + b * p + d * q - q;
    const row = { x: x / layer.w, y: y / layer.h, w: sx, h: sy, r: (angle * 180) / Math.PI, k: shear, o: clamp(faded.globalAlpha) };
    for (const key in rows) rows[key].push([t, row[key]]);
  }
  const size = Math.max(layer.w, layer.h);
  const slack = { x: 0.7 / layer.w, y: 0.7 / layer.h, w: 0.8 / size, h: 0.8 / size, r: 0.4, k: 0.01, o: 0.02 };
  const rest = { x: 0, y: 0, w: 1, h: 1, r: 0, k: 0, o: 1 };
  const out = {};
  for (const [key, list] of Object.entries(rows)) {
    const least = Math.max(slack[key], 0.002);
    if (list.some(([, v]) => Math.abs(v - rest[key]) > least)) out[key] = thin(list, least);
  }
  return { rows: out, ease: named ? f.ease : "linear" };
}

export function sway(item, f, rider) {
  return { preset: SWAY[f.emphasis], ...table(item.layer, f, (pen, u) => emphasize(pen, item.layer, u, f, () => {}), false, rider) };
}

// How an entrance or exit looks in PowerPoint: a table of positions, sizes
// and turns, a native filter, or both. Presets that timing.py knows stay.
const KNOWN = ["appear", "disappear", "fade", "fly", "zoom", "faded-zoom", "float", "rise", "sink"];
export function appearance(plan, item, f, event, rider) {
  const l = item.layer, exiting = event.kind === "exit";
  let kind = event.effect;
  if (kind === "random") kind = ["zoom", "fly", "wipe", "spin", "bounce"][Math.floor(rand(l.x + l.y) * 5)];
  if (KNOWN.includes(kind)) return { effect: kind };
  const shown = (v) => clamp(exiting ? 1 - v : v);
  if (kind === "accordion")
    // The folds open from the middle, as "Stretch" does.
    return { effect: kind, table: { preset: [17, 10], ...table(l, f, (pen, v) => pen.scale(shown(v), 1), false, rider) } };
  const filter = filterOf(kind, f.direction, exiting);
  if (kind === "peek") {
    // The object comes out from behind its own edge.
    const [, side] = filterOf("wipe", f.direction, exiting), name = filterOf("wipe", f.direction, !exiting)[2];
    const upright = !/left|right/.test(f.direction);
    const sign = /left|up/.test(f.direction) ? 1 : -1;
    const slide = (pen, v) => pen.translate(...[l.w, l.h].map((s, i) => (i === +upright ? sign * s * (1 - shown(v)) : 0)));
    return { effect: kind, table: { preset: [12, side], filter: name, ...table(l, f, slide, false, rider), ...clock(f) } };
  }
  if (!(kind in ARRIVE)) return { effect: kind, filter };
  const even = ["bounce", "drop", "crawl", "credits"].includes(kind);
  return { effect: kind, table: { preset: ARRIVE[kind], ...table(l, f, (pen, v) => {
    if (kind === "fold" || kind === "unfold") {
      // Office leans a picture sideways only.
      const lean = pen.transform.bind(pen);
      pen.transform = (a, b, c, d, x, y) => lean(a, 0, c, d, x, y);
    }
    applyEntrance(pen, kind, shown(v), l, plan.page, f.direction, exiting);
  }, even, rider) } };
}

// The nearest native filter: preset, subtype and filter name as PowerPoint
// writes them. A growing shape shrinks to its middle again on the way out.
export function filterOf(kind, direction, exiting) {
  const dy = direction.includes("down") ? 1 : direction.includes("up") ? -1 : 0;
  const dx = direction.includes("right") ? 1 : direction.includes("left") ? -1 : 0;
  const upright = dx === 0, back = dx < 0 || (upright && dy < 0);
  const middle = (preset, name) => [preset, exiting ? 16 : 32, name + (exiting ? "(in)" : "(out)")];
  const wipe = (side) => [22, { up: 1, right: 2, down: 4, left: 8 }[side], "wipe(" + side + ")"];
  // The visible part always hangs on the side where the entrance starts.
  const start = upright ? (back ? "down" : "up") : back ? "right" : "left";
  const other = { up: "down", down: "up", left: "right", right: "left" };
  switch (kind) {
    case "ink": case "iris": case "rings": case "circle": case "shape": return middle(6, "circle");
    case "diamond": return middle(8, "diamond");
    case "plus": return middle(13, "plus");
    case "box": return middle(4, "box");
    case "split": case "zipper": {
      // A zipper closes from both sides, a split opens from the middle.
      const inward = (kind === "zipper") !== exiting;
      return [16, (inward ? 16 : 32) + (upright ? 10 : 5), "barn(" + (inward ? "in" : "out") + (upright ? "Horizontal)" : "Vertical)")];
    }
    case "spiral-wipe": case "origami": return [21, 1, "wheel(1)"];
    case "wheel": return [21, 4, "wheel(4)"];
    case "pinwheel": return [21, 8, "wheel(8)"];
    case "wedge": return [20, 0, "wedge"];
    case "blinds": return upright ? [3, 10, "blinds(horizontal)"] : [3, 5, "blinds(vertical)"];
    case "bars": return upright ? [14, 5, "randombar(vertical)"] : [14, 10, "randombar(horizontal)"];
    case "checkerboard": return [5, 10, "checkerboard(across)"];
    case "strips": {
      const down = !upright || !back, right = upright || !back;
      return [18, (down ? 4 : 1) + (right ? 2 : 8), "strips(" + (down ? "down" : "up") + (right ? "Right)" : "Left)")];
    }
    case "brushstroke": case "draw": case "wipe": return wipe(exiting ? other[start] : start);
    case "typewriter": case "burn": return wipe(exiting ? "right" : "left");
    case "dissolve": case "confetti": case "sand": case "halftone": case "pixelate": case "glitch": case "scramble":
      return [9, 0, "dissolve"];
    default: return [10, 0, "fade"];
  }
}
// Where the likeness ends. The report names only these.
export const ROUGH = new Set(["rings", "zipper", "confetti", "sand", "halftone", "pixelate", "glitch", "scramble",
  "chromatic", "liquid", "smoke", "burn", "origami"]);
