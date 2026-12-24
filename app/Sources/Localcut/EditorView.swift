import SwiftUI
import AppKit
import LocalcutEngine

/// The editing window (macOS 26): script as the sidebar, the film in the middle, the agent as the inspector.
/// The toolbar gets Liquid Glass from the system. Custom glass is reserved for the floating
/// control layer over the content (review + "tell the agent").
struct EditorView: View {
    @EnvironmentObject var store: Store
    let engine: PreviewEngine
    @State private var drawing = DrawingState()
    @State private var showExport = false
    @State private var showClaude = UserDefaults.standard.bool(forKey: "showClaude")
    @State private var narrow = false
    @State private var showScript = true
    private let previewInset: CGFloat = 16
    @State private var scriptWidth: CGFloat = 288
    @State private var titleOrigin: CGFloat?
    @State private var titleReady = false
    private var scriptVisible: Bool { showScript && !(narrow && showClaude) }
    @State private var pps: Double = 14                  // timeline zoom (pixels per second)
    @FocusState private var playerFocused: Bool

    var body: some View {
        // Native splitters keep both panels resizable without adding their widths to the window.
        HSplitView {
            if scriptVisible {
                ScriptView(engine: engine)
                    .frame(minWidth: 270, idealWidth: 288, maxWidth: narrow ? 316 : 360, maxHeight: .infinity)
                    .onGeometryChange(for: CGFloat.self) { $0.size.width } action: { scriptWidth = $0 }
            }
            detail
                .frame(minWidth: 360, maxWidth: .infinity, maxHeight: .infinity)
                .clipped()
                .layoutPriority(1)
            if showClaude {
                AgentPanel(session: store.agent, agents: store.agents)
                    .frame(minWidth: 300, idealWidth: 352, maxWidth: narrow ? 352 : 460, maxHeight: .infinity)
            }
        }
        .toolbar { toolbar }
        .onChange(of: store.state?.project.title, initial: true) { _, title in
            guard let window = AppDelegate.shared?.window else { return }
            window.titleVisibility = .hidden
            window.title = title ?? "localcut"
        }
        .onDisappear {
            AppDelegate.shared?.window?.titleVisibility = .visible
            AppDelegate.shared?.window?.title = "localcut"
        }
        .onReceive(NotificationCenter.default.publisher(for: NSWindow.didExitFullScreenNotification)) { _ in
            if store.theater { store.setTheater(false) }                     // left full screen with the green button / ⌃⌘F
        }
        .onGeometryChange(for: Bool.self) { $0.size.width < 1180 } action: { narrow = $0 }
        // The composer works even with the inspector collapsed.
        .task(id: store.editDir) {
            if !store.agents.checked { await store.agents.detect() }
            guard !Task.isCancelled else { return }
            connectAgent()
        }
        .onChange(of: store.agents.agent(for: store.editDir)) { _, _ in connectAgent() }
        .onChange(of: store.agent.exitNote) { _, note in if note != nil { showClaude = true } }
        .sheet(isPresented: $showExport) { ExportSheet().environmentObject(store) }
        .sheet(isPresented: $store.showSettings) { SettingsSheet().environmentObject(store) }
        .sheet(isPresented: $store.showNotebook) { EditingNotebook().environmentObject(store) }
        .sheet(isPresented: $store.showStyleLibrary) { StyleLibrary().environmentObject(store) }
        .onAppear { playerFocused = true; store.writeContext(force: true) }
        .onChange(of: drawing.active) { _, on in store.drawingActive = on }
        .onChange(of: engine.currentSegment) { _, _ in store.writeContext() }
        .onChange(of: engine.isPlaying) { _, playing in if !playing { store.writeContext(force: true) } }
        .onChange(of: store.command) { _, c in
            guard let c else { return }
            store.command = nil
            switch c {
            case .theater: store.setTheater(!store.theater)
            case .hideClaude: showClaude = false
            case .export: showExport = true
            case .draw: drawing.active ? (drawing = DrawingState()) : startDrawing()
            case .playPause: engine.toggle()
            case .back: engine.step(-2)
            case .forward: engine.step(2)
            case .toggleClaude: toggleAgent()
            case .toggleScript: toggleScript()
            case .showClaude: showClaude = true
            case .split: Task { await store.splitAtPlayhead() }
            case .zoomIn: pps = min(200, pps * 1.4)
            case .zoomOut: pps = max(2, pps / 1.4)
            }
        }
    }

    private func connectAgent() {
        guard let dir = store.editDir, store.agents.checked else { return }
        guard let kind = store.agents.agent(for: dir) else { showClaude = true; return }
        store.agent.start(kind, in: dir)
    }

    private func toggleAgent() {
        showClaude.toggle()
        if ProcessInfo.processInfo.environment["LOCALCUT_SELFTEST"] == nil && !Demo.active {
            UserDefaults.standard.set(showClaude, forKey: "showClaude")
        }
    }

