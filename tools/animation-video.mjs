#!/usr/bin/env node
// Render the same player at exact frame times. No screen capture, server,
// shell escape, or online renderer. Media and performance files are explicit CLI options.
import { spawn, spawnSync } from "node:child_process";
import { once } from "node:events";
import { renameSync, rmSync, writeFileSync } from "node:fs";
import { browserForPreview, convert, pdfContext, parseArgs } from "./animation-preview.mjs";

const { pos, assets, files, recording } = parseArgs(process.argv.slice(2));
const [input, output, width = "1920", rate = "30", wait = "1.25"] = pos;
const fps = +rate,
  hold = +wait;
if (
  !input ||
  !/\.pdf$/i.test(input) ||
  (output && !/\.mp4$/i.test(output)) ||
  !Number.isInteger(+width) ||
  +width < 320 ||
  +width > 8192 ||
  +width % 2 ||
  !Number.isInteger(fps) ||
  fps < 1 ||
  fps > 120 ||
  !(hold >= 0 && hold <= 60)
)
  throw new Error("Usage: node tools/animation-video.mjs in.pdf [out.mp4] [even width] [fps] [hold seconds]");
if (spawnSync("ffmpeg", ["-version"]).status !== 0) throw new Error("ffmpeg is required");
const dest = output || input.replace(/\.pdf$/i, ".mp4"),
  temp = dest + "." + process.pid + ".mp4";
