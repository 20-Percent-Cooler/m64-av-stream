// A plain video window for the viewers: raw rgb24 pictures on stdin, the newest one on screen. It ignores plain keys
// and mouse clicks (ffplay pauses on P, S or space and quits on Q or Esc, which looks like a frozen console), and never makes the
// sender wait for the screen. Closing the window ends the program.
// Menu "Picture": No Filter (command-1) or CRT Look (command-2): the N64's lines drawn as the soft glowing lines of a tube
// television, on the graphics chip; with "weave" also No Weave (command-5, on or off: the sender does it). Every screen dot gets the light that falls on its own area, so the lines stay even at any window size.
// build: swiftc -O -swift-version 5 -o tools/viewwin tools/viewwin.swift
// usage: viewwin WIDTH HEIGHT SCALE TITLE [crt] [tagged] [area=X,Y,W,H] [stats] [sound] [repair] [weave] [noweave] [shot=OUT.png] < pictures
//   crt     start with the CRT look            area    the part that is the game's picture (default: all of it); the rest is never filtered
//   tagged  one more byte after each picture: 0 don't filter this one, 1 240p (every line there twice), 2 480i. Without it: 1
//   stats   with the CRT look, once a second on stderr: pictures that came, that were handed to the screen, and the time between (median, longest)
//   sound   menu "Sound": Left Side (command-L) and Right Side (command-R) on or off; with "repair" also Repair (command-3) and Mono Trick (command-4: a better repair when both sides carry the same sound); each change is a line "sound LEFT RIGHT [REPAIR MONO]" (1 on, 0 off) on stdout for the sender to act on
//   weave   menu "Picture": No Weave, on or off; each change is a line "noweave 1" or "noweave 0" on stdout. "noweave": it starts switched on
//   shot    no window: the first picture as it would look at SCALE, saved, and done          viewwin --tagged: exit code 0 = knows all this
// SPDX-License-Identifier: GPL-3.0-or-later
import AppKit
import Metal
let a = CommandLine.arguments
if a.count == 2 && a[1] == "--tagged" { exit(0) }
let w = a.count > 4 ? Int(a[1]) ?? 0 : 0, h = a.count > 4 ? Int(a[2]) ?? 0 : 0, k = a.count > 4 ? Double(a[3]) ?? 0 : 0
if w <= 0 || h <= 0 || k <= 0 { print("usage: viewwin WIDTH HEIGHT SCALE TITLE [crt] [tagged] [area=X,Y,W,H] [shot=OUT.png] < rgb24"); exit(2) }
let opt = a.dropFirst(5), tagged = opt.contains("tagged")
func value(_ n: String) -> String? { opt.first { $0.hasPrefix(n + "=") }.map { String($0.dropFirst(n.count + 1)) } }
var area = [0, 0, w, h]
if let s = value("area") {
    area = s.split(separator: ",").compactMap { Int($0) }
    guard area.count == 4, area[0] >= 0, area[1] >= 0, area[2] > 0, area[3] > 1, area[0] + area[2] <= w, area[1] + area[3] <= h else { print("area: not inside the picture"); exit(2) }
}