    private func toggleScript() {
        if narrow && showClaude {
            showClaude = false
            showScript = true
        } else {
            showScript.toggle()
        }
    }

    var detail: some View {
        VStack(spacing: 0) {
            VStack(spacing: 10) {
                if let s = store.state {
                    PlayerStage(engine: engine, plan: store.plan, canvas: s.project.canvas, drawing: $drawing)
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                        .focusable()
                        .focusEffectDisabled()
                        .focused($playerFocused)
                        .onTapGesture { focusPlayer() }
                        .onKeyPress(characters: CharacterSet(charactersIn: "jklJKL?")) { press in
                            guard !drawing.active else { return .ignored }
                            switch press.characters.lowercased() {
                            case "k": engine.toggle()
                            case "?": store.showShortcuts = true
                            case "j": engine.step(-2)
                            case "l": engine.step(2)
                            default: return .ignored
                            }
                            return .handled
                        }
                        .onKeyPress(keys: [.leftArrow, .rightArrow, .delete, .deleteForward]) { press in
                            guard !drawing.active else { return .ignored }
                            let frames = press.modifiers.contains(.shift) ? 10.0 : 1.0
                            switch press.key {
                            case .leftArrow: engine.step(-frames / 30)
                            case .rightArrow: engine.step(frames / 30)
                            default:
                                if let i = store.selection, !store.reviewing { Task { await store.delete(i) } }
                            }
                            return .handled
                        }
                        .overlay { if let tp = store.trimPreview { TrimTwoUp(preview: tp).clipShape(.rect(cornerRadius: 14)) } }
                        .overlay(alignment: .topLeading) {
                            if store.reviewing {
                                Text(store.showBefore ? "Before" : "After")
                                    .font(.callout.weight(.semibold))
                                    .padding(.horizontal, 12).padding(.vertical, 6)
                                    .glassEffect(.regular, in: .capsule)
                                    .padding(12)
                            }
                        }
                    FloatingControls(engine: engine, drawing: $drawing, canvas: s.project.canvas)
                }
                if let e = store.error {
                    Label(e, systemImage: "exclamationmark.circle").font(.callout).foregroundStyle(.red)
                        .lineLimit(3).frame(maxWidth: .infinity, alignment: .leading)
                        .onTapGesture { store.error = nil }
                }
            }
            .padding(.horizontal, previewInset).padding(.vertical, 10)

            Divider()
            VStack(spacing: 6) {
                TransportBar(engine: engine, pps: $pps)
                    .onGeometryChange(for: Int.self) { Int($0.size.width) } action: { width in
                        if ProcessInfo.processInfo.environment["LOCALCUT_SELFTEST_DESIGN"] != nil { trace("workspace transport width=\(width) agent=\(showClaude) narrow=\(narrow)") }
                    }
                TimelineView(engine: engine, pps: $pps)
            }
            .padding(.horizontal, 12).padding(.top, 8).padding(.bottom, 10)
            .background(.background.secondary)
            // clicking or scrubbing the timeline means "the film": Space / J K L go to the player, not the agent panel
            .simultaneousGesture(DragGesture(minimumDistance: 0).onEnded { _ in focusPlayer() })
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    /// Take keyboard focus from wherever it is (e.g. the agent's terminal) and give it to the player.
    func focusPlayer() {
        NSApp.keyWindow?.makeFirstResponder(nil)            // the terminal (an AppKit view) lets go of the keys
        playerFocused = false
        DispatchQueue.main.async { playerFocused = true }
    }

    func startDrawing() {
        engine.pause()
        drawing = DrawingState(active: true, time: engine.time)
    }

    @ToolbarContentBuilder var toolbar: some ToolbarContent {
        ToolbarItem(placement: .navigation) {
            Button { toggleScript() } label: { Label("Script", systemImage: "sidebar.leading") }
                .help("Show or hide script (⌃⌘S)")
        }.sharedBackgroundVisibility(.hidden)
        ToolbarItem(placement: .navigation) {
            HStack(spacing: 0) {
                ProjectMenu(compact: narrow)
                    .padding(.leading, scriptVisible ? max(0, scriptWidth + 1 + previewInset - (titleOrigin ?? 0)) : 6)
            }
            .background(TitleOrigin(x: $titleOrigin))
            // Keep the menu in layout while AppKit resolves the initial toolbar inset.
            .opacity(titleReady || !scriptVisible ? 1 : 0)
            .allowsHitTesting(titleReady || !scriptVisible)
            .task(id: titleOrigin) {
                guard !titleReady, titleOrigin != nil else { return }
                try? await Task.sleep(for: .milliseconds(50))
                if !Task.isCancelled { titleReady = true }
            }
        }.sharedBackgroundVisibility(.hidden)
        ToolbarItem(placement: .status) { PrepStatus() }
        ToolbarSpacer(.flexible, placement: .primaryAction)
        ToolbarItemGroup(placement: .primaryAction) {
            if store.saving || engine.building { ProgressView().controlSize(.small) }
            Button { Task { await store.undo() } } label: { Label("Undo", systemImage: "arrow.uturn.backward") }
                .disabled(!store.canUndo || store.reviewing).help("Undo (⌘Z)")
            Button { Task { await store.redo() } } label: { Label("Redo", systemImage: "arrow.uturn.forward") }
                .disabled(!store.canRedo || store.reviewing).help("Redo (⇧⌘Z)")
        }
        ToolbarItem(placement: .primaryAction) {
            Menu {
                Button("Project Settings…") { store.showSettings = true }
                Button("Style Library…") { store.showStyleLibrary = true }
                Button("Keyboard Shortcuts") { store.showShortcuts = true }
                Divider()
                Menu("Earlier Saves") {
                    if store.history.isEmpty { Text("No earlier saves yet") }
                    ForEach(store.history.prefix(15)) { v in
                        Button("\(v.when) — \(v.shots) shots · \(timecode(v.length))") { Task { await store.restore(v) } }
                    }
                }
                Menu("Rendered Videos") {
                    let mine = store.renders.filter { $0.cut == store.cut }.sorted { $0.mtime > $1.mtime }
                    if mine.isEmpty { Text("Nothing rendered yet") }
                    ForEach(mine) { r in
                        Button("\(r.exported ? "★ " : "")\(r.label)") { NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: r.path)]) }
                    }
                    Button("Open Exports Folder") { store.revealExports() }
                }
            } label: { Label("More", systemImage: "ellipsis.circle") }
            .menuIndicator(.hidden)
            .help("Project settings, styles, earlier saves and rendered videos")
            .task(id: store.planVersion) { await store.loadHistory() }
        }
        ToolbarItem(placement: .primaryAction) {
            Button { store.showNotebook = true } label: { Label("Editing Notebook", systemImage: "book.pages") }
                .help("Editing Notebook (⇧⌘J)")
        }
        ToolbarItem(placement: .primaryAction) {
            Button { showExport = true } label: { Label("Export", systemImage: "square.and.arrow.up").labelStyle(.iconOnly) }
                .disabled(store.reviewing)
                .help("Export (⌘E)")
        }
        ToolbarSpacer(.fixed, placement: .primaryAction)
        ToolbarItem(placement: .primaryAction) {
            Button { toggleAgent() } label: { Label(store.agentName, systemImage: "sidebar.trailing") }
                .help(showClaude ? "Hide \(store.agentName) (⌥⌘I)" : "Show \(store.agentName) (⌥⌘I)")
        }
    }
}

