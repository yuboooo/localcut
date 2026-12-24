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

/// The film as it will be exported (LocalcutEngine draws every frame: picture, colour, graphics, subtitles).
struct PlayerStage: View {
    @EnvironmentObject private var store: Store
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
                if let message = engine.loadError ?? (plan == nil ? store.state?.problems.first : nil) {
                    VStack(spacing: 10) {
                        Label("Preview unavailable", systemImage: "exclamationmark.triangle")
                            .font(.headline)
                        Text(message).font(.callout).multilineTextAlignment(.center).lineLimit(4)
                        Button("Retry Preview") {
                            Task { await store.reloadKeepingPlace() }
                        }
                        .disabled(engine.building || store.saving)
                    }
                    .foregroundStyle(.white).padding()
                } else {
                    AVPlayerViewRep(player: engine.player)
                }
                // graphics, subtitles and captions are part of every frame (LocalcutEngine) — exactly as exported
                ZStack {
                    if drawing.active { DrawingCanvas(state: $drawing) }
                }
                .frame(width: fitted.width, height: fitted.height)
                .allowsHitTesting(drawing.active)
                if engine.fast {                                    // Space held: 2×
                    Text("2×").font(.system(size: 15, weight: .semibold, design: .rounded)).foregroundStyle(.white)
                        .padding(.horizontal, 10).padding(.vertical, 5)
                        .background(.black.opacity(0.55), in: Capsule())
                        .padding(14)
                        .frame(width: fitted.width, height: fitted.height, alignment: .topTrailing)
                        .transition(.opacity)
                        .allowsHitTesting(false)
                }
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
