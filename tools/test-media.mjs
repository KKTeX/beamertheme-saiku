#!/usr/bin/env node
import { browserForPreview, pdfContext, convert, parseArgs, html } from "./animation-preview.mjs";
import assert from "node:assert/strict";
import { generateTestMedia } from "../dev/media-fixtures.mjs";
import fs from "node:fs";
import { execFileSync } from "node:child_process";
const path = "build/tests/media/";
generateTestMedia(path);
const args = ["music.wav", "movie.webm", "ding.wav"].map(
  (s) => "--asset=" + s.split(".")[0] + "=" + path + s,
);
const { assets } = parseArgs(args);
const b = await browserForPreview();
try {
  const tab = await pdfContext(b),
    deck = await convert(tab, "build/media-demo.pdf", 640, true);
  const { events, failures, log } = await tab.evaluate(
    async ({ deck, assets }) => {
      const { createPlayer, preparePage, loadMedia, performanceRecorder, replayPerformance } =
        await import("/animation.mjs");
      await loadMedia(deck, assets);
      const c = document.createElement("canvas"),
        failures = [];
      const check = (v, msg) => {
        if (!v) failures.push(msg);
      };
      let now = 0;
      const p = performanceRecorder(
        createPlayer(c, await Promise.all(deck.map(preparePage)), { manual: true, silent: true }),
        () => now,
      );
      const events = p.inspect().events.map((e) => e.at);
      check(!p.inspect().warnings.length, "assets");
      const movieVisible = () => {
        // Reading pixels repeatedly on the player canvas can switch Chromium
        // between GPU and CPU video scaling in the middle of a frame comparison.
        const ctx = document.createElement("canvas").getContext("2d");
        ctx.drawImage(c, c.width * 0.4, c.height * 0.4, 120, 60, 0, 0, 120, 60);
        const d = ctx.getImageData(0, 0, 120, 60).data;
        return d.some((v, i) => i % 4 === 0 && Math.abs(v - d[i + 1]) > 90);
      };
      check(!movieVisible(), "first frame hidden until the video cue");
      check(p.state().duration === 2 && p.state().wait === 0.5, "clock");
      p.startRecording();
      now = 0.5;
      p.advance(0.5);
      p.pause();
      await p.renderMedia();
      const paused = c.toDataURL();
      check(movieVisible(), "movie started after the cue");
      now = 1;
      p.resume();
      p.setSpeed(2);
      p.advance(0.5);
      now = 1.5;
      await p.renderMedia();
      const later = c.toDataURL();
      check(paused !== later, "movie frames");
      p.advance(0.5);
      now = 2;
      p.next();
      check(p.state().wait === 0.25, "wait override");
      now = 2.25;
      p.advance(0.25);
      p.next();
      now = 2.5;
      const log = p.stopRecording();
      const replay = replayPerformance(p, log);
      replay.sample(0.75);
      await p.renderMedia();
      check(p.state().paused && paused === c.toDataURL() && !p.mediaTimes().length, "pause timing");
      replay.sample(1.5);
      await p.renderMedia();
      check(c.toDataURL() === later && p.state().speed === 2, "speed and frame");
      replay.sample(2.1);
      check(p.state().group === 1 && !p.state().activated.length, "skipped bell");
      replay.sample(2.5);
      check(p.state().index === 1, "end page");
      replay.stop();
      p.destroy();
      return { events, failures, log };
    },
    { deck, assets },
  );
  assert.deepEqual(events.slice(0, 4), [0, 0.5, 1, 1.5]);
  assert.deepEqual(failures, []);
  fs.writeFileSync(path + "show.json", JSON.stringify(log));
  const live = await b.newPage();
  await live.route("**/*", (r) => r.fulfill({ body: html(deck, assets, log), contentType: "text/html" }));
  // Use a generated oscillator, never the computer's microphone.
  await live.addInitScript(() => {
    Object.defineProperty(navigator, "mediaDevices", {
      value: {
        async getUserMedia() {
          const context = new AudioContext(),
            dest = context.createMediaStreamDestination(),
            wave = context.createOscillator();
          wave.frequency.value = 247;
          wave.connect(dest);
          wave.start();
          await context.resume();
          return dest.stream;
        },
      },
    });
  });
  await live.goto("https://slides.test/");
  await live.click("#performance summary");
  await live.click("#perform");
  await live.waitForFunction(() => document.querySelector("#page").value === "1");
  await live.check("#narrate");
  await live.click("#record");
  await live.click("#back");
  await live.waitForTimeout(390);
  await live.click("#record");
  const [download] = await Promise.all([live.waitForEvent("download"), live.click("#save-log")]);
  const voice = JSON.parse(fs.readFileSync(await download.path()));
  assert.ok(voice.events.some((e) => e.op === "back"));
  assert.match(voice.narration, /^data:audio\//);
  fs.writeFileSync(path + "voice.json", JSON.stringify(voice));
} finally {
  await b.close();
}
const mp4 = path + "replay.mp4";
execFileSync(process.execPath, [
  "tools/animation-video.mjs",
  "build/media-demo.pdf",
  mp4,
  "480",
  "12",
  "0",
  ...args,
  "--recording=" + path + "show.json",
]);
const audio = execFileSync("ffmpeg", [
  "-v",
  "error",
  "-i",
  mp4,
  "-vn",
  "-ac",
  "1",
  "-ar",
  "8000",
  "-f",
  "s16le",
  "-",
]);
const samples = new Int16Array(audio.buffer, audio.byteOffset, audio.length / 2);
const amplitude = (a, b) =>
  samples.subarray(a * 8000, b * 8000).reduce((x, v) => x + Math.abs(v), 0) / (8000 * (b - a));
assert.ok(
  amplitude(0.1, 0.4) > 100 &&
    amplitude(0.6, 0.9) < 5 &&
    amplitude(1.1, 1.4) > 100 &&
    amplitude(1.9, 2.2) < 5,
);
execFileSync(process.execPath, [
  "tools/animation-video.mjs",
  "build/media-demo.pdf",
  path + "voice.mp4",
  "480",
  "12",
  "0",
  ...args,
  "--recording=" + path + "voice.json",
]);
const speech = execFileSync("ffmpeg", [
  "-v",
  "error",
  "-i",
  path + "voice.mp4",
  "-vn",
  "-ac",
  "1",
  "-ar",
  "8000",
  "-f",
  "s16le",
  "-",
]);
assert.ok(speech.length > 2000 && speech.some((v) => v > 50));
console.log(
  "PASS synthetic narration, audio and video, BPM, bookmark, step waits, recorded interactions, speed, pause and silence in MP4",
);