/// Toolbar items live outside the split view's coordinate space. Measure the system
/// inset in window points so the title follows the divider even in full screen.
private struct TitleOrigin: NSViewRepresentable {
    @Binding var x: CGFloat?

    final class Probe: NSView {
        var report: ((CGFloat) -> Void)?
        private var pending = false

        override func layout() {
            super.layout()
            guard !pending, window != nil else { return }
            pending = true
            DispatchQueue.main.async { [weak self] in
                guard let self else { return }
                pending = false
                guard window != nil else { return }
                report?(convert(bounds, to: nil).minX)
            }
        }
    }

    func makeNSView(context: Context) -> Probe { Probe() }
    func updateNSView(_ view: Probe, context: Context) {
        view.report = { left in
            // Changing the padding can move the toolbar item by half a point.
            // Feeding that rounding back into padding makes it oscillate.
            if let x, abs(left - x) < 1 { return }
            x = left
        }
    }
}

/// Window-title project switcher: recent projects (with their length) and Open….
struct ProjectMenu: View {
    @EnvironmentObject var store: Store
    let compact: Bool

    @ViewBuilder private var titleLabel: some View {
        let cuts = store.state?.project.cuts ?? []
        HStack(spacing: 7) {
            Text(verbatim: store.state?.project.title ?? "localcut").font(.headline).truncationMode(.middle)
            if cuts.count > 1 || store.cut != "main" {
                Text(verbatim: store.cut).font(.callout.weight(.medium)).foregroundStyle(.secondary)
                    .frame(maxWidth: compact ? 60 : 100, alignment: .leading).fixedSize()
                    .layoutPriority(1)
            }
            Image(systemName: "chevron.down").font(.caption2.weight(.semibold)).foregroundStyle(.secondary)
        }
        .lineLimit(1)
        .frame(maxWidth: compact ? 212 : 330, alignment: .leading)
        .contentShape(Rectangle())
    }