let shaders = """
#include <metal_stdlib>
using namespace metal;
struct U { float2 org, src; float4 area; float scale; int lines, crt; };
constexpr sampler smooth_(filter::linear, address::clamp_to_edge, coord::pixel);
// the game's picture as light (not as stored numbers), one row for each N64 line
kernel void light(texture2d<float> t [[texture(0)]], texture2d<float, access::write> o [[texture(1)]], constant U &u [[buffer(0)]], uint2 p [[thread_position_in_grid]]) {
    int n = int(u.area.w) / u.lines, x = int(u.area.x) + int(p.x), y = int(u.area.y) + int(p.y) * n; float3 c = 0;
    for (int i = 0; i < n; i++) c += t.read(uint2(x, y + i)).rgb;
    o.write(float4(pow(c / n, 2.2), 1), p);
}
// the faint glow around bright parts: a wide blur, once along each direction
static float3 wide(texture2d<float> t, int2 p, int2 d, float s, int2 size) {
    float3 c = 0; float g = 0; int r = int(3 * s) + 1;
    for (int i = -r; i <= r; i++) { float k = exp(-.5 * i * i / (s * s)); c += k * t.read(uint2(clamp(p + i * d, int2(0), size - 1))).rgb; g += k; }
    return c / g;
}
kernel void glowx(texture2d<float> t [[texture(0)]], texture2d<float, access::write> o [[texture(1)]], constant U &u [[buffer(0)]], uint2 p [[thread_position_in_grid]]) {
    o.write(float4(wide(t, int2(p), int2(1, 0), u.area.z / 183, int2(int(u.area.z), u.lines)), 1), p);
}
kernel void glowy(texture2d<float> t [[texture(0)]], texture2d<float, access::write> o [[texture(1)]], constant U &u [[buffer(0)]], uint2 p [[thread_position_in_grid]]) {
    o.write(float4(wide(t, int2(p), int2(0, 1), u.lines / 137.0, int2(int(u.area.z), u.lines)), 1), p);
}
vertex float4 corner(uint i [[vertex_id]]) { return float4(i == 1 ? 3 : -1, i == 2 ? 3 : -1, 0, 1); }
static float3 erf3(float3 x) {      // Abramowitz and Stegun 7.1.27
    float3 z = abs(x), q = 1 + z * (.278393 + z * (.230389 + z * (.000972 + z * .078108))); q *= q; return sign(x) * (1 - 1 / (q * q));
}
fragment float4 show(float4 at [[position]], constant U &u [[buffer(0)]], texture2d<float> t [[texture(0)]], texture2d<float> lin [[texture(1)]], texture2d<float> glow [[texture(2)]]) {
    float2 p = (at.xy - u.org) / u.scale;
    if (any(p < 0) || any(p >= u.src)) return float4(0, 0, 0, 1);
    float2 q = p - u.area.xy;
    if (!u.crt || any(q < 0) || any(q >= u.area.zw)) return float4(t.read(uint2(p)).rgb, 1);
    float px = u.lines / u.area.w, dy = px / u.scale, v = q.y * px; int l = int(v), x = int(q.x);      // dy: the height of a screen dot, in N64 lines
    float fp = 1 / u.scale, s2 = .42 + fp * fp / 12; float3 sum = 0;
    for (int j = -1; j <= 1; j++) {
        int y = l + j; if (y < 0 || y >= u.lines) continue;
        float3 c = 0; float g = 0;
        for (int i = -3; i <= 3; i++) { float d = x + i + .5 - q.x, kk = exp(-.5 * d * d / s2); c += kk * lin.read(uint2(clamp(x + i, 0, int(u.area.z) - 1), y)).rgb; g += kk; }
        c /= g;
        float3 s = 1.41421 * (.20 + .13 * c); float d = v - (y + .5);                                  // a bright line is thicker than a dark one
        sum += c * .5 * (erf3((d + dy / 2) / s) - erf3((d - dy / 2) / s)) / dy;
    }
    float3 mask = .80; mask[int(at.x) % 3] = 1.40;                                                       // red, green and blue stripes, one screen dot each; mean 1
    float3 c = (sum * mask + .06 * glow.sample(smooth_, float2(q.x, v)).rgb) / 1.06;
    return float4(pow(saturate(c), 1 / 2.2), 1);
}
"""
struct U { var org = SIMD2<Float>(0, 0), src = SIMD2<Float>(0, 0), area = SIMD4<Float>(0, 0, 0, 0), scale: Float = 1, lines: Int32 = 240, crt: Int32 = 1 }

