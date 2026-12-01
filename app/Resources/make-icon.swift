// Generates the app icon: swift Resources/make-icon.swift Resources/icon-1024.png, then iconutil (see build.sh).
// The mark: a piece of film cut in two — two cream frames, pulled apart along a slanted cut, with a thin orange
// line in the gap. Flat, on a dark ink tile.
import AppKit

func c(_ hex: UInt32, _ a: CGFloat = 1) -> NSColor {
    NSColor(red: CGFloat((hex >> 16) & 255) / 255, green: CGFloat((hex >> 8) & 255) / 255, blue: CGFloat(hex & 255) / 255, alpha: a)
}
let size: CGFloat = 1024
let body = CGRect(x: 100, y: 100, width: 824, height: 824)           // Apple icon grid
let sRGB = CGColorSpace(name: CGColorSpace.sRGB)!

let img = NSImage(size: NSSize(width: size, height: size))
img.lockFocus()
let ctx = NSGraphicsContext.current!.cgContext

// tile
let tile = NSBezierPath(roundedRect: body, xRadius: 185, yRadius: 185)
ctx.saveGState()
ctx.setShadow(offset: CGSize(width: 0, height: -16), blur: 34, color: NSColor.black.withAlphaComponent(0.35).cgColor)
NSColor.black.setFill(); tile.fill()
ctx.restoreGState()
ctx.saveGState()
tile.addClip()
let bg = CGGradient(colorsSpace: sRGB, colors: [c(0x2C2E37).cgColor, c(0x121318).cgColor] as CFArray, locations: nil)!
ctx.drawLinearGradient(bg, start: CGPoint(x: 200, y: 924), end: CGPoint(x: 824, y: 100), options: [])

// one half of the film: body minus a frame window minus two sprocket holes per row.
// Local coords: the cut runs through the origin, leaning by `slant`; the half extends toward `side` (−1 / +1).
let w: CGFloat = 300, h: CGFloat = 300, slant: CGFloat = 0.28
func half(_ side: CGFloat) -> NSBezierPath {
    let p = NSBezierPath()
    let r = h * 0.1, outer = side * w, top = h / 2, bot = -h / 2
    p.move(to: CGPoint(x: slant * bot, y: bot))
    p.line(to: CGPoint(x: outer - side * r, y: bot))
    p.curve(to: CGPoint(x: outer, y: bot + r), controlPoint1: CGPoint(x: outer, y: bot), controlPoint2: CGPoint(x: outer, y: bot))
    p.line(to: CGPoint(x: outer, y: top - r))
    p.curve(to: CGPoint(x: outer - side * r, y: top), controlPoint1: CGPoint(x: outer, y: top), controlPoint2: CGPoint(x: outer, y: top))
    p.line(to: CGPoint(x: slant * top, y: top))
    p.close()
    let m = h * 0.2, fh = h - 2 * m - h * 0.06
    let inner = slant * h / 2 + h * 0.09
    let fx0 = side > 0 ? inner : -w + h * 0.09
    p.append(NSBezierPath(roundedRect: CGRect(x: fx0, y: -fh / 2, width: w - inner - h * 0.09, height: fh), xRadius: h * 0.07, yRadius: h * 0.07))
    let hw = h * 0.11, hh = h * 0.075, holes = 2
    let span = w - inner - h * 0.12
    for k in 0..<holes {
        let x = (side > 0 ? inner + h * 0.03 : -w + h * 0.09) + span * (CGFloat(k) + 0.5) / CGFloat(holes) - hw / 2
        for y in [top - m / 2 - hh / 2 - h * 0.01, bot + m / 2 - hh / 2 + h * 0.01] {
            p.append(NSBezierPath(roundedRect: CGRect(x: x, y: y, width: hw, height: hh), xRadius: hh * 0.35, yRadius: hh * 0.35))
        }
    }
    p.windingRule = .evenOdd
    return p
}

let gap: CGFloat = 64, drop: CGFloat = 22
ctx.translateBy(x: size / 2, y: size / 2)
ctx.rotate(by: 0.2)
for side in [-1.0, 1.0] as [CGFloat] {
    ctx.saveGState()
    ctx.translateBy(x: side * gap / 2, y: -side * drop / 2)
    ctx.setShadow(offset: CGSize(width: 0, height: -10), blur: 24, color: NSColor.black.withAlphaComponent(0.3).cgColor)
    c(0xFBF1E6).setFill(); half(side).fill()
    ctx.restoreGState()
}
// the cut
let reach = h * 0.62
let line = NSBezierPath()
line.move(to: CGPoint(x: -slant * reach, y: -reach)); line.line(to: CGPoint(x: slant * reach, y: reach))
line.lineWidth = 9; line.lineCapStyle = .round
c(0xFF8A4A).setStroke(); line.stroke()
ctx.restoreGState()

// rim light
let rim = NSBezierPath(roundedRect: body.insetBy(dx: 1.5, dy: 1.5), xRadius: 184, yRadius: 184)
rim.lineWidth = 3; c(0xFFFFFF, 0.14).setStroke(); rim.stroke()
img.unlockFocus()

let rep = NSBitmapImageRep(data: img.tiffRepresentation!)!
try! rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: CommandLine.arguments[1]))
