// Only the TeX64 presenter uses this bridge. The normal presenter keeps
// its three-page cache. Loading a whole deck is an explicit rehearsal action.
export function presenterTools({ deck, audience, replay, reload, capture, receive }) {
  const abort = deck.abort.signal;
  const files = new Map();
  const channel =
    typeof BroadcastChannel !== "undefined" ? new BroadcastChannel("saiku-media-" + deck.id) : null;
  const tools = document.createElement("span");
  const input = document.createElement("input");
  const button = (id, text, action) => {
    const b = document.createElement("button");
    b.id = id;
    b.type = "button";
    b.textContent = text;
    b.style.cssText = "font:inherit;font-size:13px;width:auto;padding:0 9px;white-space:nowrap";
    b.onclick = () => {
      b.blur();
      action();
    };
    tools.append(b);
    return b;
  };
  const assets = button("saiku-assets", "素材を選択", () => input.click());
  const studio = button("saiku-rehearse", "記録と再生", rehearse);
  input.type = "file";
  input.accept = "audio/*,video/*";
  input.multiple = true;
  input.hidden = true;
  tools.append(input);
  if (!audience) replay.after(tools);

  const send = () => {
    if (files.size) channel?.postMessage({ files, position: capture() });
  };
  channel?.addEventListener("message", async ({ data }) => {
    if (!audience) {
      if (data?.hello) send();
      return;
    }
    if (!(data?.files instanceof Map) || abort.aborted) return;
    files.clear();
    for (const [name, file] of data.files) if (file instanceof File) files.set(name, file);
    await reload();
    if (!abort.aborted && data.position) receive(data.position);
  });
  if (audience) channel?.postMessage({ hello: true });
  input.onchange = async () => {
    for (const file of input.files) {
      if (/^(audio|video)\//.test(file.type)) files.set(file.name.replace(/\.[^.]+$/, ""), file);
    }
    input.value = "";
    if (!files.size) return;
    assets.disabled = true;
    try {
      await reload();
      if (!abort.aborted) send();
    } finally {
      assets.disabled = false;
    }
  };
  abort.addEventListener(
    "abort",
    () => {
      channel?.close();
      tools.remove();
      files.clear();
    },
    { once: true },
  );

  async function rehearse() {
    const dialog = document.createElement("dialog"),
      top = document.createElement("div");
    const close = document.createElement("button"),
      info = document.createElement("span");
    dialog.id = "saiku-rehearsal";
    dialog.style.cssText =
      "background:var(--panel);color:var(--text);width:96vw;height:94vh;max-width:none;max-height:none;border:1px solid var(--panel-border);padding:0;border-radius:10px;overflow:hidden";
    top.style.cssText =
      "display:flex;align-items:center;justify-content:space-between;height:42px;padding:0 16px;font-size:13px";
    close.type = "button";
    close.textContent = "閉じる";
    close.style.cssText = "font:inherit;width:auto;padding:0 10px";
    close.onclick = () => dialog.close();
    top.append(info, close);
    dialog.append(top);
    document.body.append(dialog);
    const work = new AbortController();
    const stop = () => dialog.close();
    abort.addEventListener("abort", stop, { once: true });
    const resume = deck.player && !deck.player.state().paused;
    deck.player?.pause();
    dialog.onkeydown = (e) => e.stopPropagation();
    dialog.onclose = () => {
      abort.removeEventListener("abort", stop);
      work.abort();
      dialog.remove();
      if (!abort.aborted) {
        studio.focus({ preventScroll: true });
        studio.blur();
        if (resume) deck.player?.resume();
      }
    };
    dialog.showModal();
    try {
      const { pdf, pdfjs, layers } = await deck.opened;
      // A transition overlays two full pages in one coordinate system.
      // Reuse the high-resolution cache only if it covers the whole deck.
      const reuse = deck.cache.size === pdf.numPages;
      const width = Math.min(1280, Math.round(Math.sqrt(180_000_000 / pdf.numPages)));
      const pages = [];
      for (let n = 1; n <= pdf.numPages; n++) {
        work.signal.throwIfAborted();
        info.textContent = "記録用のページを準備しています　" + n + " / " + pdf.numPages;
        const cached = deck.cache.get(n);
        const data = await cached?.ready;
        work.signal.throwIfAborted();
        if (reuse && data) {
          // Don't share playing media elements between rehearsal and stage.
          pages.push({
            ...data,
            timing: data.timing && { ...data.timing, media: data.timing.media.map(({ element, ...m }) => m) },
          });
          continue;
        }
        const page = await pdf.getPage(n);
        try {
          pages.push(
            await layers.extractPage(page, pdfjs, {
              doc: pdf,
              width,
              direct: true,
              signal: work.signal,
            }),
          );
        } finally {
          page.cleanup();
        }
      }
      work.signal.throwIfAborted();
      const frame = document.createElement("iframe");
      frame.title = "発表の記録と再生";
      frame.style.cssText = "display:block;width:100%;height:calc(100% - 42px);border:0";
      frame.saiku = { deck: pages, extras: { files } };
      frame.srcdoc = recordingView;
      info.textContent = "記録と再生　投影画面には反映されません";
      dialog.append(frame);
    } catch (e) {
      if (!work.signal.aborted) info.textContent = "記録用のページを開けません　" + e.message;
    }
  }
  return {
    files,
    update(page) {
      const missing = (page.timing?.media || []).filter((m) => !m.element).map((m) => m.id);
      assets.textContent = missing.length ? "素材を選択 (" + missing.length + ")" : "素材を選択";
      assets.title = missing.length
        ? "必要なファイル名　" + missing.join("、")
        : "素材のIDと同じ名前の音声・動画を選択";
    },
  };
}