final class Tube {      // the CRT look: a picture in, a drawn texture out
    let dev: MTLDevice, q: MTLCommandQueue, pipe: MTLRenderPipelineState, ks: [MTLComputePipelineState]
    let lin: MTLTexture, g1: MTLTexture, g2: MTLTexture
    var src: [MTLTexture] = [], turn = 0, rgba = [UInt8](repeating: 255, count: w * h * 4)
    let free = DispatchSemaphore(value: 3)
    init?() {
        guard let d = MTLCreateSystemDefaultDevice(), let cq = d.makeCommandQueue() else { return nil }
        dev = d; q = cq
        func tex(_ f: MTLPixelFormat, _ tw: Int, _ th: Int, _ use: MTLTextureUsage) -> MTLTexture? {
            let m = MTLTextureDescriptor.texture2DDescriptor(pixelFormat: f, width: tw, height: th, mipmapped: false); m.usage = use; return d.makeTexture(descriptor: m)
        }
        do {
            let lib = try d.makeLibrary(source: shaders, options: nil), r = MTLRenderPipelineDescriptor()
            r.vertexFunction = lib.makeFunction(name: "corner"); r.fragmentFunction = lib.makeFunction(name: "show"); r.colorAttachments[0].pixelFormat = .bgra8Unorm
            pipe = try d.makeRenderPipelineState(descriptor: r)
            ks = try ["light", "glowx", "glowy"].map { try d.makeComputePipelineState(function: lib.makeFunction(name: $0)!) }
        } catch { FileHandle.standardError.write("viewwin: no CRT look: \(error)\n".data(using: .utf8)!); return nil }
        guard let t1 = tex(.rgba16Float, area[2], area[3], [.shaderRead, .shaderWrite]), let t2 = tex(.rgba16Float, area[2], area[3], [.shaderRead, .shaderWrite]),
              let t3 = tex(.rgba16Float, area[2], area[3], [.shaderRead, .shaderWrite]) else { return nil }
        lin = t1; g1 = t2; g2 = t3
        for _ in 0..<3 { guard let t = tex(.rgba8Unorm, w, h, .shaderRead) else { return nil }; src.append(t) }
    }
    func draw(_ d: Data, _ tag: UInt8, to out: MTLTexture, then: (MTLCommandBuffer) -> Void) {
        free.wait(); turn = (turn + 1) % 3; let t = src[turn]                 // a texture the graphics chip is not reading any more
        d.withUnsafeBytes { s in rgba.withUnsafeMutableBufferPointer { o in
            let p = s.bindMemory(to: UInt8.self).baseAddress!, r = o.baseAddress!; var i = 0, j = 0
            while j < w * h * 4 { r[j] = p[i]; r[j + 1] = p[i + 1]; r[j + 2] = p[i + 2]; i += 3; j += 4 }
        } }
        t.replace(region: MTLRegionMake2D(0, 0, w, h), mipmapLevel: 0, withBytes: rgba, bytesPerRow: w * 4)
        var u = U(); let s = min(Float(out.width) / Float(w), Float(out.height) / Float(h))
        u.scale = s; u.src = [Float(w), Float(h)]; u.org = [((Float(out.width) - Float(w) * s) / 2).rounded(.down), ((Float(out.height) - Float(h) * s) / 2).rounded(.down)]
        u.area = [Float(area[0]), Float(area[1]), Float(area[2]), Float(area[3])]; u.lines = Int32(tag == 2 ? area[3] : area[3] / 2); u.crt = tag == 0 ? 0 : 1
        let b = q.makeCommandBuffer()!; b.addCompletedHandler { [free] _ in free.signal() }
        if tag != 0 {
            let c = b.makeComputeCommandEncoder()!; c.setBytes(&u, length: MemoryLayout<U>.stride, index: 0)
            for (p, i, o) in [(ks[0], t, lin), (ks[1], lin, g1), (ks[2], g1, g2)] {
                c.setComputePipelineState(p); c.setTexture(i, index: 0); c.setTexture(o, index: 1)
                c.dispatchThreads(MTLSize(width: area[2], height: Int(u.lines), depth: 1), threadsPerThreadgroup: MTLSize(width: 16, height: 8, depth: 1))
            }
            c.endEncoding()
        }
        let r = MTLRenderPassDescriptor(); r.colorAttachments[0].texture = out; r.colorAttachments[0].loadAction = .dontCare; r.colorAttachments[0].storeAction = .store
        let e = b.makeRenderCommandEncoder(descriptor: r)!; e.setRenderPipelineState(pipe); e.setFragmentBytes(&u, length: MemoryLayout<U>.stride, index: 0)
        for (i, x) in [t, lin, g2].enumerated() { e.setFragmentTexture(x, index: i) }
        e.drawPrimitives(type: .triangle, vertexStart: 0, vertexCount: 3); e.endEncoding(); then(b); b.commit()
    }
}