    private func recentTitle(_ project: ProjectEntry) -> String {
        let length = project.length.map { "  ·  \(timecode($0))" } ?? ""
        return (project.title ?? project.name) + length
    }

    @ViewBuilder private var choices: some View {
        let cuts = store.state?.project.cuts ?? []
        if cuts.count > 1 {
            Section("Versions") {
                ForEach(cuts, id: \.self) { cut in
                    Button {
                        if cut != store.cut { Task { await store.switchCut(cut) } }
                    } label: {
                        if cut == store.cut { Label(cut, systemImage: "checkmark") }
                        else { Text(verbatim: cut) }
                    }
                }
            }
        }
        Section("Projects") {
            ForEach(store.recent.prefix(12)) { p in
                Button {
                    Task { await store.open(p.edit_dir) }
                } label: {
                    Text(verbatim: recentTitle(p))
                }
                .disabled(p.edit_dir == store.editDir)
            }
        }
        Divider()
        Button("New Project…") { AppDelegate.shared?.openPanel(newProject: true) }
        Button("Open…") { AppDelegate.shared?.openPanel() }
        Button("All Projects") { store.closeProject() }
    }

    var body: some View {
        let folder = store.editDir.map { URL(fileURLWithPath: $0).deletingLastPathComponent().lastPathComponent } ?? ""
        let fullTitle = store.state?.project.title ?? folder
        let hint = "\(fullTitle) · \(store.cut)\n\(folder)\nSwitch project or version"
        Menu {
            choices
        } label: {
            titleLabel
        }
        .menuStyle(.button)
        .buttonStyle(.plain)
        .menuIndicator(.hidden)
        .fixedSize()
        .accessibilityLabel("Switch project or version")
        .accessibilityValue(fullTitle + ", " + store.cut)
        .help(hint)
        .task { await store.loadRecent() }
    }
}

/// The floating control layer: review (when Claude changed something) and the one input. Glass sits only here,
/// grouped in one container so the two capsules blend when they meet.
struct FloatingControls: View {
    @EnvironmentObject var store: Store
    let engine: PreviewEngine
    @Binding var drawing: DrawingState
    let canvas: CanvasSize
    @State private var compact = false

    var body: some View {
        GlassEffectContainer(spacing: 10) {
            VStack(spacing: 10) {
                if store.reviewing { ReviewCapsule(compact: compact) }
                AskCapsule(engine: engine, drawing: $drawing, canvas: canvas)
            }
        }
        .frame(maxWidth: 780)
        .onGeometryChange(for: Bool.self) { $0.size.width < 680 } action: { compact = $0 }
        .animation(.smooth(duration: 0.25), value: store.reviewing)
    }
}

struct ReviewCapsule: View {
    @EnvironmentObject var store: Store
    let compact: Bool

    var body: some View {
        let changes = store.review?.changes ?? []
        let n = changes.count
        let index = min(store.reviewIndex, max(0, n - 1))
        let kept = n - store.rejected.count
        let layout = compact ? AnyLayout(VStackLayout(spacing: 6)) : AnyLayout(HStackLayout(spacing: 12))
        layout {
            HStack(spacing: 8) {
                Group {
                    Button { store.stepReview(-1) } label: { Label("Previous change", systemImage: "chevron.left").labelStyle(.iconOnly) }
                        .keyboardShortcut("[", modifiers: .command).help("Previous change (⌘[)")
                    Text("\(n == 0 ? 0 : index + 1)/\(n)").font(.callout.weight(.medium)).monospacedDigit()
                    Button { store.stepReview(1) } label: { Label("Next change", systemImage: "chevron.right").labelStyle(.iconOnly) }
                        .keyboardShortcut("]", modifiers: .command).help("Next change (⌘])")
                }.buttonStyle(.borderless).disabled(n < 2).fixedSize()
                if n > 0 {
                    let c = changes[index]
                    Button { store.jump(to: c) } label: {
                        Label(c.detail.isEmpty ? c.label : c.detail, systemImage: ChangeStyle.icon(c.kind))
                            .font(.callout).foregroundStyle(ChangeStyle.color(c.kind))
                            .lineLimit(1).frame(maxWidth: .infinity, alignment: .leading)
                    }.buttonStyle(.plain).help("\(c.label) · \(c.detail) — Play change")
                } else { Spacer() }
                Picker("Compare", selection: Binding(get: { store.showBefore }, set: { v in Task { await store.setBefore(v) } })) {
                    Text("Before").tag(true)
                    Text("After").tag(false)
                }.pickerStyle(.segmented).labelsHidden().fixedSize()
                .help("Compare with the previous edit")
            }
            HStack(spacing: 8) {
                if n > 0 {
                    let c = changes[index]
                    let rejected = store.rejected.contains(c.id), approved = store.kept.contains(c.id)
                    Button { store.decide(c, keep: false) } label: {
                        Label("Undo", systemImage: rejected ? "xmark.circle.fill" : "xmark")
                    }.tint(rejected ? .red : nil).keyboardShortcut(.delete, modifiers: .command).help("Undo this change (⌘⌫)")
                    Button { store.decide(c, keep: true) } label: {
                        Label("Keep", systemImage: approved ? "checkmark.circle.fill" : "checkmark")
                    }.tint(approved ? .green : nil).keyboardShortcut("y", modifiers: .command).help("Keep this change (⌘Y)")
                }
                if compact { Spacer(minLength: 0) }
                Menu {
                    Button("Reject All", role: .destructive) { Task { await store.finishReview(rejectAll: true) } }
                } label: { Label("More review actions", systemImage: "ellipsis").labelStyle(.iconOnly) }
                    .menuStyle(.borderlessButton).menuIndicator(.hidden).fixedSize()
                Button(kept == n ? "Apply All" : "Apply \(kept) of \(n)") { Task { await store.finishReview() } }
                    .buttonStyle(.borderedProminent).keyboardShortcut(.return, modifiers: .command)
                    .help("Apply changes (⌘↩). Undecided changes are kept.")
            }.buttonStyle(.bordered).buttonBorderShape(.capsule).layoutPriority(1)
        }
        .padding(.horizontal, 12).padding(.vertical, 7)
        .glassEffect(.regular, in: .rect(cornerRadius: 20))
    }
}

