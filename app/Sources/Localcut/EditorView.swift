import SwiftUI
import AppKit

struct EditorView: View {
    @EnvironmentObject var store: Store
    let engine: PreviewEngine
    @State private var drawing = DrawingState()
    @State private var showExport = false
    @FocusState private var playerFocused: Bool

    var body: some View {
        HSplitView {
            ScriptView(engine: engine)
                .frame(minWidth: 280, idealWidth: 340, maxWidth: 480)

            VStack(spacing: 12) {
                if let s = store.state {
                    PlayerStage(engine: engine, plan: store.plan, canvas: s.project.canvas, drawing: $drawing)
                        .focusable()
                        .focusEffectDisabled()
                        .focused($playerFocused)
                        .onTapGesture { playerFocused = true }
                        // J / K / L and space only while no text field has focus (a focused field gets keys first)
                        .onKeyPress(characters: CharacterSet(charactersIn: "jklJKL ")) { press in
                            guard !drawing.active else { return .ignored }
                            switch press.characters.lowercased() {
                            case " ", "k": engine.toggle()
                            case "j": engine.step(-2)
                            case "l": engine.step(2)
                            default: return .ignored
                            }
                            return .handled
                        }
                        .overlay(alignment: .topLeading) {
                            if store.reviewing {
                                Label(store.showBefore ? "Before Claude's changes" : "With Claude's changes", systemImage: "sparkles")
                                    .font(.callout.weight(.medium)).padding(.horizontal, 12).padding(.vertical, 6)
                                    .background(.ultraThinMaterial, in: Capsule()).padding(12)
                            }
                        }
                    ChangeTimeline(engine: engine)
                    if store.reviewing { ReviewBar() }
                    AICard()
                    AskBar(engine: engine, drawing: $drawing, canvas: s.project.canvas)
                }
                if let e = store.error {
                    Label(e, systemImage: "exclamationmark.circle").font(.callout).foregroundStyle(.red)
                        .lineLimit(4).frame(maxWidth: .infinity, alignment: .leading)
                        .onTapGesture { store.error = nil }
                }
            }
            .padding(16)
            .frame(minWidth: 520, maxWidth: .infinity, maxHeight: .infinity)

            ClaudePanel(session: store.claude)
                .frame(minWidth: 300, idealWidth: 400, maxWidth: 640)
        }
        .toolbar { toolbar }
        .navigationTitle(store.state?.project.title ?? "localcut")
        .sheet(isPresented: $showExport) { ExportSheet().environmentObject(store) }
        .onAppear { playerFocused = true; store.writeContext(force: true) }
        .onChange(of: engine.currentSegment) { _, _ in store.writeContext() }
        .onChange(of: engine.isPlaying) { _, playing in if !playing { store.writeContext(force: true) } }
        .onChange(of: store.command) { _, c in
            guard let c else { return }
            store.command = nil
            switch c {
            case .export: if !store.showingProposal { showExport = true }
            case .draw: drawing.active ? (drawing = DrawingState()) : startDrawing()
            case .playPause: engine.toggle()
            case .back: engine.step(-2)
            case .forward: engine.step(2)
            }
        }
    }

    func startDrawing() {
        engine.pause()
        drawing = DrawingState(active: true, time: engine.time)
    }

    @ToolbarContentBuilder var toolbar: some ToolbarContent {
        ToolbarItem(placement: .navigation) {
            if let cuts = store.state?.project.cuts, cuts.count > 1 {
                Picker("Version", selection: Binding(get: { store.cut }, set: { c in Task { await store.switchCut(c) } })) {
                    ForEach(cuts, id: \.self) { Text($0.capitalized).tag($0) }
                }
                .pickerStyle(.segmented)
                .help("Versions of this film")
            }
        }
        ToolbarItemGroup(placement: .primaryAction) {
            if store.saving || engine.building { ProgressView().controlSize(.small) }
            Button { Task { await store.undo() } } label: { Label("Undo", systemImage: "arrow.uturn.backward") }
                .disabled(!store.canUndo || store.showingProposal).help("Undo (⌘Z)")
            Button { Task { await store.redo() } } label: { Label("Redo", systemImage: "arrow.uturn.forward") }
                .disabled(!store.canRedo || store.showingProposal).help("Redo (⇧⌘Z)")
            Menu {
                let mine = store.renders.filter { $0.cut == store.cut }.sorted { $0.mtime > $1.mtime }
                if mine.isEmpty { Text("Nothing exported yet") }
                ForEach(mine) { r in
                    Button("\(r.exported ? "★ " : "")\(r.label)") { NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: r.path)]) }
                }
                Divider()
                Button("Open exports folder") { store.revealExports() }
            } label: { Label("Exports", systemImage: "film.stack") }
            Button { showExport = true } label: { Label("Export", systemImage: "square.and.arrow.up") }
                .buttonStyle(.borderedProminent).help("Export (⌘E)")
                .disabled(store.showingProposal)
        }
    }
}

