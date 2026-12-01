// Generates the app icon: swift Resources/make-icon.swift Resources/icon-1024.png, then iconutil (see build.sh).
import AppKit
let size: CGFloat = 1024
let img = NSImage(size: NSSize(width: size, height: size))
img.lockFocus()
let ctx = NSGraphicsContext.current!.cgContext
// Apple icon grid: 824×824 body centred on a 1024 canvas, continuous-corner radius ≈ 185
let body = CGRect(x: 100, y: 100, width: 824, height: 824)
let path = NSBezierPath(roundedRect: body, xRadius: 185, yRadius: 185)
// soft drop shadow
ctx.saveGState()
ctx.setShadow(offset: CGSize(width: 0, height: -12), blur: 28, color: NSColor.black.withAlphaComponent(0.28).cgColor)
NSColor.white.setFill(); path.fill()
ctx.restoreGState()
path.addClip()
let grad = NSGradient(colors: [NSColor(red: 1.00, green: 0.60, blue: 0.28, alpha: 1),
                               NSColor(red: 1.00, green: 0.33, blue: 0.42, alpha: 1),
                               NSColor(red: 0.78, green: 0.22, blue: 0.62, alpha: 1)])!
grad.draw(in: body, angle: -60)
// top glass highlight
let hl = NSGradient(colors: [NSColor.white.withAlphaComponent(0.28), NSColor.white.withAlphaComponent(0)])!
hl.draw(in: CGRect(x: 100, y: 560, width: 824, height: 364), angle: -90)
// film strip behind the scissors
let strip = NSBezierPath(roundedRect: CGRect(x: 230, y: 300, width: 564, height: 170), xRadius: 34, yRadius: 34)
NSColor.white.withAlphaComponent(0.22).setFill(); strip.fill()
for k in 0..<6 {
    let x = 262 + CGFloat(k) * 92
    NSColor.white.withAlphaComponent(0.55).setFill()
    NSBezierPath(roundedRect: CGRect(x: x, y: 430, width: 44, height: 22), xRadius: 6, yRadius: 6).fill()
    NSBezierPath(roundedRect: CGRect(x: x, y: 318, width: 44, height: 22), xRadius: 6, yRadius: 6).fill()
}
// scissors glyph
let cfg = NSImage.SymbolConfiguration(pointSize: 420, weight: .semibold)
if let sym = NSImage(systemSymbolName: "scissors", accessibilityDescription: nil)?.withSymbolConfiguration(cfg) {
    let tinted = NSImage(size: sym.size)
    tinted.lockFocus()
    sym.draw(at: .zero, from: .zero, operation: .sourceOver, fraction: 1)
    NSColor.white.set()
    NSRect(origin: .zero, size: sym.size).fill(using: .sourceAtop)
    tinted.unlockFocus()
    let w = sym.size.width, h = sym.size.height
    ctx.saveGState()
    ctx.setShadow(offset: CGSize(width: 0, height: -8), blur: 18, color: NSColor.black.withAlphaComponent(0.25).cgColor)
    tinted.draw(in: CGRect(x: (size - w) / 2, y: (size - h) / 2 + 40, width: w, height: h))
    ctx.restoreGState()
}
img.unlockFocus()
let rep = NSBitmapImageRep(data: img.tiffRepresentation!)!
try! rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: CommandLine.arguments[1]))
