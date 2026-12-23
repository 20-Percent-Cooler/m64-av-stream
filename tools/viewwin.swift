// A plain video window for the viewers: raw rgb24 pictures on stdin, the newest one on screen. It ignores the keyboard
// and mouse clicks (ffplay pauses on P, S or space and quits on Q or Esc, which looks like a frozen console), and never makes the
// sender wait for the screen. Closing the window ends the program.
// build: swiftc -O -swift-version 5 -o tools/viewwin tools/viewwin.swift      usage: viewwin WIDTH HEIGHT SCALE TITLE < pictures
import AppKit
let a = CommandLine.arguments
guard a.count > 4, let w = Int(a[1]), let h = Int(a[2]), let k = Double(a[3]) else { print("usage: viewwin WIDTH HEIGHT SCALE TITLE < rgb24"); exit(2) }
final class View: NSView {
    override var acceptsFirstResponder: Bool { true }
    override func keyDown(with event: NSEvent) {}      // no key does anything, no beep
}
final class Del: NSObject, NSWindowDelegate { func windowWillClose(_ n: Notification) { exit(0) } }
let app = NSApplication.shared; app.setActivationPolicy(.regular)
let win = NSWindow(contentRect: NSRect(x: 0, y: 0, width: Double(w) * k, height: Double(h) * k), styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
let view = View(frame: win.contentLayoutRect), del = Del()
view.wantsLayer = true; view.layer!.magnificationFilter = .nearest; view.layer!.contentsGravity = .resizeAspect; view.layer!.backgroundColor = NSColor.black.cgColor
win.contentView = view; win.title = a[4]; win.delegate = del; win.contentAspectRatio = NSSize(width: w, height: h); win.isReleasedWhenClosed = false
win.center(); win.orderFrontRegardless()               // in view, but the keyboard stays where it was
let act = ProcessInfo.processInfo.beginActivity(options: [.userInitiated, .latencyCritical, .idleDisplaySleepDisabled], reason: "live video")
let lock = NSLock(); var newest: CGImage?
Thread.detachNewThread {
    let n = w * h * 3, cs = CGColorSpace(name: CGColorSpace.sRGB)!
    while true {
        var d = Data(count: n)
        let got = d.withUnsafeMutableBytes { fread($0.baseAddress!, 1, n, stdin) }
        if got < n { exit(0) }
        let im = CGImage(width: w, height: h, bitsPerComponent: 8, bitsPerPixel: 24, bytesPerRow: w * 3, space: cs, bitmapInfo: CGBitmapInfo(rawValue: CGImageAlphaInfo.none.rawValue), provider: CGDataProvider(data: d as CFData)!, decode: nil, shouldInterpolate: false, intent: .defaultIntent)
        lock.lock(); let waiting = newest != nil; newest = im; lock.unlock()
        if waiting { continue }                         // the screen has not taken the last one yet: it takes this one instead
        DispatchQueue.main.async {
            lock.lock(); let i = newest; newest = nil; lock.unlock()
            CATransaction.begin(); CATransaction.setDisableActions(true); view.layer!.contents = i; CATransaction.commit()
        }
    }
}
app.run()