/// "Tell localcut what to change" — the one input. Pen = draw on the frame first.
struct AskBar: View {
    @EnvironmentObject var store: Store
    let engine: PreviewEngine
    @Binding var drawing: DrawingState
    let canvas: Canvas
    @State private var text = ""
    @FocusState private var focused: Bool

    var busy: Bool { !store.claude.running }

    var body: some View {
        HStack(spacing: 10) {
            Button { toggleDraw() } label: {
                Image(systemName: drawing.active ? "pencil.tip.crop.circle.fill" : "pencil.tip.crop.circle")
                    .font(.system(size: 22))
            }
            .buttonStyle(.plain)
            .foregroundStyle(drawing.active ? Color.accentColor : Color.secondary)
            .help("Draw on the frame (⌘D)")
            .accessibilityLabel(drawing.active ? "Stop drawing" : "Draw on the frame")
            .disabled(busy)
            if drawing.active {
                ColorDots(selection: $drawing.color)
                Button("Clear") { drawing.strokes = [] }.buttonStyle(.borderless).disabled(drawing.strokes.isEmpty)
            }
            HStack(spacing: 8) {
                if drawing.active { Text(timecode(drawing.time)).monospacedDigit().foregroundStyle(.secondary).font(.callout) }
                else { PlayheadLabel(engine: engine) }
                TextField(drawing.active ? "What should this become? e.g. “a thin white frame like a Xiaohongshu post”"
                                         : "Tell Claude what to change here — e.g. “cut this shorter”, “add a laugh reaction”",
                          text: $text)
                    .textFieldStyle(.plain)
                    .focused($focused)
                    .onSubmit(send)
                    .disabled(busy)
            }
            .padding(.horizontal, 14).padding(.vertical, 10)
            .background(.background, in: Capsule())
            .overlay(Capsule().strokeBorder(.quaternary))
            Button(action: send) { Image(systemName: "arrow.up.circle.fill").font(.system(size: 26)) }
                .buttonStyle(.plain).foregroundStyle(canSend ? Color.accentColor : Color.secondary.opacity(0.4))
                .disabled(!canSend)
                .accessibilityLabel("Send")
        }
    }

    var canSend: Bool { !busy && (!text.trimmingCharacters(in: .whitespaces).isEmpty || !drawing.strokes.isEmpty) }

    func toggleDraw() {
        if drawing.active { drawing = DrawingState() } else {
            engine.pause()
            drawing = DrawingState(active: true, time: engine.time)
        }
    }

    func send() {
        guard canSend else { return }
        let words = text.trimmingCharacters(in: .whitespaces)
        if drawing.active {
            let strokes = drawing.strokes, t = drawing.time
            let size = CGSize(width: canvas.width, height: canvas.height)
            Task {
                let frame = await engine.snapshot(at: t)
                let path = DrawingExport.write(frame: frame, strokes: strokes, size: size, editDir: store.editDir)
                store.tellClaude(words.isEmpty ? "Turn what I drew into a graphic on this shot." : words, drawing: path)
            }
            drawing = DrawingState()
        } else {
            store.tellClaude(words)
        }
        text = ""
    }
}

/// The playhead time — a leaf view, so only it redraws 30×/s.
struct PlayheadLabel: View {
    let engine: PreviewEngine
    var body: some View { Text(timecode(engine.time)).monospacedDigit().foregroundStyle(.secondary).font(.callout) }
}

struct ColorDots: View {
    @Binding var selection: Color
    let colors: [Color] = [.red, .white, .yellow, .blue]
    var body: some View {
        HStack(spacing: 6) {
            ForEach(colors, id: \.self) { c in
                Circle().fill(c).frame(width: 16, height: 16)
                    .overlay(Circle().strokeBorder(selection == c ? Color.accentColor : Color.black.opacity(0.2), lineWidth: selection == c ? 2.5 : 1))
                    .onTapGesture { selection = c }
            }
        }
    }
}

