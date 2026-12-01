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
    var cornerRadius: CGFloat = 14
    var fullScreenButton = true
    @State private var hover = false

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
                if fullScreenButton && !drawing.active {
                    // inside the picture, so moving onto the button never counts as leaving the film
                    FullScreenButton(shown: hover)
                        .frame(width: fitted.width, height: fitted.height, alignment: .bottomTrailing)
                }
            }
            .onHover { hover = $0 }
        }
        .aspectRatio(canvas.width / canvas.height, contentMode: .fit)
        .clipShape(RoundedRectangle(cornerRadius: cornerRadius, style: .continuous))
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
        if let images = plan?.caption_images { rendered(images) } else { drawn }
    }

    /// The export's own subtitles (libass images) — what you see is what the film will have.
    func rendered(_ images: [CaptionImage]) -> some View {
        let time = engine.time
        let active = images.filter { time >= $0.start && time < $0.end }
        return ZStack {
            ForEach(active, id: \.self) { e in
                let rel = time - e.start
                if let k = e.keys.last(where: { $0.t <= rel + 0.001 }) ?? e.keys.first,
                   let img = ImageStore.shared.cachedOrDecode(k.path, maxPixel: 1920) {
                    Image(decorative: img, scale: 1).resizable().scaledToFit()
                }
            }
        }
        .allowsHitTesting(false)
        .onChange(of: images, initial: true) { _, imgs in
            ImageStore.shared.preload(imgs.compactMap { $0.keys.first?.path }, maxPixel: 1920)
        }
    }

    /// Fallback when the backend couldn't render them: an approximation drawn by the app.
    @ViewBuilder var drawn: some View {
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
                    // a long sequence can be evicted from the cache: decode the frame on a miss instead of skipping it
                    if let img = ImageStore.shared.cachedOrDecode(o.frames[k], maxPixel: Self.maxPixel) {
                        Image(decorative: img, scale: 1).resizable().scaledToFit()
                    }
                }
            }
        }
        .allowsHitTesting(false)
        .onChange(of: plan?.overlays ?? [], initial: true) { _, ovs in
            // only the first frames of each overlay: preloading every frame of long sequences overflows the cache
            // and evicts the frames that are about to play
            ImageStore.shared.preload(ovs.flatMap { $0.frames.prefix(24) }, maxPixel: Self.maxPixel)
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

/// The ⤢ button in the film's corner: appears while the pointer is over the film (also in the transport row, ⇧⌘F).
/// A dark translucent disc with a white glyph — readable on any picture.
struct FullScreenButton: View {
    @EnvironmentObject var store: Store
    let shown: Bool
    @State private var pressed = false
    var body: some View {
        Button { store.setTheater(true) } label: {
            Image(systemName: "arrow.up.left.and.arrow.down.right")
                .font(.system(size: 15, weight: .semibold))
                .foregroundStyle(.white)
                .frame(width: 36, height: 36)
                .background(Circle().fill(.black.opacity(0.55)))
                .overlay(Circle().strokeBorder(.white.opacity(0.18), lineWidth: 1))
                .contentShape(Circle())
        }
        .buttonStyle(.plain)
        .padding(12)
        .opacity(shown ? 1 : 0)
        .allowsHitTesting(shown)
        .animation(.easeOut(duration: 0.15), value: shown)
        .help("Full-screen preview (⇧⌘F)")
        .accessibilityLabel("Full-screen preview")
    }
}

/// Full-screen preview: just the film on black. Controls fade in when the pointer moves and hide after a moment.
/// Space / K play-pause, J / L ±2 s, ← / → ±5 s, Esc or F leaves.
struct TheaterView: View {
    @EnvironmentObject var store: Store
    let engine: PreviewEngine
    let plan: Plan?
    let canvas: CanvasSize
    @State private var noDrawing = DrawingState()
    @State private var controls = true
    @State private var hideTask: Task<Void, Never>?
    @FocusState private var focused: Bool

    var body: some View {
        ZStack {
            Color.black
            PlayerStage(engine: engine, plan: plan, canvas: canvas, drawing: $noDrawing, cornerRadius: 0, fullScreenButton: false)
        }
        .contentShape(Rectangle())
        .onTapGesture { engine.toggle(); poke() }
        .overlay(alignment: .bottom) {
            if controls {
                TheaterControls(engine: engine) { store.setTheater(false) }
                    .frame(maxWidth: 720)
                    .padding(.horizontal, 40).padding(.bottom, 36)
                    .transition(.opacity.combined(with: .move(edge: .bottom)))
                    .onHover { h in if h { hideTask?.cancel() } else { poke() } }
            }
        }
        .onContinuousHover { _ in poke() }
        .pointerVisibility(controls ? .automatic : .hidden)
        .focusable().focusEffectDisabled().focused($focused)
        .onKeyPress(characters: CharacterSet(charactersIn: "kjlfKJLF")) { p in
            switch p.characters.lowercased() {
            case "k": engine.toggle()
            case "j": engine.step(-2)
            case "l": engine.step(2)
            case "f": store.setTheater(false)
            default: return .ignored
            }
            poke(); return .handled
        }
        .onKeyPress(.leftArrow) { engine.step(-5); poke(); return .handled }
        .onKeyPress(.rightArrow) { engine.step(5); poke(); return .handled }
        .onExitCommand { store.setTheater(false) }
        .onAppear { focused = true; poke() }
        .onDisappear { hideTask?.cancel() }
    }

    func poke() {
        if !controls { withAnimation(.smooth(duration: 0.2)) { controls = true } }
        hideTask?.cancel()
        hideTask = Task {
            try? await Task.sleep(for: .seconds(2.5))
            guard !Task.isCancelled, engine.isPlaying else { return }
            withAnimation(.smooth(duration: 0.4)) { controls = false }
        }
    }
}

struct TheaterControls: View {
    let engine: PreviewEngine
    let exit: () -> Void
    var body: some View {
        HStack(spacing: 14) {
            Button { engine.toggle() } label: {
                Image(systemName: engine.isPlaying ? "pause.fill" : "play.fill").font(.title2).frame(width: 28)
            }
            .help(engine.isPlaying ? "Pause (Space)" : "Play (Space)")
            TheaterScrubber(engine: engine)
            Button(action: exit) { Image(systemName: "arrow.down.right.and.arrow.up.left").font(.title3) }
                .help("Exit full screen (Esc)")
        }
        .buttonStyle(.borderless)
        .foregroundStyle(.white)
        .padding(.horizontal, 18).padding(.vertical, 12)
        .glassEffect(.regular, in: .capsule)
        .environment(\.colorScheme, .dark)
    }
}

/// Time + a scrub bar — a leaf, so only it redraws with the playhead.
struct TheaterScrubber: View {
    let engine: PreviewEngine
    @State private var dragging: Double?
    var body: some View {
        let total = max(0.01, engine.duration)
        let t = dragging ?? engine.time
        HStack(spacing: 12) {
            Text(timecode(t)).monospacedDigit().font(.callout)
            GeometryReader { g in
                let w = g.size.width, f = min(1, max(0, t / total))
                ZStack(alignment: .leading) {
                    Capsule().fill(.white.opacity(0.25)).frame(height: 5)
                    Capsule().fill(.white).frame(width: max(5, w * f), height: 5)
                    Circle().fill(.white).frame(width: 13, height: 13).offset(x: w * f - 6.5)
                        .opacity(dragging != nil ? 1 : 0.9)
                }
                .frame(maxHeight: .infinity)
                .contentShape(Rectangle())
                .gesture(DragGesture(minimumDistance: 0)
                    .onChanged { v in let nt = min(total, max(0, v.location.x / w * total)); dragging = nt; engine.seek(nt) }
                    .onEnded { _ in dragging = nil })
            }
            .frame(height: 22)
            Text(timecode(total)).monospacedDigit().font(.callout).foregroundStyle(.white.opacity(0.7))
        }
    }
}
