import fs from "node:fs";
import { execFileSync } from "node:child_process";

export function generateTestMedia(path) {
  fs.mkdirSync(path, { recursive: true });
  function generate(src, dest, ...opts) {
    execFileSync("ffmpeg", ["-loglevel", "error", "-y", "-f", "lavfi", "-i", src, ...opts, path + dest]);
  }
  generate("sine=frequency=440:duration=2", "music.wav");
  generate("sine=frequency=880:duration=0.25", "ding.wav");
  generate("testsrc2=size=320x160:rate=20:duration=1.5", "movie.webm", "-c:v", "libvpx-vp9", "-threads", "2");
}