/// The AI's state: thinking → a suggestion to keep or not.
struct AICard: View {
    @EnvironmentObject var store: Store

    var body: some View {
        switch store.ai {
        case .idle:
            EmptyView()
        case .thinking(let what):
            HStack(spacing: 12) {
                ProgressView().controlSize(.small)
                VStack(alignment: .leading, spacing: 2) {
                    Text("Working on it…").font(.callout.weight(.semibold))
                    Text(what).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                }
                Spacer()
                Button("Cancel") { store.cancelAI() }.buttonStyle(.borderless)
            }
            .card()
        case .proposal:
            HStack(alignment: .center, spacing: 12) {
                Image(systemName: "sparkles").font(.title2).foregroundStyle(Color.accentColor)
                Text(store.proposal?.summary ?? "").font(.callout).fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 8)
                Button("Undo") { store.discardProposal() }.keyboardShortcut(.escape, modifiers: [])
                Button("Try again") { store.tryAgain() }
                Button("Keep") { Task { await store.keepProposal() } }.buttonStyle(.borderedProminent)
                    .keyboardShortcut(.return, modifiers: .command).help("Keep (⌘↩)")
            }
            .card()
        case .failed(let msg):
            HStack(spacing: 12) {
                Image(systemName: "exclamationmark.bubble").foregroundStyle(.orange)
                Text(msg).font(.callout).lineLimit(4)
                Spacer()
                Button("OK") { store.ai = .idle }
            }
            .card()
        }
    }
}

extension View {
    func card() -> some View {
        padding(.horizontal, 16).padding(.vertical, 12)
            .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).strokeBorder(.quaternary))
            .transition(.move(edge: .bottom).combined(with: .opacity))
    }
}

struct ExportSheet: View {
    @EnvironmentObject var store: Store
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text("Export").font(.title2.weight(.semibold))
            if store.exportDone == true {
                Label("Your video is ready in the exports folder, with a DaVinci Resolve timeline.", systemImage: "checkmark.circle.fill")
                    .foregroundStyle(.green)
            } else if store.exportDone == false {
                Label("Export stopped. The last lines below say why — your agent can fix it.", systemImage: "xmark.octagon.fill")
                    .foregroundStyle(.red)
            } else if store.exporting {
                HStack { ProgressView().controlSize(.small); Text("Making the full-quality video. This can take 10–30 minutes — you can keep editing other things.") }
            } else {
                Text("Makes the full-quality video of “\(store.cut)”, checks it, and puts it in the exports folder together with a timeline for DaVinci Resolve.")
                    .fixedSize(horizontal: false, vertical: true)
            }
            if !store.exportLog.isEmpty {
                ScrollView {
                    Text(store.exportLog.suffix(14).joined(separator: "\n"))
                        .font(.system(.caption, design: .monospaced)).foregroundStyle(.secondary)
                        .frame(maxWidth: .infinity, alignment: .leading).textSelection(.enabled)
                }
                .frame(height: 160)
                .padding(8).background(.quaternary.opacity(0.4), in: RoundedRectangle(cornerRadius: 8))
            }
            HStack {
                Spacer()
                if store.exportDone == true { Button("Show in Finder") { store.revealExports() } }
                Button(store.exporting ? "Hide" : "Close") { dismiss() }
                if !store.exporting && store.exportDone != true {
                    Button("Export") { Task { await store.export() } }.buttonStyle(.borderedProminent)
                }
            }
        }
        .padding(24)
        .frame(width: 560)
    }
}

struct WelcomeView: View {
    @EnvironmentObject var store: Store
    @State private var hovering = false

