// Shared by the offline player and the TeX64 slide editor. Editing changes
// a page's timing overrides, never the PDF pixels or the author's macros.
const editorStart = (n) => "% saiku begin page " + n;
const editorEnd = (n) => "% saiku end page " + n;
export function editBlock(n, edits) {
  if (!Number.isInteger(n) || n < 1) throw Error("Invalid page");
  const lines = [editorStart(n)];
  for (const [key, values] of Object.entries(edits)) {
    if (!/^[lcf]\d+\.(enter|action|exit|focus)$/.test(key)) throw Error("Invalid event");
    const fields = [];
    for (let [k, v] of Object.entries(values)) {
      if (v == null) continue;
      if (k === "route") v = v.map((pair) => pair.join("/")).join(",");
      if (!/^[a-z]+$/i.test(k) || !/^[a-z0-9@:.,/-]+$/i.test(v.toString().replaceAll("_", "a")))
        throw Error("Invalid setting " + k);
      fields.push(k + "=" + (k === "route" || Array.isArray(v) ? "{" + v + "}" : v));
    }
    if (fields.length) lines.push("\\saikuEdit{" + n + "}{" + key + "}{" + fields.join(",") + "}");
  }
  lines.push(editorEnd(n));
  return lines.length === 2 ? "" : lines.join("\n") + "\n";
}

// Return a minimal replacement so TeX64 can verify the source revision and
// apply it as one undoable edit. Use full lines and keep CRLF where present.
export function motionSourceEdit(text, n, edits) {
  const nl = text.includes("\r\n") ? "\r\n" : "\n",
    lines = text.split(/\r?\n/);
  let lo = lines.indexOf(editorStart(n)),
    hi = lines.indexOf(editorEnd(n));
  if (lo === -1 && hi === -1) {
    lo = hi = lines.findIndex((s) => /^\s*\\begin\s*\{document\}/.test(s));
    if (lo < 0) throw Error("原稿に \\begin{document} が見つかりません。");
  } else if (
    lo < 0 ||
    hi <= lo ||
    lines.lastIndexOf(editorStart(n)) !== lo ||
    lines.lastIndexOf(editorEnd(n)) !== hi ||
    lines.slice(lo + 1, hi).some((s) => !s.startsWith("\\saikuEdit{" + n + "}{"))
  ) {
    throw Error("編集範囲に別の記述があります。TeX をコピーして確認してください。");
  } else hi++;
  const start = { line: lo + 1, column: 1 },
    end = { line: hi + 1, column: 1 };
  const prefix = lines
    .slice(0, lo)
    .map((s) => s + nl)
    .join("");
  const baseValue = lines
    .slice(lo, hi)
    .map((s) => s + nl)
    .join("");
  const replacement = editBlock(n, edits).replaceAll("\n", nl);
  return { start, end, baseValue, replacement, text: prefix + replacement + lines.slice(hi).join(nl) };
}

export function motionSourceLine(text, event, range) {
  if (!text || !event) return null;
  const lines = text.split(/\r?\n/);
  let low = range?.fromLine,
    high = range?.toLine || event.sourceLine;
  if (!high || high > lines.length) return null;
  if (!low) {
    low = high;
    while (low > 1 && !/\\begin\s*\{frame\}/.test(lines[low - 1])) low--;
  }
  const cue = event.key.startsWith("c");
  const named = event.id.replace(/\.\d+$/, "");
  const candidates = [],
    matches = [];
  for (let i = low; i <= high; i++) {
    const line = lines[i - 1].split(/(?<!\\)%/)[0];
    if (
      !(
        cue
          ? /\\saiku(play|camera|var)\b/
          : /\\saiku(animate|animatetext|object|morph|count|math|chart|serieschart|obj|model|group|textmorph|paragraph)\b|saiku (fx|draw|bar|scan)|\\begin\{(saikuanimation|saikusteps|saikutableanim|codeblock|terminal)\}/
      ).test(line)
    )
      continue;
    candidates.push(i);
    if (
      line.includes("{" + event.id + "}") ||
      line.includes("id=" + event.id) ||
      line.includes("id=" + named) ||
      line.includes("id={" + named + "}")
    )
      matches.push(i);
  }
  const index = parseInt(event.key.slice(1), 10) - 1;
  return matches.length === 1 ? matches[0] : candidates[index] || matches[0] || low;
}