/// "Tell <agent> what to change here" — sends to the agent panel with the time and shot attached.
struct AskCapsule: View {
    @EnvironmentObject var store: Store
    let engine: PreviewEngine
    @Binding var drawing: DrawingState
    let canvas: CanvasSize
    @FocusState private var composing: Bool

    var body: some View {
        HStack(spacing: 10) {
            Button { toggleDraw() } label: {
                Image(systemName: drawing.active ? "pencil.tip.crop.circle.fill" : "pencil.tip.crop.circle")
                    .font(.title2)
            }
            .buttonStyle(.borderless)
            .foregroundStyle(drawing.active ? AnyShapeStyle(.tint) : AnyShapeStyle(.secondary))
            .help("Draw on the frame (⌘D)")
            .accessibilityLabel(drawing.active ? "Stop drawing" : "Draw on the frame")
            if drawing.active {
                ColorDots(selection: $drawing.color)
                Button("Clear") { drawing.strokes = [] }.buttonStyle(.borderless).disabled(drawing.strokes.isEmpty)
            }
            TextField(drawing.active ? "Describe the drawing…" : "Ask \(store.agentName) to edit…",
                      text: $store.askDraft)
                .textFieldStyle(.plain)
                .focused($composing)
                .onChange(of: composing) { _, active in
                    if active && !Demo.active { store.command = .showClaude }
                }
                .onSubmit(send)
                .accessibilityLabel("Ask \(store.agentName) to edit")
            Button(action: send) { Image(systemName: "arrow.up").font(.body.weight(.semibold)) }
                .buttonStyle(.borderedProminent)
                .buttonBorderShape(.circle)
                .disabled(!canSend)
                .accessibilityLabel("Send")
        }
        .padding(.leading, 12).padding(.trailing, 6).padding(.vertical, 6)
        .glassEffect(.regular, in: .capsule)
    }

    var canSend: Bool { store.agent.running && (!store.askDraft.trimmingCharacters(in: .whitespaces).isEmpty || !drawing.strokes.isEmpty) }

    func toggleDraw() {
        if drawing.active { drawing = DrawingState() } else {
            engine.pause()
            drawing = DrawingState(active: true, time: engine.time)
        }
    }

    func send() {
        guard canSend else { return }
        let words = store.askDraft.trimmingCharacters(in: .whitespaces)
        if drawing.active {
            let strokes = drawing.strokes, t = drawing.time, project = store.editDir
            let size = CGSize(width: canvas.width, height: canvas.height)
            Task {
                let frame = await engine.snapshot(at: t)
                guard store.editDir == project else { return }
                let path = DrawingExport.write(frame: frame, strokes: strokes, size: size, editDir: store.editDir)
                store.tellClaude(words.isEmpty ? "Turn what I drew into a graphic on this shot." : words, drawing: path)
            }
            drawing = DrawingState()
        } else {
            store.tellClaude(words)
        }
        store.askDraft = ""
    }
}

struct ColorDots: View {
    @Binding var selection: Color
    let colors: [Color] = [.red, .white, .yellow, .blue]
    let names = ["Red", "White", "Yellow", "Blue"]
    var body: some View {
        HStack(spacing: 6) {
            ForEach(colors.indices, id: \.self) { i in
                let c = colors[i]
                Button { selection = c } label: { Circle().fill(c).frame(width: 16, height: 16)
                    .overlay(Circle().strokeBorder(selection == c ? Color.accentColor : Color.primary.opacity(0.2), lineWidth: selection == c ? 2.5 : 1))
                }.buttonStyle(.plain).accessibilityLabel(names[i] + " pen").accessibilityAddTraits(selection == c ? .isSelected : [])
            }
        }
    }
}

