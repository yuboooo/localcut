// Generates the app icon: swift Resources/make-icon.swift Resources/icon-1024.png, then iconutil (see build.sh).
// The mark is localcut's "▚" (as in the web app): two orange squares on the diagonal, on a warm off-white tile.
import AppKit
let size: CGFloat = 1024
let img = NSImage(size: NSSize(width: size, height: size))
img.lockFocus()
let ctx = NSGraphicsContext.current!.cgContext
let body = CGRect(x: 100, y: 100, width: 824, height: 824)           // Apple icon grid
let tile = NSBezierPath(roundedRect: body, xRadius: 185, yRadius: 185)
ctx.saveGState()
ctx.setShadow(offset: CGSize(width: 0, height: -10), blur: 24, color: NSColor.black.withAlphaComponent(0.22).cgColor)
NSColor(red: 0.975, green: 0.968, blue: 0.955, alpha: 1).setFill(); tile.fill()
ctx.restoreGState()
tile.addClip()
NSGradient(colors: [NSColor.white, NSColor(red: 0.95, green: 0.94, blue: 0.92, alpha: 1)])!.draw(in: body, angle: -90)
let orange = NSColor(red: 0.91, green: 0.455, blue: 0.231, alpha: 1)     // #e8743b, the web app's accent
let s: CGFloat = 262, gap: CGFloat = 0, cx = size / 2, cy = size / 2
let upperLeft = CGRect(x: cx - gap / 2 - s, y: cy + gap / 2, width: s, height: s)
let lowerRight = CGRect(x: cx + gap / 2, y: cy - gap / 2 - s, width: s, height: s)
ctx.saveGState()
ctx.setShadow(offset: CGSize(width: 0, height: -6), blur: 14, color: orange.withAlphaComponent(0.35).cgColor)
for r in [upperLeft, lowerRight] {
    let p = NSBezierPath(roundedRect: r, xRadius: 30, yRadius: 30)
    NSGradient(colors: [orange.blended(withFraction: 0.12, of: .white)!, orange])!.draw(in: p, angle: -90)
}
ctx.restoreGState()
img.unlockFocus()
let rep = NSBitmapImageRep(data: img.tiffRepresentation!)!
try! rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: CommandLine.arguments[1]))
