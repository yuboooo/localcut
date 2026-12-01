import SwiftUI
import AVKit

struct AVPlayerViewRep: NSViewRepresentable {
    let player: AVPlayer
    func makeNSView(context: Context) -> AVPlayerView {
        let v = AVPlayerView()
        v.player = player
        v.controlsStyle = .none                    // an editor, not a player: transport lives in the timeline bar
        v.showsFullScreenToggleButton = false
        v.videoGravity = .resizeAspect
        return v
    }
    func updateNSView(_ v: AVPlayerView, context: Context) { if v.player !== player { v.player = player } }
}

/// The video with everything the final render will burn in, drawn live: subtitles, title cards, graphics.
struct PlayerStage: View {
    let engine: PreviewEngine
    let plan: Plan?
    let canvas: CanvasSize
    @Binding var drawing: DrawingState

    var body: some View {
        GeometryReader { geo in
            let fitted = fitSize(geo.size)
            ZStack {
                Color.black
                AVPlayerViewRep(player: engine.player)
                ZStack {
                    GraphicsLayer(plan: plan, engine: engine)
                    CaptionLayer(plan: plan, engine: engine, scale: fitted.width / canvas.width)
                    if drawing.active { DrawingCanvas(state: $drawing) }
                }
                .frame(width: fitted.width, height: fitted.height)
                .allowsHitTesting(drawing.active)
            }
        }
        .aspectRatio(canvas.width / canvas.height, contentMode: .fit)
        .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
    }

    func fitSize(_ s: CGSize) -> CGSize {
        let r = canvas.width / canvas.height
        return s.width / s.height > r ? CGSize(width: s.height * r, height: s.height) : CGSize(width: s.width, height: s.width / r)
    }
}

struct CaptionLayer: View {
    let plan: Plan?
    let engine: PreviewEngine                 // read `time` here so only this layer redraws every frame
    let scale: Double

    var body: some View {
        let time = engine.time
        let subs = (plan?.ranges ?? []).flatMap { $0.subs }.filter { time >= $0.t0 && time < $0.t1 }
        let caps = (plan?.captions ?? []).filter { time >= $0.start && time < $0.end }
        ZStack {
            ForEach(caps, id: \.self) { c in
                let big = ["Title", "Day", "Genre", "End", "Quote"].contains(c.style)
                Text(plainCaption(c.text))
                    .font(.system(size: (big ? 64 : 40) * scale, weight: big ? .bold : .semibold))
                    .multilineTextAlignment(.center)
                    .foregroundStyle(.white)
                    .shadow(color: .black.opacity(0.6), radius: 6 * scale)
                    .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: c.style == "Sub" ? .bottom : .center)
                    .padding(.bottom, 60 * scale)
            }
            if let s = subs.first {
                VStack(spacing: 4 * scale) {
                    if !s.zh.isEmpty { Text(s.zh).font(.system(size: 46 * scale, weight: .semibold)) }
                    if !s.en.isEmpty { Text(s.en).font(.system(size: 30 * scale, weight: .medium)).opacity(0.92) }
                }
                .multilineTextAlignment(.center)
                .foregroundStyle(.white)
                .shadow(color: .black.opacity(0.75), radius: 4 * scale)
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .bottom)
                .padding(.bottom, 48 * scale)
                .padding(.horizontal, 80 * scale)
            }
        }
        .allowsHitTesting(false)
    }
}

/// Graphics overlays: a PNG, or PNG frames played at the overlay's fps. Frames are decoded ahead of time
/// (ImageStore.preload); the body only looks them up.
struct GraphicsLayer: View {
    let plan: Plan?
    let engine: PreviewEngine
    static let maxPixel = 1280

    var body: some View {
        let time = engine.time
        let active = (plan?.overlays ?? []).filter { time >= $0.start_in_output && time < $0.start_in_output + $0.duration }
        ZStack {
            ForEach(active, id: \.self) { o in
                if !o.frames.isEmpty {
                    let k = min(o.frames.count - 1, max(0, Int((time - o.start_in_output) * o.fps)))
                    if let img = ImageStore.shared.cached(o.frames[k], maxPixel: Self.maxPixel) {
                        Image(decorative: img, scale: 1).resizable().scaledToFit()
                    }
                }
            }
        }
        .allowsHitTesting(false)
        .onChange(of: plan?.overlays ?? [], initial: true) { _, ovs in
            ImageStore.shared.preload(ovs.flatMap { $0.frames }, maxPixel: Self.maxPixel)
        }
    }
}


/// While an edge is dragged: the outgoing and incoming frames side by side, updating live.
struct TrimTwoUp: View {
    let preview: TrimPreview
    var body: some View {
        HStack(spacing: 2) {
            pane(preview.leftPath, preview.leftTime, preview.leftLabel, active: preview.draggingLeft)
            pane(preview.rightPath, preview.rightTime, preview.rightLabel, active: !preview.draggingLeft)
        }
        .background(.black)
    }

    func pane(_ path: String?, _ t: Double, _ label: String, active: Bool) -> some View {
        ZStack(alignment: .bottom) {
            Color.black
            if let path { LiveFrame(path: path, time: t) }
            VStack(spacing: 2) {
                Text(label).font(.caption.weight(.semibold))
                Text(String(format: "%d:%05.2f", Int(t) / 60, t.truncatingRemainder(dividingBy: 60))).font(.caption.monospacedDigit())
            }
            .padding(.horizontal, 10).padding(.vertical, 5)
            .background(active ? AnyShapeStyle(Color.yellow) : AnyShapeStyle(.black.opacity(0.55)), in: Capsule())
            .foregroundStyle(active ? .black : .white)
            .padding(10)
        }
        .overlay(RoundedRectangle(cornerRadius: 2).strokeBorder(active ? Color.yellow : .clear, lineWidth: 2))
    }
}

struct LiveFrame: View {
    let path: String
    let time: Double
    @State private var image: CGImage?
    var body: some View {
        ZStack {                                  // never empty: an empty view would never run its .task
            Color.black
            if let image { Image(decorative: image, scale: 1).resizable().aspectRatio(contentMode: .fit) }
        }
        .task(id: "\(path)|\(Int((time * 30).rounded()))") {
            if let img = await FrameFetcher.shared.frame(path, at: time) { image = img }
        }
    }
}