/// No project open: every project on this Mac as a card (poster, length, exports). Drop a folder to open it.
struct WelcomeView: View {
    @EnvironmentObject var store: Store
    @State private var hovering = false

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 24) {
                HStack(alignment: .firstTextBaseline) {
                    Text("Projects").font(.largeTitle.weight(.bold))
                    Spacer()
                    Button("Open…") { AppDelegate.shared?.openPanel() }.controlSize(.large)
                    Button("New Project…") { AppDelegate.shared?.openPanel(newProject: true) }
                        .buttonStyle(.glassProminent).controlSize(.large)
                }
                if store.recent.isEmpty {
                    ContentUnavailableView("No projects yet", systemImage: "film",
                                           description: Text("Click New Project and choose the folder with your videos — or drop the folder here."))
                        .frame(maxWidth: .infinity, minHeight: 300)
                } else {
                    LazyVGrid(columns: [GridItem(.adaptive(minimum: 230, maximum: 320), spacing: 20)], spacing: 24) {
                        ForEach(store.recent) { p in ProjectCard(p: p) }
                    }
                }
                if let e = store.error { Text(e).foregroundStyle(.red).font(.callout) }
            }
            .padding(32)
        }
        .background(hovering ? Color.accentColor.opacity(0.06) : Color.clear)
        .onDrop(of: [.fileURL], isTargeted: $hovering) { items in
            _ = items.first?.loadObject(ofClass: URL.self) { url, _ in
                if let url { Task { @MainActor in await store.open(url.path) } }
            }
            return true
        }
        .task { await store.loadRecent() }
    }
}

struct ProjectCard: View {
    @EnvironmentObject var store: Store
    let p: ProjectEntry
    @State private var hover = false
    var body: some View {
        Button { Task { await store.open(p.edit_dir) } } label: {
            VStack(alignment: .leading, spacing: 8) {
                Thumb(path: p.poster)
                    .aspectRatio(16 / 9, contentMode: .fit)
                    .clipShape(.rect(cornerRadius: 12))
                    .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(.separator))
                    .scaleEffect(hover ? 1.02 : 1)
                VStack(alignment: .leading, spacing: 2) {
                    Text(p.title ?? p.name).font(.headline).lineLimit(1)
                    Text(p.subtitle).font(.subheadline).foregroundStyle(.secondary).lineLimit(1)
                }
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .onHover { h in withAnimation(.smooth(duration: 0.15)) { hover = h } }
        .contextMenu {
            Button("Show in Finder") { NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: p.edit_dir)]) }
        }
    }
}

struct VideoBitratePicker: View {
    @Binding var selection: Int
    let projectRate: Int
    let automatic: Int
    @State private var showHelp = false

    static func target(resolution: Int, codec: String) -> Int {
        FilmExporter.Settings.auto(codec: FilmExporter.Codec(rawValue: codec) ?? .h264,
                                   size: CGSize(width: resolution == 2160 ? 3840 : 1920, height: resolution),
                                   draft: false).bitrate
    }

    static func size(seconds: Double, bitsPerSecond: Int) -> String {
        // The final file also includes 192 kbps AAC audio.
        let bytes = Int64(seconds * (Double(bitsPerSecond) + 192_000) / 8)
        return ByteCountFormatter.string(fromByteCount: bytes, countStyle: .file)
    }

    private var autoMbps: Int { Int((Double(automatic) / 1_000_000).rounded()) }