const mixed = temp + ".mixed.mp4";
const voice = temp + ".voice";
let wroteVoice = false;
const browser = await browserForPreview();
let encoder;
try {
  const tab = await pdfContext(browser);
  const pages = await convert(tab, input, +width, true);
  const height = 2 * Math.floor(pages[0].h / 2);
  const steps = await tab.evaluate(
    async ({ pages, width, height, fps, hold, assets, recording }) => {
      const { preparePage, createPlayer, timeline, loadMedia, replayPerformance } =
        await import("/animation.mjs");
      const deck = await Promise.all(pages.map(preparePage));
      await loadMedia(deck, assets);
      // Lay out click groups and interactive branches in their source order.
      const cues = [];
      if (recording) cues.push({ kind: "show", duration: recording.duration, wait: 0 });
      else
        deck.forEach((page, i) => {
          const plan = timeline(page, deck[i - 1]);
          if (plan.warnings.length) throw new Error("Page " + (i + 1) + ": " + plan.warnings.join(", "));
          const change = i && page.transition?.type !== "cut" ? page.transition?.duration || 0 : 0;
          cues.push({
            index: i,
            kind: "page",
            wait: page.timing?.["wait-0"] ?? page.timing?.wait,
            duration: change + plan.groups[0],
          });
          for (const [id, ch] of plan.triggers)
            for (const duration of ch.steps)
              cues.push({ index: i, kind: "trigger", id, duration, wait: page.timing?.wait });
          for (let j = 1; j < plan.groups.length; j++)
            cues.push({
              index: i,
              kind: "click",
              wait: page.timing?.["wait-" + j] ?? page.timing?.wait,
              duration: plan.groups[j],
            });
        });
      const canvas = document.createElement("canvas"),
        out = document.createElement("canvas");
      out.width = width;
      out.height = height;
      const ctx = out.getContext("2d");
      const player = createPlayer(canvas, deck, { manual: true, silent: true });
      const replay = recording ? replayPerformance(player, recording) : null;
      const audio = [],
        last = new Map();
      let frame = 0;
      window.audioSpans = () => audio;
      function sampleAudio() {
        for (const m of player.mediaTimes()) {
          let span = last.get(m.key);
          if (
            !span ||
            span.end !== frame ||
            span.speed !== m.speed ||
            Math.abs(m.position - span.position - ((frame - span.start) * span.speed) / fps) > 0.0005
          ) {
            span = { ...m, start: frame };
            last.set(m.key, span);
            audio.push(span);
          }
          span.end = frame + 1;
        }
        frame++;
      }
      window.batch = async (s, first, n) => {
        const cue = cues[s];
        if (first === 0) {
          if (cue.kind === "page") player.show(cue.index, cue.index > 0);
          if (cue.kind === "click") player.next();
          if (cue.kind === "trigger") player.trigger(cue.id);
        }
        const data = [];
        for (let j = first; j < first + n; j++) {
          if (replay) replay.sample(j / fps);
          else if (j > 0) player.advance(1 / fps);
          if (!replay && j === cue.stop) player.finish();
          await player.renderMedia();
          sampleAudio();
          // Pad instead of stretching if the aspect ratio changes.
          const scale = Math.min(width / canvas.width, height / canvas.height);
          const w = canvas.width * scale,
            h = canvas.height * scale;
          ctx.fillStyle = "#101917";
          ctx.fillRect(0, 0, width, height);
          ctx.drawImage(canvas, (width - w) / 2, (height - h) / 2, w, h);
          data.push(out.toDataURL().split(",")[1]);
        }
        return data;
      };
      for (const c of cues) {
        c.stop = Math.ceil(c.duration * fps);
        c.frames = recording ? Math.max(1, c.stop) : c.stop + 1 + Math.round((c.wait ?? hold) * fps);
      }
      return cues;
    },
    { pages, width: +width, height, fps, hold, assets, recording },
  );
  const total = steps.reduce((n, s) => n + s.frames, 0);
  console.log(steps.length + " steps, " + (total / fps).toFixed(2) + " seconds");
  encoder = spawn(
    "ffmpeg",
    [
      "-loglevel",
      "error",
      "-y",
      "-f",
      "image2pipe",
      "-framerate",
      rate,
      "-vcodec",
      "png",
      "-i",
      "pipe:0",
      "-vf",
      "scale=out_color_matrix=bt709,format=yuv420p",
      "-colorspace",
      "bt709",
      "-color_primaries",
      "bt709",
      "-color_trc",
      "bt709",
      "-an",
      "-c:v",
      "libx264",
      "-crf",
      "16",
      "-preset",
      "veryfast",
      "-movflags",
      "+faststart",
      temp,
    ],
    { stdio: ["pipe", "inherit", "inherit"] },
  );
  const done = once(encoder, "exit");
  let error;
  encoder.stdin.on("error", (err) => {
    error = err;
  });
  async function write(png) {
    if (error) throw error;
    if (!encoder.stdin.write(png)) await once(encoder.stdin, "drain");
  }
  for (const [s, cue] of steps.entries()) {
    for (let i = 0; i < cue.frames; i += 6) {
      const batch = await tab.evaluate((args) => window.batch(...args), [s, i, Math.min(6, cue.frames - i)]);
      for (const png of batch) {
        await write(Buffer.from(png, "base64"));
      }
    }
  }
  encoder.stdin.end();
  if ((await done)[0] !== 0) throw new Error("Video encoding failed");
  const spans = await tab.evaluate(() => window.audioSpans());
  const audioFiles = new Map(),
    filters = [],
    tracks = [],
    inputs = [];
  for (const span of spans) {
    const { id, position, speed, start, end, volume } = span;
    if (!Object.hasOwn(files, id)) throw Error("Missing --asset=" + id + "=file");
    if (!audioFiles.has(id)) {
      const probe = spawnSync(
        "ffprobe",
        [
          "-v",
          "error",
          "-select_streams",
          "a:0",
          "-show_entries",
          "stream=index",
          "-of",
          "csv=p=0",
          files[id],
        ],
        { encoding: "utf8" },
      );
      if (probe.status !== 0) throw Error("Cannot inspect " + id);
      if (!probe.stdout.trim()) {
        audioFiles.set(id, null);
        continue;
      }
      inputs.push("-i", files[id]);
      audioFiles.set(id, inputs.length / 2);
    }
    const source = audioFiles.get(id);
    if (!source) continue;
    const length = (end - start) / fps,
      delay = Math.round((start * 1000) / fps);
    let tempo = speed,
      chain = "";
    while (tempo < 0.5) {
      chain += "atempo=0.5,";
      tempo *= 2;
    }
    while (tempo > 2) {
      chain += "atempo=2,";
      tempo /= 2;
    }
    const key = "[a" + tracks.length + "]";
    filters.push(
      "[" +
        source +
        ":a:0]atrim=start=" +
        position +
        ":duration=" +
        length * speed +
        ",asetpts=PTS-STARTPTS," +
        chain +
        "atempo=" +
        tempo +
        ",volume=" +
        volume +
        ",adelay=" +
        delay +
        ":all=1" +
        key,
    );
    tracks.push(key);
  }
  if (recording?.narration) {
    const m = /^data:audio\/(webm|ogg|mp4|wav);base64,([\w+/=]+)$/.exec(recording.narration);
    if (!m) throw Error("Unsupported narration");
    writeFileSync(voice, Buffer.from(m[2], "base64"), { flag: "wx", mode: 0o600 });
    wroteVoice = true;
    const stream = 1 + inputs.filter((x) => x === "-i").length;
    // MediaRecorder's WebM already carries packet boundaries and timestamps.
    if (m[1] === "webm") inputs.push("-fflags", "+noparse+nofillin");
    inputs.push("-f", m[1] === "mp4" ? "mov" : m[1], "-i", voice);
    tracks.push("[" + stream + ":a:0]");
  }
  if (tracks.length) {
    filters.push(
      tracks.join("") +
        "amix=inputs=" +
        tracks.length +
        ":normalize=0,apad,atrim=duration=" +
        total / fps +
        "[mix]",
    );
    const mix = spawnSync(
      "ffmpeg",
      [
        "-v",
        "error",
        "-y",
        "-i",
        temp,
        ...inputs,
        "-filter_complex",
        filters.join(";"),
        "-map",
        "0:v:0",
        "-map",
        "[mix]",
        "-c:v",
        "copy",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-movflags",
        "+faststart",
        mixed,
      ],
      { stdio: "inherit" },
    );
    if (mix.status !== 0) throw Error("Audio mix failed");
    renameSync(mixed, dest);
  } else renameSync(temp, dest);
  console.log(dest);
} finally {
  if (encoder?.exitCode === null) encoder.kill();
  rmSync(temp, { force: true });
  rmSync(mixed, { force: true });
  if (wroteVoice) rmSync(voice, { force: true });
  await browser.close();
}