const editorTemplate = `
<style>
:host{color-scheme:light}
*{box-sizing:border-box}
dialog{border:0;padding:0;max-width:none;max-height:none;width:min(1240px,97vw);height:min(900px,96dvh);border-radius:14px;color:#153834;background:#f4f7f6;font:14px system-ui,sans-serif;box-shadow:0 15px 55px #06272130}
dialog::backdrop{background:#071c1bb0}
main{height:100%;display:grid;grid-template-rows:auto minmax(0,1.6fr) minmax(145px,1fr) auto;gap:10px;padding:16px}
header,footer,.line,.tools{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
header,footer{justify-content:space-between}
strong{font-size:18px;letter-spacing:-.5px}
section{display:grid;grid-template-columns:minmax(0,1fr) 302px;min-height:0;gap:14px}
#stage{min-height:0;display:flex;align-items:center;justify-content:center;background:#e1ebe8;border-radius:9px;overflow:hidden}
canvas{display:block;max-width:100%;max-height:100%;height:auto;width:auto;cursor:crosshair;touch-action:none;background:white}
aside,#rows{overflow:auto;background:white;border:1px solid #d1ded9;border-radius:9px;padding:12px}
aside{display:flex;flex-direction:column;gap:11px}
button,input,select,textarea,.load{border:1px solid #bdcfca;border-radius:6px;font:inherit;color:inherit;background:white;padding:6px 9px;min-width:0}
button,.load{cursor:pointer;white-space:nowrap}
button:hover,button.active,.load:hover{border-color:#007a65;background:#ebf7f4}
button:disabled{opacity:.42;cursor:default}
.primary{background:#006b59;color:white;border-color:#006b59}
.primary:hover{background:#005648}
label{display:flex;align-items:center;gap:5px}
#props{display:grid;grid-template-columns:1fr 1fr;gap:9px}
#props label{display:grid;font-size:12px;color:#3f605a}
#props input,#props select{width:100%;font-size:14px;color:#123c35}
#after-label{grid-column:1/-1}
#title{font-weight:650;overflow-wrap:anywhere}
#summary,#message,.hint{font-size:12px;line-height:1.5;color:#516b64}
#message{color:#99401d;max-width:50ch}
#rows{padding:0 10px 10px}
#rows .legend,.row{display:grid;grid-template-columns:minmax(160px,24%) 1fr 85px;gap:10px;align-items:center}
.legend{position:sticky;top:0;background:white;z-index:2;padding:9px 6px;border-bottom:1px solid #cddbd6;font-size:12px;color:#48685d}
.row{padding:6px;border-bottom:1px solid #e6eeeb;border-radius:4px;cursor:pointer}
.row.selected{background:#dcf1ea}
.row.drop{border-top:3px solid #006b59}
.row button{display:block;text-overflow:ellipsis;overflow:hidden;width:100%;padding:4px 0;background:transparent;border:0;text-align:left;cursor:grab}
.row small{font-variant-numeric:tabular-nums;text-align:right}
.track{background:repeating-linear-gradient(to right,#d6e1dd 0 1px,transparent 1px 10%);height:26px;position:relative}
.bar{position:absolute;top:2px;height:22px;min-width:14px;background:#579b8d;border-radius:5px;cursor:move;touch-action:none}
.selected .bar{background:#007661}
.bar i{position:absolute;right:0;top:0;bottom:0;border-left:2px solid #ffffff90;width:10px;cursor:ew-resize}
#source-box{position:absolute;inset:64px 18px 60px;background:#f5f8f7;border:1px solid #c6d9d0;padding:14px;z-index:5;border-radius:8px;overflow:auto}
textarea{width:100%;height:38%;margin:10px 0;font:13px/1.5 monospace;white-space:pre;tab-size:2}
[hidden]{display:none!important}
@media(max-width:750px){main{padding:8px;grid-template-rows:auto minmax(240px,1fr) minmax(140px,.65fr) auto;overflow:auto}
section{grid-template-columns:1fr;grid-template-rows:minmax(125px,1fr) minmax(110px,1fr);gap:6px}
#rows .legend,.row{grid-template-columns:125px 1fr 50px;gap:4px;font-size:12px}
button,input,select,.load{font-size:12px;padding:5px 6px}
#props{grid-template-columns:repeat(3,1fr)}#after-label{grid-column:span 2}
aside{padding:6px;gap:6px}strong{font-size:15px}}
</style>
<dialog><main>
<header><strong id="heading"></strong><div class="tools">
<button id="undo">元に戻す</button><button id="redo">やり直す</button>
<button id="play">段階を再生</button><button id="solo">選択だけ再生</button>
<button id="close">閉じる</button></div></header>
<section>
<div id="stage"><canvas aria-label="図形を選択、経路を編集"></canvas></div>
<aside>
<div id="title"></div>
<div id="summary"></div>
<div id="props">
<label>開始段階<input id="group" type="number" min="0" step="1"></label>
<label>開始・遅延（秒）<input id="at" type="number" min="0" max="3600" step=".05"></label>
<label>長さ（秒）<input id="duration" type="number" min="0" max="3600" step=".05"></label>
<label>速度曲線<select id="ease"><option>smooth</option><option>linear</option><option>in</option><option>out</option><option>spring</option></select></label>
<label id="after-label">次の効果の終了を待つ<select id="after"></select></label>
</div>
<div class="tools"><button id="earlier">↑ 前へ</button><button id="later">↓ 後へ</button>
<button id="reset">指定を戻す</button></div>
<div class="tools"><button id="copy">効果をコピー</button><button id="paste" disabled>貼り付け</button></div>
<div class="tools"><button id="route">経路を編集</button><button id="source">原稿を見る</button></div>
<div id="path-controls" hidden>
<div class="line"><label><input type="checkbox" id="smooth">曲線</label><label><input type="checkbox" id="orient">向き</label><label><input type="checkbox" id="trace">軌跡</label></div>
<button id="remove">末尾の点を削除</button>
<div class="hint">図の上でクリックして点を追加。丸をドラッグして曲線を調整します。</div>
</div>
<div class="hint">行をドラッグして順序を変更。バーを動かすと開始時刻、右端で長さを調整。Shift ＋ クリックで複数選択。</div>
</aside></section>
<div id="rows"></div>
<footer><span id="message" role="status"></span><div class="tools">
<button id="tex">TeX と差分</button><button class="primary" id="apply">再生に反映</button></div></footer>
<div id="source-box" hidden>
<div class="line"><strong>TeX 原稿</strong><label class="load">原稿を開く<input type="file" accept=".tex" id="file" hidden></label>
<button id="goto">該当行へ</button><button id="download">変更済み原稿を保存</button><button id="snippet">指定をコピー</button>
<button id="dismiss">編集に戻る</button></div>
<textarea id="text" readonly placeholder="元の .tex ファイルを開くと、対応する行を表示できます。"></textarea>
<div class="hint">このページの設定をプリアンブルに挿入、または以前の編集範囲を置換します。</div>
<textarea id="block" readonly></textarea>
<div id="source-status" role="status"></div>
</div>
</main></dialog>`;