    var body: some View {
        HStack(spacing: 5) {
            Text("Video bitrate")
            Button { showHelp.toggle() } label: {
                Image(systemName: "questionmark.circle").foregroundStyle(.secondary)
                    .frame(width: 20, height: 22).contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityLabel("How to choose a video bitrate")
            .help("How does bitrate affect quality and file size?")
            .popover(isPresented: $showHelp, arrowEdge: .bottom) { explanation }
            .onAppear {
                if ProcessInfo.processInfo.environment["LOCALCUT_SELFTEST_BITRATE"] != nil {
                    DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { showHelp = true }
                }
            }
            Spacer(minLength: 8)
            Picker("Video bitrate", selection: $selection) {
                Text("Auto (\(autoMbps) Mbps)").tag(0)
                let rates = [8, 12, 16, 20, 30, 40, 60, 80, 100, 120]
                ForEach(rates, id: \.self) { rate in Text("\(rate) Mbps").tag(rate) }
                if projectRate > 0 && !rates.contains(projectRate) {
                    Text("\(projectRate) Mbps").tag(projectRate)
                }
            }
            .labelsHidden().fixedSize()
        }
    }

    private var explanation: some View {
        let rate = selection > 0 ? selection * 1_000_000 : automatic
        let minute = Self.size(seconds: 60, bitsPerSecond: rate)
        return VStack(alignment: .leading, spacing: 10) {
            Text("How much bitrate do I need?").font(.headline)
            Text("Bitrate is how much data the video uses per second, measured in megabits per second (Mbps).")
            Label("Start with Auto", systemImage: "checkmark.circle.fill")
                .font(.callout.weight(.semibold)).foregroundStyle(Color.accentColor)
            Text("Auto targets about \(autoMbps) Mbps for this resolution and codec.")
            Divider()
            Label("Lower for smaller files", systemImage: "arrow.down.circle").fontWeight(.medium)
            Text("Useful for sharing. Fine textures and fast motion may look blocky.")
            Label("Raise for busy scenes", systemImage: "arrow.up.circle").fontWeight(.medium)
            Text("Fast action, water or foliage may look clearer. Once the picture looks clean, extra data rarely helps.")
            Divider()
            Text("Current setting · about \(minute) per minute")
                .fontWeight(.medium).monospacedDigit()
            Text("Includes audio. Actual size varies with the footage.").foregroundStyle(.secondary)
        }
        .font(.callout).fixedSize(horizontal: false, vertical: true).frame(width: 300, alignment: .leading).padding(16)
    }
}

struct ExportSheet: View {
    @State private var selectedBitrate: Int?

    private var bitrate: Int {
        selectedBitrate ?? store.state?.project.output?.bitrate_mbps ?? 0
    }

    @State private var selection: Int?

    private var resolution: Int {
        selection ?? (store.state?.project.output?.resolution == 2160 ? 2160 : 1080)
    }

    private var exportOptions: some View {
        let project = store.state?.project
        let portrait = (project?.canvas.height ?? 0) > (project?.canvas.width ?? 0)
        let long = resolution == 2160 ? 3840 : 1920
        let width = portrait ? resolution : long
        let height = portrait ? long : resolution
        let codec = FilmExporter.Codec(rawValue: project?.output?.codec ?? "") ?? .h264
        let automatic = VideoBitratePicker.target(resolution: resolution, codec: codec.rawValue)
        let rate = bitrate > 0 ? bitrate * 1_000_000 : automatic
        return VStack(alignment: .leading, spacing: 8) {
            Picker("Resolution", selection: Binding(get: { resolution }, set: { selection = $0 })) {
                Text("1080p HD").tag(1080)
                Text("4K UHD").tag(2160)
            }
            .pickerStyle(.segmented)
            HStack {
                VideoBitratePicker(selection: Binding(get: { bitrate }, set: { selectedBitrate = $0 }),
                                   projectRate: project?.output?.bitrate_mbps ?? 0,
                                   automatic: automatic)
                    .fixedSize()
                Spacer()
                Text("This export only").font(.caption).foregroundStyle(.secondary)
            }
            HStack {
                Text(verbatim: "\(width) × \(height) · \(codec == .hevc ? "HEVC" : "H.264")")
                    .foregroundStyle(.secondary)
                Spacer()
                if let seconds = store.plan?.total, seconds > 0 {
                    Text("Estimated size: \(VideoBitratePicker.size(seconds: seconds, bitsPerSecond: rate))")
                        .monospacedDigit()
                } else {
                    Text("Estimated size unavailable").foregroundStyle(.secondary)
                }
            }
            .font(.callout)
        }
    }

