import AppKit
import CoreImage
import CoreMedia
import Foundation
import ScreenCaptureKit

class Recorder: NSObject, SCStreamOutput {
  let ci = CIContext(options: [.cacheIntermediates: false])
  let space = CGColorSpace(name: CGColorSpace.sRGB)!
  let dest: URL
  var times = [Double]()
  init(_ dest: URL) { self.dest = dest }
  func stream(
    _ stream: SCStream, didOutputSampleBuffer sample: CMSampleBuffer, of type: SCStreamOutputType
  ) {
    guard let buf = sample.imageBuffer,
      let data = CMSampleBufferGetSampleAttachmentsArray(sample, createIfNecessary: false)
        as? [[SCStreamFrameInfo: Any]], let status = data.first?[.status] as? Int,
      status == SCFrameStatus.complete.rawValue
    else { return }
    let time = sample.presentationTimeStamp.seconds
    autoreleasepool {
      let im = CIImage(cvPixelBuffer: buf)
      let name = String(format: "%04d.jpg", times.count)
      do {
        try ci.writeJPEGRepresentation(
          of: im, to: dest.appendingPathComponent(name), colorSpace: space,
          options: [
            CIImageRepresentationOption(
              rawValue: kCGImageDestinationLossyCompressionQuality as String): 0.97
          ])
        times.append(time)
      } catch { print(error) }
    }
  }
}
@main struct App {
  static func main() async throws {
    let _ = NSApplication.shared

    let args = CommandLine.arguments
    let share = try await SCShareableContent.excludingDesktopWindows(
      true, onScreenWindowsOnly: true)
    let target = share.windows.first { win in
      guard let title = win.title,
        win.owningApplication?.bundleIdentifier.lowercased() == "com.microsoft.powerpoint",
        args[1].hasPrefix("SAIKUProbe-"), title.contains(args[1])
      else { return false }
      return title.contains("スライド ショー") || title.localizedCaseInsensitiveContains("Slide Show")
    }
    guard let win = target else {
      print("PowerPoint window unavailable")
      exit(1)
    }
    let dir = URL(fileURLWithPath: args[2])
    let cfg = SCStreamConfiguration()
    cfg.width = Int(win.frame.width)
    cfg.height = Int(win.frame.height)
    cfg.ignoreShadowsSingleWindow = true
    cfg.showsCursor = false
    cfg.capturesAudio = false
    cfg.queueDepth = 5
    cfg.minimumFrameInterval = CMTime(value: 1, timescale: 60)
    cfg.pixelFormat = kCVPixelFormatType_32BGRA
    let stream = SCStream(
      filter: SCContentFilter(desktopIndependentWindow: win), configuration: cfg, delegate: nil)
    let recorder = Recorder(dir)
    let queue = DispatchQueue(label: "onlyPowerPoint")
    try stream.addStreamOutput(recorder, type: .screen, sampleHandlerQueue: queue)
    try await stream.startCapture()
    try "ready".write(to: dir.appendingPathComponent("ready"), atomically: true, encoding: .utf8)
    try await Task.sleep(nanoseconds: UInt64(Double(args[3])! * 1e9))
    try await stream.stopCapture()
    let times = queue.sync { recorder.times }
    try JSONEncoder().encode(times).write(to: dir.appendingPathComponent("times.json"))
    print("Captured", times.count, "frames", cfg.width, cfg.height)
  }
}
