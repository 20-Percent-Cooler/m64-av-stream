// Grab the capture card at 1920x1080 in its uncompressed 4:2:2 format ('yuvs'), which ffmpeg's avfoundation input does not
// select (it ends up on the card's 4:2:0 format). Writes raw frames (Y U Y V byte order) to a file or "-" (stdout).
// usage: rawgrab OUT FRAMES [yuvs|420v]      (FRAMES 0 = until killed)
//        CAPTURE_NAME="part of the card's name" rawgrab ...   for a card that is not called "USB3.0 Capture"
import AVFoundation
let a = CommandLine.arguments
let out = a[1], want = a.count > 3 ? a[3] : "yuvs"
var left = Int(a[2])!; let forever = left == 0
func code(_ s: String) -> FourCharCode { s.utf8.reduce(0) { ($0 << 8) | FourCharCode($1) } }
// Which capture device: the first external one whose name contains CAPTURE_NAME (environment; default "USB3.0 Capture").
let wantName = ProcessInfo.processInfo.environment["CAPTURE_NAME"] ?? "USB3.0 Capture"
let all = AVCaptureDevice.DiscoverySession(deviceTypes: [.external], mediaType: .video, position: .unspecified).devices
guard let d = all.first(where: { $0.localizedName.contains(wantName) }) else {
    let names = all.map { "\"" + $0.localizedName + "\"" }.joined(separator: ", ")
    FileHandle.standardError.write(("no capture device with \"" + wantName + "\" in its name. Found: " + (names.isEmpty ? "none (is Camera access allowed for this terminal? System Settings > Privacy & Security > Camera)" : names) + ". Set CAPTURE_NAME to part of the right name.\n").data(using: .utf8)!); exit(1) }
guard let fmt = d.formats.first(where: { let m = CMVideoFormatDescriptionGetDimensions($0.formatDescription); return m.width == 1920 && m.height == 1080 && $0.formatDescription.mediaSubType.rawValue == code(want) }) else { exit(2) }
let fh: FileHandle = out == "-" ? FileHandle.standardOutput : { FileManager.default.createFile(atPath: out, contents: nil); return FileHandle(forWritingAtPath: out)! }()
final class Del: NSObject, AVCaptureVideoDataOutputSampleBufferDelegate {
    var got = 0, dropped = 0; let done = DispatchSemaphore(value: 0)
    func captureOutput(_ o: AVCaptureOutput, didOutput sb: CMSampleBuffer, from c: AVCaptureConnection) {
        if !forever && left <= 0 { return }
        guard let pb = CMSampleBufferGetImageBuffer(sb) else { return }
        CVPixelBufferLockBaseAddress(pb, .readOnly); defer { CVPixelBufferUnlockBaseAddress(pb, .readOnly) }
        let w = CVPixelBufferGetWidth(pb), h = CVPixelBufferGetHeight(pb), bpr = CVPixelBufferGetBytesPerRow(pb), p = CVPixelBufferGetBaseAddress(pb)!
        if bpr == w * 2 { fh.write(Data(bytesNoCopy: p, count: h * bpr, deallocator: .none)) }
        else { var dd = Data(capacity: w * h * 2); for r in 0..<h { dd.append(Data(bytesNoCopy: p + r * bpr, count: w * 2, deallocator: .none)) }; fh.write(dd) }
        got += 1; left -= 1; if !forever && left == 0 { done.signal() }
    }
    func captureOutput(_ o: AVCaptureOutput, didDrop sb: CMSampleBuffer, from c: AVCaptureConnection) { dropped += 1 }
}
let s = AVCaptureSession(), del = Del()
s.beginConfiguration(); s.addInput(try! AVCaptureDeviceInput(device: d))
let o = AVCaptureVideoDataOutput(); o.videoSettings = [kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_422YpCbCr8_yuvs]; o.alwaysDiscardsLateVideoFrames = false
o.setSampleBufferDelegate(del, queue: DispatchQueue(label: "grab")); s.addOutput(o); s.commitConfiguration()
try! d.lockForConfiguration(); d.activeFormat = fmt; if let r = fmt.videoSupportedFrameRateRanges.max(by: { $0.maxFrameRate < $1.maxFrameRate }) { d.activeVideoMinFrameDuration = r.minFrameDuration; d.activeVideoMaxFrameDuration = r.minFrameDuration }
s.startRunning(); d.unlockForConfiguration()
FileHandle.standardError.write("card format now \(d.activeFormat.formatDescription.mediaSubType)\n".data(using: .utf8)!)
if forever { dispatchMain() }
_ = del.done.wait(timeout: .now() + 30); s.stopRunning()
FileHandle.standardError.write("frames \(del.got) dropped \(del.dropped)\n".data(using: .utf8)!)