    @EnvironmentObject var store: Store
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack {
                Text("Export").font(.title2.weight(.semibold))
                Text(store.cut).lineLimit(1).foregroundStyle(.secondary)
                Spacer()
                Button { store.revealExports() } label: { Label("Open Folder", systemImage: "folder") }
                    .help("Open the exports folder in Finder")
            }
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    ExportHistory()
                    Divider()
                    if store.exportDone == true {
                        Label("Your video is ready in the exports folder, with a DaVinci Resolve timeline.", systemImage: "checkmark.circle.fill")
                            .foregroundStyle(.green)
                    } else if store.exportDone == false && !store.exportFailures.isEmpty {
                        VStack(alignment: .leading, spacing: 6) {
                            Label("The video is made, but its self-check found \(store.exportFailures.count == 1 ? "a problem" : "\(store.exportFailures.count) problems"):",
                                  systemImage: "exclamationmark.triangle.fill").foregroundStyle(.orange)
                            ForEach(store.exportFailures, id: \.self) { Text("• " + $0).font(.callout).fixedSize(horizontal: false, vertical: true) }
                            if store.exportFailures.contains(where: { $0.hasPrefix("repeated shot") }) {
                                Text("If the repetition is intentional, choose Export Anyway.")
                                    .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                            }
                            Text("Ask your agent to fix it, or export it as it is.").font(.caption).foregroundStyle(.secondary)
                        }
                    } else if store.exportDone == false {
                        VStack(alignment: .leading, spacing: 4) {
                            Label("Export stopped.", systemImage: "xmark.octagon.fill").foregroundStyle(.red)
                            Text(store.exportReason).font(.callout).fixedSize(horizontal: false, vertical: true)
                            Text("Ask your agent to fix it, or try again.").font(.caption).foregroundStyle(.secondary)
                        }
                    } else if store.exporting {
                        HStack { ProgressView().controlSize(.small); Text("Exporting in the background. You can keep editing.") }
                    } else {
                        HStack {
                            Text("New export").font(.headline)
                            if let next = store.nextVersion {
                                Text(String(format: "v%03d", next)).monospacedDigit().foregroundStyle(.secondary)
                            }
                            Spacer()
                            Text("MP4 + Resolve timeline").font(.callout).foregroundStyle(.secondary)
                        }
                    }
                    if !store.exporting && store.exportDone == nil && !repeats.isEmpty { beforeExport }
                    if !store.exporting && store.exportDone != true {
                        exportOptions
                        CoverPicker().environmentObject(store)
                    }
                    if store.exporting {
                        Text(store.exportLog.last(where: { $0.hasPrefix("▸") })?.dropFirst(2).description ?? "")
                            .font(.callout).foregroundStyle(.secondary)
                    }
                    if !store.exportLog.isEmpty {
                        DisclosureGroup("Details") {
                            ScrollView {
                                Text(store.exportLog.suffix(40).joined(separator: "\n"))
                                    .font(.system(.caption, design: .monospaced)).foregroundStyle(.secondary)
                                    .frame(maxWidth: .infinity, alignment: .leading).textSelection(.enabled)
                            }
                            .frame(height: 160)
                            .padding(8).background(.quaternary.opacity(0.4), in: RoundedRectangle(cornerRadius: 8))
                        }
                        .font(.callout)
                    }
                }.padding(.horizontal, 4).padding(.vertical, 2)
            }
            .scrollBounceBehavior(.basedOnSize)
            .frame(maxHeight: 440)
            Divider()
            HStack {
                Spacer()
                if store.exportDone == true {
                    Button("Export Another Version") { store.exportDone = nil; store.exportLog = [] }
                }
                Button(store.exporting ? "Hide" : "Close") { dismiss() }
                if !store.exporting && store.exportDone == false && !store.exportFailures.isEmpty {
                    Button("Export Anyway") { Task { await store.exportAnyway() } }
                }
                if !store.exporting && store.exportDone != true {
                    Button(store.exportDone == false ? "Try Again" : (repeats.isEmpty ? (store.delivered.isEmpty ? "Export" : "Export New Version") : "Export with the Repeats")) {
                        Task { await store.export(resolution: resolution, bitrate: bitrate, force: !repeats.isEmpty) }
                    }
                    .buttonStyle(.borderedProminent)
                }
            }
        }
        .padding(24)
        .frame(width: 560)
        .task { await store.refreshRenders() }
        .onDisappear {
            if store.exportDone == true {
                store.exportDone = nil
                store.exportLog = []
            }
        }
    }

    /// The cut's rule problems, known before anything is rendered (the planner checks them).
    var repeats: [String] { (store.state?.problems ?? []).filter { $0.hasPrefix("repeated shot") } }

    /// Decide before the long render, not after it.
    var beforeExport: some View {
        VStack(alignment: .leading, spacing: 8) {
            Label(repeats.count == 1 ? "A shot is used twice:" : "\(repeats.count) shots are used twice:",
                  systemImage: "exclamationmark.triangle.fill").foregroundStyle(.orange)
            ForEach(repeats.prefix(4), id: \.self) { p in
                Text("• " + p.replacingOccurrences(of: "repeated shot: ", with: "")).font(.callout)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if repeats.count > 4 { Text("… and \(repeats.count - 4) more").font(.callout).foregroundStyle(.secondary) }
            HStack {
                Button("That's on purpose — allow it in this project") {
                    Task { await store.updateSettings(["no_repeat_shots": .bool(false)]) }
                }
                Button("Ask \(store.agentName) to Fix It") {
                    store.askClaudeAboutStyle("Before I export: these shots are used twice in cuts/\(store.cut).yaml — "
                        + repeats.joined(separator: "; ") + ". Replace the repeats with other shots, keeping the length.")
                    dismiss()
                }
            }
            .font(.callout)
        }
        .padding(12)
        .background(.orange.opacity(0.08), in: RoundedRectangle(cornerRadius: 10))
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
