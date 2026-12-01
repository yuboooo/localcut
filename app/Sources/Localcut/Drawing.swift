import SwiftUI
import AppKit

struct Stroke: Hashable {
    var points: [CGPoint]          // normalized 0…1 (origin top-left)
    var color: Color
    var width: CGFloat             // relative to frame width
}

struct DrawingState {
    var active = false
    var strokes: [Stroke] = []
    var current: Stroke?
    var color: Color = .red
    var time: Double = 0
}

/// Draw on the paused frame: the drawing plus a few words become the instruction for the AI editor.
struct DrawingCanvas: View {
    @Binding var state: DrawingState

    var body: some View {
        GeometryReader { geo in
            SwiftUI.Canvas { ctx, size in
                for s in state.strokes + (state.current.map { [$0] } ?? []) {
                    var path = Path()
                    for (k, p) in s.points.enumerated() {
                        let q = CGPoint(x: p.x * size.width, y: p.y * size.height)
                        k == 0 ? path.move(to: q) : path.addLine(to: q)
                    }
                    ctx.stroke(path, with: .color(s.color), style: StrokeStyle(lineWidth: s.width * size.width, lineCap: .round, lineJoin: .round))
                }
            }
            .contentShape(Rectangle())
            .gesture(DragGesture(minimumDistance: 0)
                .onChanged { v in
                    let p = CGPoint(x: v.location.x / geo.size.width, y: v.location.y / geo.size.height)
                    if state.current == nil { state.current = Stroke(points: [p], color: state.color, width: 0.006) }
                    else { state.current?.points.append(p) }
                }
                .onEnded { _ in
                    if let c = state.current { state.strokes.append(c) }
                    state.current = nil
                })
            .overlay(alignment: .top) {
                Text("Draw on the frame — circle, outline, sketch what you want")
                    .font(.callout).padding(.horizontal, 12).padding(.vertical, 6)
                    .background(.ultraThinMaterial, in: Capsule())
                    .padding(.top, 12)
                    .allowsHitTesting(false)
            }
        }
        .background(Color.black.opacity(0.001))
    }
}

enum DrawingExport {
    /// Frame + strokes → PNG file the AI editor can read.
    static func write(frame: CGImage?, strokes: [Stroke], size: CGSize, editDir: String? = nil) -> String? {
        let w = Int(size.width), h = Int(size.height)
        guard let ctx = CGContext(data: nil, width: w, height: h, bitsPerComponent: 8, bytesPerRow: 0,
                                  space: CGColorSpace(name: CGColorSpace.sRGB)!,
                                  bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { return nil }
        ctx.setFillColor(NSColor.black.cgColor)
        ctx.fill(CGRect(x: 0, y: 0, width: w, height: h))
        if let frame { ctx.draw(frame, in: CGRect(x: 0, y: 0, width: w, height: h)) }
        ctx.setLineCap(.round); ctx.setLineJoin(.round)
        for s in strokes where s.points.count > 0 {
            ctx.setStrokeColor(NSColor(s.color).cgColor)
            ctx.setLineWidth(s.width * size.width)
            ctx.beginPath()
            for (k, p) in s.points.enumerated() {
                let q = CGPoint(x: p.x * size.width, y: (1 - p.y) * size.height)
                k == 0 ? ctx.move(to: q) : ctx.addLine(to: q)
            }
            if s.points.count == 1 { ctx.addLine(to: CGPoint(x: s.points[0].x * size.width + 0.5, y: (1 - s.points[0].y) * size.height)) }
            ctx.strokePath()
        }
        guard let img = ctx.makeImage() else { return nil }
        let rep = NSBitmapImageRep(cgImage: img)
        guard let data = rep.representation(using: .png, properties: [:]) else { return nil }
        // inside the project (work/app/drawings/) so Claude, working in the project folder, can open it
        let dir = editDir.map { URL(fileURLWithPath: $0).appendingPathComponent("work/app/drawings") } ?? FileManager.default.temporaryDirectory
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let url = dir.appendingPathComponent("drawing-\(Int(Date().timeIntervalSince1970)).png")
        do { try data.write(to: url); return url.path } catch { return nil }
    }
}
