// osascript -l JavaScript window.js SAIKUProbe-... prints the number and the width in points of the slide show window.
ObjC.import("CoreGraphics");
ObjC.import("Foundation");
function run(argv) {
  const list = ObjC.deepUnwrap(ObjC.castRefToObject($.CGWindowListCopyWindowInfo(0, 0)));
  const win = list.find((w) => /PowerPoint/.test(w.kCGWindowOwnerName || "") &&
    (w.kCGWindowName || "").includes("[" + argv[0]));
  if (!win) throw Error("PowerPoint slide show window not found");
  return win.kCGWindowNumber + " " + win.kCGWindowBounds.Width;
}