    var body: some View {
        VStack(spacing: 22) {
            Image(systemName: "film").font(.system(size: 46, weight: .light)).foregroundStyle(Color.accentColor)
            Text("localcut").font(.largeTitle.weight(.semibold))
            Text("Drop a project folder here, or pick one.").foregroundStyle(.secondary)
            Button("Open Folder…") { pick() }.buttonStyle(.borderedProminent).controlSize(.large)
            if !store.recent.isEmpty {
                VStack(alignment: .leading, spacing: 6) {
                    Text("Recent").font(.caption).foregroundStyle(.secondary)
                    ForEach(store.recent.prefix(6)) { p in
                        Button { Task { await store.open(p.edit_dir) } } label: {
                            HStack { Image(systemName: "folder"); Text(p.name) }.frame(maxWidth: 320, alignment: .leading)
                        }.buttonStyle(.borderless)
                    }
                }
            }
            if let e = store.error { Text(e).foregroundStyle(.red).font(.callout).multilineTextAlignment(.center).frame(maxWidth: 420) }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(hovering ? Color.accentColor.opacity(0.08) : Color.clear)
        .onDrop(of: [.fileURL], isTargeted: $hovering) { items in
            _ = items.first?.loadObject(ofClass: URL.self) { url, _ in
                if let url { Task { @MainActor in await store.open(url.path) } }
            }
            return true
        }
        .task { await store.loadRecent() }
    }

    func pick() {
        let p = NSOpenPanel()
        p.canChooseDirectories = true; p.canChooseFiles = false
        p.prompt = "Open"
        p.message = "Choose a footage folder (or its edit folder)"
        if p.runModal() == .OK, let u = p.url { Task { await store.open(u.path) } }
    }
}


/// Thin strip under the player: where the film is, and where Claude changed something (click to jump).
struct ChangeTimeline: View {
    @EnvironmentObject var store: Store
    let engine: PreviewEngine

    var body: some View {
        GeometryReader { geo in
            let total = max(0.1, store.plan?.total ?? engine.duration)
            ZStack(alignment: .leading) {
                Capsule().fill(.quaternary).frame(height: 6)
                PlayheadBar(engine: engine, total: total, width: geo.size.width)
                ForEach(store.review?.changes ?? []) { c in
                    if let t = c.t {
                        let w = max(4, (c.dur ?? 0) / total * geo.size.width)
                        RoundedRectangle(cornerRadius: 2)
                            .fill(ChangeStyle.color(c.kind).opacity(store.rejected.contains(c.id) ? 0.25 : 1))
                            .frame(width: w, height: 12)
                            .offset(x: min(geo.size.width - w, t / total * geo.size.width))
                            .onTapGesture { store.jump(to: c) }
                            .help("\(c.label): \(c.detail)")
                    }
                }
            }
            .frame(maxHeight: .infinity)
            .contentShape(Rectangle())
            .gesture(DragGesture(minimumDistance: 0).onEnded { v in
                engine.seek(max(0, min(1, v.location.x / geo.size.width)) * total)
            })
        }
        .frame(height: 14)
    }
}

struct PlayheadBar: View {
    let engine: PreviewEngine
    let total: Double
    let width: Double
    var body: some View {
        Capsule().fill(Color.accentColor.opacity(0.5))
            .frame(width: max(0, min(1, engine.time / total)) * width, height: 6)
    }
}

enum ChangeStyle {
    static func color(_ kind: String) -> Color {
        switch kind {
        case "added": return .green
        case "removed": return .red
        case "moved": return .purple
        case "trimmed": return .orange
        default: return .blue
        }
    }
    static func icon(_ kind: String) -> String {
        switch kind {
        case "added": return "plus.circle.fill"
        case "removed": return "minus.circle.fill"
        case "moved": return "arrow.up.arrow.down.circle.fill"
        case "trimmed": return "scissors.circle.fill"
        default: return "pencil.circle.fill"
        }
    }
}

/// Claude changed the cut list: compare, decide per shot (in the script), then apply.
struct ReviewBar: View {
    @EnvironmentObject var store: Store

    var body: some View {
        let n = store.review?.changes.count ?? 0
        let kept = n - store.rejected.count
        HStack(spacing: 12) {
            Image(systemName: "sparkles").foregroundStyle(Color.accentColor)
            VStack(alignment: .leading, spacing: 1) {
                Text("\(n) change\(n == 1 ? "" : "s") to review").font(.callout.weight(.semibold))
                Text("Click a change to play it · ✓ / ✕ each one in the script").font(.caption).foregroundStyle(.secondary)
            }
            Spacer(minLength: 8)
            Picker("", selection: Binding(get: { store.showBefore }, set: { v in Task { await store.setBefore(v) } })) {
                Text("Before").tag(true)
                Text("After").tag(false)
            }
            .pickerStyle(.segmented).frame(width: 140).labelsHidden()
            .help("Compare with the version before these changes")
            Button("Reject All") { Task { await store.finishReview(rejectAll: true) } }
            Button(kept == n ? "Accept All" : "Apply (\(kept) of \(n))") { Task { await store.finishReview() } }
                .buttonStyle(.borderedProminent)
                .keyboardShortcut(.return, modifiers: .command)
        }
        .card()
    }
}