let n = w * h * 3, srgb = CGColorSpace(name: CGColorSpace.sRGB)!
func next() -> (Data, UInt8)? {
    var d = Data(count: n), t: UInt8 = 1
    guard d.withUnsafeMutableBytes({ fread($0.baseAddress!, 1, n, stdin) }) == n, !tagged || fread(&t, 1, 1, stdin) == 1 else { return nil }
    return (d, t)
}
func plain(_ d: Data) -> CGImage {
    CGImage(width: w, height: h, bitsPerComponent: 8, bitsPerPixel: 24, bytesPerRow: w * 3, space: srgb, bitmapInfo: CGBitmapInfo(rawValue: CGImageAlphaInfo.none.rawValue), provider: CGDataProvider(data: d as CFData)!, decode: nil, shouldInterpolate: false, intent: .defaultIntent)!
}

if let path = value("shot") {
    guard let tube = Tube(), let (d, t) = next() else { print("shot: no graphics chip or no picture"); exit(1) }
    let W = Int(Double(w) * k), H = Int(Double(h) * k), m = MTLTextureDescriptor.texture2DDescriptor(pixelFormat: .bgra8Unorm, width: W, height: H, mipmapped: false)
    m.usage = [.renderTarget, .shaderRead]; m.storageMode = .shared
    let out = tube.dev.makeTexture(descriptor: m)!; var cb: MTLCommandBuffer?
    tube.draw(d, t, to: out) { cb = $0 }
    cb!.waitUntilCompleted(); let ms = (cb!.gpuEndTime - cb!.gpuStartTime) * 1000
    var px = [UInt8](repeating: 0, count: W * H * 4); out.getBytes(&px, bytesPerRow: W * 4, from: MTLRegionMake2D(0, 0, W, H), mipmapLevel: 0)
    for i in stride(from: 0, to: px.count, by: 4) { px.swapAt(i, i + 2) }
    let im = CGImage(width: W, height: H, bitsPerComponent: 8, bitsPerPixel: 32, bytesPerRow: W * 4, space: srgb, bitmapInfo: CGBitmapInfo(rawValue: CGImageAlphaInfo.noneSkipLast.rawValue), provider: CGDataProvider(data: Data(px) as CFData)!, decode: nil, shouldInterpolate: false, intent: .defaultIntent)!
    do { try NSBitmapImageRep(cgImage: im).representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: path)) } catch { print("\(error)"); exit(1) }
    print(String(format: "%@: %d x %d, graphics chip %.2f ms", path, W, H, ms)); exit(cb!.status == .completed ? 0 : 1)
}