export function openMotionEditor({
  animation,
  page,
  previous,
  number,
  source = "",
  range,
  apply,
  goto,
  close,
}) {
  const host = document.createElement("div");
  host.id = "saiku-editor";
  const root = host.attachShadow({ mode: "open" });
  root.innerHTML = editorTemplate;
  document.body.append(host);
  const $ = (id) => root.getElementById(id),
    dialog = root.querySelector("dialog");
  const canvas = root.querySelector("canvas"),
    ctx = canvas.getContext("2d");
  canvas.width = page.w;
  canvas.height = page.h;
  const undo = [],
    redo = [],
    chosen = new Set();
  const round = (n) => Math.round(n * 1000) / 1000;
  const limit = (n, max = 3600) => round(Math.max(0, Math.min(n, max)));
  let edits = structuredClone(page.edits || {}),
    plan,
    current,
    clipboard,
    job,
    route = null,
    origin,
    drag;
  const trackOf = (e) =>
    [
      ...(plan.items[e?.layer]?.tracks || []),
      ...[...plan.cameras, ...plan.variables].flatMap((c) => c.tracks),
    ].find((track) => track[e?.kind] === e);
  const stageOf = (e) =>
    e.trigger ? "▶ " + e.trigger + " · " + e.stage : e.group ? "クリック " + e.group : "ページ表示";
  const selected = () => plan.events.filter((e) => chosen.has(e.key));
  const label = (e) => e.id + " ・ " + e.effect;
  const stop = () => {
    cancelAnimationFrame(job);
    job = null;
  };
  const position = (ev) => {
    const box = canvas.getBoundingClientRect();
    return [
      ((ev.clientX - box.left) * canvas.width) / box.width,
      ((ev.clientY - box.top) * canvas.height) / box.height,
    ];
  };
  function startEdit() {
    undo.push(structuredClone(edits));
    if (undo.length > 80) undo.shift();
    redo.length = 0;
  }
  function set(e, changes) {
    const value = (edits[e.key] ??= {});
    if (/^[\w.@:-]+$/.test(e.id)) value.target = e.id;
    for (const [key, v] of Object.entries(changes)) {
      if (v == null) delete value[key];
      else value[key] = v;
    }
  }
  function change(changes) {
    startEdit();
    for (const e of selected()) set(e, typeof changes === "function" ? changes(e) : changes);
    refresh();
  }
  function select(e, add = false) {
    if (!e) return;
    if (!add) chosen.clear();
    if (add && chosen.has(e.key) && chosen.size > 1) chosen.delete(e.key);
    else chosen.add(e.key);
    route = null;
    refresh();
    root.querySelector(".selected")?.scrollIntoView({ block: "nearest" });
  }
  function reorder(a, b) {
    if (!a || !b || a === b || a.trigger !== b.trigger) return;
    const rows = plan.events.filter((e) => e.trigger === a.trigger);
    const from = rows.indexOf(a),
      to = rows.indexOf(b);
    const slots = rows.map((e) => ({ group: e.group, stage: e.stage, at: e.at }));
    rows.splice(from, 1);
    rows.splice(to, 0, a);
    startEdit();
    rows.forEach((e, i) => set(e, { ...slots[i], rank: i + 1, after: null }));
    select(a);
  }
  function boxFor(e) {
    const layer = page.layers[e.layer];
    return layer && { x: layer.x, y: layer.y, w: layer.w, h: layer.h };
  }
  function draw() {
    stop();
    const unit = page.w / (trackOf(current)?.f.units || 960);
    ctx.save();
    ctx.fillStyle = "#fff";
    ctx.fillRect(0, 0, page.w, page.h);
    for (const l of page.layers) if (!l.virtual) ctx.drawImage(l.image, l.x, l.y);
    const ratio = canvas.width / Math.max(1, canvas.getBoundingClientRect().width);
    ctx.lineWidth = 2 * ratio;
    for (const e of selected()) {
      const b = boxFor(e);
      if (!b) continue;
      ctx.strokeStyle = "#008675";
      ctx.strokeRect(b.x - 3 * ratio, b.y - 3 * ratio, b.w + 6 * ratio, b.h + 6 * ratio);
    }
    if (route && current) {
      const b = boxFor(current);
      origin = [b.x + b.w / 2, b.y + b.h / 2];
      // Use the actual pose at the start of a later move.
      if (animation.eventOrigin) origin = animation.eventOrigin(plan, current) || origin;
      ctx.translate(...origin);
      ctx.scale(unit, unit);
      ctx.lineWidth = (2 * ratio) / unit;
      ctx.strokeStyle = "#008675";
      ctx.beginPath();
      ctx.moveTo(0, 0);
      // The playback engine caches samples by array identity. A drag edits
      // waypoints in place, so use a fresh key for each new polyline.
      const path = { path: "custom", route: route.slice(), smooth: $("smooth").checked };
      for (let i = 1; i <= 140; i++) ctx.lineTo(...animation.offset(path, i / 140));
      ctx.stroke();
      ctx.globalAlpha = 0.42;
      ctx.drawImage(
        page.layers[current.layer].image,
        route.at(-1)[0] - b.w / 2 / unit,
        route.at(-1)[1] - b.h / 2 / unit,
        b.w / unit,
        b.h / unit,
      );
      ctx.globalAlpha = 1;
      for (const [x, y] of route) {
        ctx.fillStyle = "#fff";
        ctx.beginPath();
        ctx.arc(x, y, (5 * ratio) / unit, 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();
      }
    }
    ctx.restore();
  }
  function play(solo) {
    if (!current) return;
    stop();
    const p = animation.timeline({ ...page, edits }, previous);
    const target = p.events.find((e) => e.key === current.key);
    const group = target.group ?? 0;
    const duration = solo
      ? target.duration
      : target.trigger
        ? p.triggers.get(target.trigger).steps[target.stage - 1]
        : p.groups[group];
    const start = performance.now();
    if (solo) {
      for (const e of p.events) {
        if (e === target) continue;
        // Freeze each other track at the instant just before the selection.
        if (e.trigger !== target.trigger || e.stage !== target.stage || e.group !== target.group) continue;
        const t = target.at - 0.00001;
        e.freeze = t < e.at ? -1 : e.duration ? Math.min(1, (t - e.at) / e.duration) : 1;
      }
    }
    function tick(now) {
      const elapsed = Math.min(duration, (now - start) / 1000),
        time = elapsed + (solo ? target.at : 0);
      if (target.trigger) {
        p.triggerTimes.stages.set(target.trigger, target.stage);
        p.triggerTimes.set(target.trigger, time);
      }
      animation.paint(ctx, p, group, time);
      if (elapsed < duration) job = requestAnimationFrame(tick);
    }
    job = requestAnimationFrame(tick);
  }
  function make(tag, cls, text) {
    const n = document.createElement(tag);
    n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }
  function rows() {
    const list = $("rows"),
      top = list.scrollTop;
    const legend = make("div", "legend");
    const length = Math.max(1, ...plan.events.map((e) => e.at + e.duration)) * 1.2;
    legend.append(
      make("span", "", "対象と効果"),
      make("span", "", "各段階の開始から " + round(length) + " 秒まで"),
      make("span", "", "長さ"),
    );
    list.replaceChildren(legend);
    for (const e of plan.events) {
      const row = make("div", "row" + (chosen.has(e.key) ? " selected" : ""));
      row.dataset.key = e.key;
      const button = make("button", "", stageOf(e) + "　" + label(e));
      button.draggable = true;
      button.title = button.textContent;
      button.onclick = (v) => select(e, v.shiftKey || v.metaKey || v.ctrlKey);
      button.ondragstart = (v) => v.dataTransfer.setData("text/plain", e.key);
      row.ondragover = (v) => {
        v.preventDefault();
        row.classList.add("drop");
      };
      row.ondragleave = () => row.classList.remove("drop");
      row.ondrop = (v) => {
        v.preventDefault();
        row.classList.remove("drop");
        reorder(
          plan.events.find((x) => x.key === v.dataTransfer.getData("text/plain")),
          e,
        );
      };
      const track = make("div", "track"),
        bar = make("div", "bar");
      const duration = make("small", "", round(e.duration) + " s");
      const handle = make("i", "");
      bar.title = round(e.at) + " → " + round(e.at + e.duration) + " 秒";
      const position = (at, d) => {
        bar.style.left = (100 * at) / length + "%";
        bar.style.width = (100 * d) / length + "%";
        duration.textContent = round(d) + " s";
      };
      position(e.at, e.duration);
      bar.onpointerdown = (ev) => {
        ev.preventDefault();
        stop();
        const resize = ev.target === handle,
          x = ev.clientX,
          scale = length / track.clientWidth;
        bar.setPointerCapture(ev.pointerId);
        let delta = 0;
        bar.onpointermove = (v) => {
          delta = round((v.clientX - x) * scale);
          position(resize ? e.at : limit(e.at + delta), resize ? limit(e.duration + delta) : e.duration);
        };
        bar.onpointercancel = () => refresh();
        bar.onpointerup = () => {
          if (!chosen.has(e.key)) {
            chosen.clear();
            chosen.add(e.key);
          }
          if (!delta) {
            refresh();
            return;
          }
          change((v) =>
            resize ? { duration: limit(v.duration + delta) } : { at: limit(v.at + delta), after: null },
          );
        };
      };
      bar.append(handle);
      track.append(bar);
      row.append(button, track, duration);
      list.append(row);
    }
    list.scrollTop = top;
  }
  function refresh() {
    plan = animation.timeline({ ...page, edits }, previous);
    if (!chosen.size && plan.events.length) chosen.add(plan.events[0].key);
    current = selected()[0];
    $("undo").disabled = !undo.length;
    $("redo").disabled = !redo.length;
    $("message").textContent = plan.warnings.join(" ／ ");
    $("heading").textContent = number + " ページ　アニメーション編集";
    $("title").textContent = !current
      ? "このページには動作がありません"
      : chosen.size > 1
        ? chosen.size + " 件を選択中"
        : label(current);
    for (const control of root.querySelectorAll("aside input,aside select,aside button,#play,#solo"))
      control.disabled = !current;
    if (current) {
      const e = current,
        f = trackOf(e)?.f,
        edit = edits[e.key] || {};
      $("summary").textContent =
        stageOf(e) + "　" + e.reason + "　" + round(e.at) + " → " + round(e.at + e.duration) + " 秒";
      $("group").disabled = !!e.trigger;
      $("group").value = e.group ?? 0;
      $("group").max = plan.groups.length;
      $("at").value = round(edit.after ? edit.at || 0 : e.at);
      $("duration").value = round(e.duration);
      $("ease").querySelector("[data-curve]")?.remove();
      if (Array.isArray(f?.ease)) {
        const option = new Option("ベジェ曲線", "curve");
        option.dataset.curve = "";
        option.disabled = true;
        $("ease").add(option);
        $("ease").value = "curve";
      } else $("ease").value = f?.ease || "smooth";
      $("after").replaceChildren(new Option("段階の先頭を基準にする", ""));
      for (const x of plan.events)
        if (x.trigger === e.trigger && x.stage === e.stage && !chosen.has(x.key))
          $("after").add(new Option(stageOf(x) + "　" + label(x), x.key));
      $("after").value = edit.after || "";
      $("paste").disabled = !clipboard || selected().some((x) => x.kind !== clipboard.kind);
      $("route").disabled =
        chosen.size !== 1 ||
        !f ||
        e.kind !== "action" ||
        !!(f.camera || f.variable || f.vertices || f.count || f.home);
      $("route").classList.toggle("active", !!route);
      $("path-controls").hidden = !route;
      $("remove").disabled = !route || route.length < 2;
    }
    rows();
    draw();
  }
  $("undo").onclick = () => {
    if (undo.length) {
      redo.push(edits);
      edits = undo.pop();
      route = null;
      refresh();
    }
  };
  $("redo").onclick = () => {
    if (redo.length) {
      undo.push(edits);
      edits = redo.pop();
      route = null;
      refresh();
    }
  };
  $("reset").onclick = () => {
    startEdit();
    for (const key of chosen) delete edits[key];
    route = null;
    refresh();
  };
  $("play").onclick = () => play(false);
  $("solo").onclick = () => play(true);
  for (const key of ["at", "duration", "group", "ease", "after"])
    $(key).onchange = () => {
      const v = $(key).value;
      if (key === "after") change({ after: v || null, at: 0 });
      else if (key === "group") change({ group: Math.floor(limit(+v, plan.groups.length)), after: null });
      else change({ [key]: key === "ease" ? v : limit(+v) });
    };
  for (const [id, d] of [
    ["earlier", -1],
    ["later", 1],
  ])
    $(id).onclick = () => {
      const group = plan.events.filter((e) => e.trigger === current.trigger);
      reorder(current, group[group.indexOf(current) + d]);
    };
  $("copy").onclick = () => {
    const f = trackOf(current)?.f || {},
      v = { duration: current.duration, ease: f.ease, direction: f.direction };
    if (current.kind === "action") {
      Object.assign(v, { path: f.path, emphasis: f.emphasis, color: f.color?.slice(1) });
      if (f.path === "custom")
        Object.assign(v, { route: f.route, smooth: f.smooth, orient: f.orient, trace: f.trace });
    } else if (current.kind !== "focus") v[current.kind] = f[current.kind];
    clipboard = { kind: current.kind, v };
    refresh();
  };
  $("paste").onclick = () => change(clipboard.v);
  function pathSettings() {
    return {
      route: structuredClone(route),
      smooth: $("smooth").checked,
      orient: $("orient").checked,
      trace: $("trace").checked,
    };
  }
  $("route").onclick = () => {
    if (route) {
      route = null;
      refresh();
      return;
    }
    const f = trackOf(current).f;
    route = f.route?.length ? structuredClone(f.route) : [[f.dx, f.dy]];
    for (const key of ["smooth", "orient", "trace"]) $(key).checked = !!f[key];
    refresh();
    $("path-controls").scrollIntoView({ block: "nearest" });
  };
  for (const key of ["smooth", "orient", "trace"]) $(key).onchange = () => change(pathSettings());
  $("remove").onclick = () => {
    if (route?.length > 1) {
      route.pop();
      change(pathSettings());
    }
  };
  function routePoint(ev) {
    const scale = trackOf(current).f.units / page.w;
    return position(ev).map((v, i) => Math.max(-9999, Math.min(9999, Math.round((v - origin[i]) * scale))));
  }
  canvas.onpointerdown = (ev) => {
    if (route) {
      ev.preventDefault();
      canvas.setPointerCapture(ev.pointerId);
      const p = routePoint(ev),
        r = (12 * trackOf(current).f.units) / canvas.getBoundingClientRect().width;
      drag = route.findIndex((q) => Math.hypot(q[0] - p[0], q[1] - p[1]) <= r);
      if (drag < 0) drag = route.push(p) - 1;
      draw();
      return;
    }
    const [x, y] = position(ev);
    const options = plan.events
      .filter((e) => {
        const b = boxFor(e);
        return b && x >= b.x - 3 && x <= b.x + b.w + 3 && y >= b.y - 3 && y <= b.y + b.h + 3;
      })
      .reverse();
    select(options[(options.indexOf(current) + 1) % options.length], ev.shiftKey || ev.metaKey);
  };
  canvas.onpointermove = (ev) => {
    if (drag != null) {
      route[drag] = routePoint(ev);
      draw();
    }
  };
  canvas.onpointerup = () => {
    if (drag != null) {
      drag = null;
      change(pathSettings());
    }
  };
  canvas.onpointercancel = () => {
    drag = null;
    route = null;
    refresh();
  };
  function showSource() {
    $("source-box").hidden = false;
    $("text").value = source;
    $("block").value = editBlock(number, edits);
    const line = motionSourceLine(source, current, range);
    $("goto").disabled = !line;
    $("download").disabled = !source;
    $("source-status").textContent = "";
    if (source)
      try {
        const patch = motionSourceEdit(source, number, edits);
        $("source-status").textContent =
          patch.start.line +
          " 行目から " +
          (patch.end.line - patch.start.line) +
          " 行を " +
          (patch.replacement.split("\n").length - 1) +
          " 行に変更";
        if (patch.baseValue)
          $("block").value =
            patch.baseValue
              .split(/\r?\n/)
              .map((s) => "- " + s)
              .join("\n") +
            "\n" +
            patch.replacement
              .split(/\r?\n/)
              .map((s) => "+ " + s)
              .join("\n");
      } catch (e) {
        $("source-status").textContent = e.message;
        $("download").disabled = true;
      }
    if (line) {
      const lines = $("text").value.split("\n"),
        start = lines.slice(0, line - 1).reduce((sum, s) => sum + s.length + 1, 0);
      $("text").focus();
      $("text").setSelectionRange(start, start + (lines[line - 1] || "").length);
      $("text").scrollTop = Math.max(0, (line - 3) * 19.5);
      $("goto").textContent = line + " 行目へ";
    }
  }
  $("source").onclick = $("tex").onclick = showSource;
  $("file").onchange = async () => {
    source = await $("file").files[0].text();
    showSource();
  };
  $("file").parentElement.hidden = !!goto;
  $("goto").onclick = () => {
    if (goto) {
      goto(motionSourceLine(source, current, range));
      dialog.close();
    } else showSource();
  };
  $("dismiss").onclick = () => {
    $("source-box").hidden = true;
  };
  $("snippet").onclick = async () => {
    try {
      await navigator.clipboard.writeText(editBlock(number, edits));
      $("source-status").textContent = "コピーしました";
    } catch {
      $("block").value = editBlock(number, edits);
      $("block").select();
      $("source-status").textContent = "選択した指定をコピーしてください";
    }
  };
  $("download").onclick = () => {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(
      new Blob([motionSourceEdit(source, number, edits).text], { type: "text/plain;charset=utf-8" }),
    );
    a.download = ($("file").files[0]?.name || "slides.tex").replace(/\.tex$/i, "") + "-edited.tex";
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 5000);
  };
  $("apply").textContent = goto ? "原稿に反映" : "再生に反映";
  $("apply").onclick = async () => {
    try {
      if (plan.warnings.some((w) => w.includes("依存関係")))
        throw Error("開始条件の循環や参照先を確認してください。");
      await apply(edits, goto ? motionSourceEdit(source, number, edits) : null);
      dialog.close();
    } catch (e) {
      $("message").textContent = e.message;
    }
  };
  $("close").onclick = () => dialog.close();
  dialog.onclose = () => {
    stop();
    host.remove();
    close?.();
  };
  dialog.onkeydown = (ev) => ev.stopPropagation();
  dialog.showModal();
  refresh();
  return dialog;
}