let app = NSApplication.shared; app.setActivationPolicy(.regular)
let tube = Tube(), metal = CAMetalLayer()
var crt = opt.contains("crt") && tube != nil, last: (Data, UInt8)?
final class View: NSView {
    override var acceptsFirstResponder: Bool { true }
    override func keyDown(with event: NSEvent) {}      // no plain key does anything, no beep
    override func layout() { super.layout(); fit() }
    override func viewDidChangeBackingProperties() { super.viewDidChangeBackingProperties(); fit() }
    func fit() {
        let s = window?.backingScaleFactor ?? 1
        CATransaction.begin(); CATransaction.setDisableActions(true); metal.frame = bounds; metal.contentsScale = s
        metal.displaySyncEnabled = window?.styleMask.contains(.fullScreen) ?? false      // in a window macOS puts the picture together itself: waiting for the screen too costs about 20 ms
        metal.drawableSize = CGSize(width: max(1, bounds.width * s), height: max(1, bounds.height * s)); CATransaction.commit(); show()
    }
}
final class Del: NSObject, NSWindowDelegate {
    func windowWillClose(_ n: Notification) { exit(0) }
    @objc func ear(_ i: NSMenuItem) {
        i.state = i.state == .on ? .off : .on
        FileHandle.standardOutput.write(("sound " + ears.items.map { $0.state == .on ? "1" : "0" }.joined(separator: " ") + "\n").data(using: .utf8)!)
    }
    @objc func weave(_ i: NSMenuItem) {
        i.state = i.state == .on ? .off : .on
        FileHandle.standardOutput.write("noweave \(i.state == .on ? 1 : 0)\n".data(using: .utf8)!)
    }
    @objc func pick(_ i: NSMenuItem) { crt = i.tag == 1; tick(); show() }
}
let win = NSWindow(contentRect: NSRect(x: 0, y: 0, width: Double(w) * k, height: Double(h) * k), styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
let view = View(frame: win.contentLayoutRect), del = Del()
let menu = NSMenu(title: "Picture")
for (i, t) in ["No Filter", "CRT Look"].enumerated() { let m = NSMenuItem(title: t, action: tube == nil && i == 1 ? nil : #selector(Del.pick(_:)), keyEquivalent: String(i + 1)); m.target = del; m.tag = i; menu.addItem(m) }
if opt.contains("weave") { menu.addItem(.separator()); let m = NSMenuItem(title: "No Weave", action: #selector(Del.weave(_:)), keyEquivalent: "5"); m.target = del; m.tag = 5; m.state = opt.contains("noweave") ? .on : .off; menu.addItem(m) }
let ears = NSMenu(title: "Sound")
for (t, key) in [("Left Side", "l"), ("Right Side", "r")] + (opt.contains("repair") ? [("Repair", "3"), ("Mono Trick", "4")] : []) { let m = NSMenuItem(title: t, action: #selector(Del.ear(_:)), keyEquivalent: key); m.target = del; m.state = .on; ears.addItem(m) }
func tick() { for m in menu.items.prefix(2) { m.state = (m.tag == 1) == crt ? .on : .off } }
func show() {      // main thread: the last picture again, or a new one
    guard let (d, t) = last else { return }
    if crt, let tube = tube {
        guard win.occlusionState.contains(.visible) else { return }              // nobody sees it, and the screen would keep us waiting
        guard let o = metal.nextDrawable() else { return }
        lock.lock(); if let x = newest { last = x; newest = nil }; lock.unlock()  // one may have come while we waited for the screen
        let (d, t) = last!; if stats { let c = came; o.addPresentedHandler { x in if x.presentedTime > 0 { lock.lock(); shown.append((x.presentedTime - c) * 1000); lock.unlock() } } }
        tube.draw(d, t, to: o.texture) { $0.present(o) }
        if metal.isHidden { CATransaction.begin(); CATransaction.setDisableActions(true); metal.isHidden = false; CATransaction.commit() }
    } else {
        _ = t; CATransaction.begin(); CATransaction.setDisableActions(true); view.layer!.contents = plain(d); metal.isHidden = true; CATransaction.commit()
    }
}
let lock = NSLock(); var newest: (Data, UInt8)?
let stats = opt.contains("stats"); var came = 0.0, count = 0, shown: [Double] = [], told = CACurrentMediaTime()
view.wantsLayer = true; view.layer!.magnificationFilter = .nearest; view.layer!.contentsGravity = .resizeAspect; view.layer!.backgroundColor = NSColor.black.cgColor
metal.device = tube?.dev; metal.pixelFormat = .bgra8Unorm; metal.colorspace = srgb; metal.framebufferOnly = true; metal.maximumDrawableCount = 2; metal.isOpaque = true; metal.isHidden = true; view.layer!.addSublayer(metal)
let bar = NSMenu(), first = NSMenuItem(), pic = NSMenuItem(); first.submenu = NSMenu(); pic.submenu = menu; bar.addItem(first); bar.addItem(pic); if opt.contains("sound") { let s = NSMenuItem(); s.submenu = ears; bar.addItem(s) }; app.mainMenu = bar; tick()
win.contentView = view; win.title = a[4]; win.delegate = del; win.contentAspectRatio = NSSize(width: w, height: h); win.isReleasedWhenClosed = false
win.center(); win.orderFrontRegardless()               // in view, but the keyboard stays where it was
let act = ProcessInfo.processInfo.beginActivity(options: [.userInitiated, .latencyCritical, .idleDisplaySleepDisabled], reason: "live video")
Thread.detachNewThread {
    while true {
        guard let x = next() else { exit(0) }
        lock.lock(); let waiting = newest != nil; newest = x; came = CACurrentMediaTime(); count += 1
        if stats && came - told >= 1 {
            let v = shown.sorted(); FileHandle.standardError.write(String(format: "viewwin: %d pictures came, %d handed to the screen, %.1f ms later (longest %.1f)\n", count, v.count, v.isEmpty ? 0 : v[v.count / 2], v.last ?? 0).data(using: .utf8)!)
            told = came; count = 0; shown = []
        }
        lock.unlock()
        if waiting { continue }                         // the screen has not taken the last one yet: it takes this one instead
        DispatchQueue.main.async {
            lock.lock(); let i = newest; newest = nil; lock.unlock()
            if let i = i { last = i; show() }
        }
    }
}
app.run()
