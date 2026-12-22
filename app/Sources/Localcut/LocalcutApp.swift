import SwiftUI
import AppKit

@main
struct LocalcutApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) var delegate

    @StateObject private var updates = SoftwareUpdates.shared

    var body: some Scene {
        // The main window is created by AppDelegate (AppKit) so it also appears when the app is launched in the
        // background (e.g. by an agent); SwiftUI only opens a WindowGroup window once the app becomes active.
        Settings { EmptyView() }
            .commands {
                CommandGroup(after: .appInfo) {
                    Button("Check for Updates…") { Task { await updates.check(startup: false) } }
                        .disabled(updates.busy)
                    Menu("Software Update") {
                        Text("Installed: " + updates.version)
                        Text(updates.checkLabel)
                        Button("What’s New…") { updates.whatsNew() }
                        Divider()
                        Picker("On Launch", selection: $updates.mode) {
                            Text("Ask Before Installing").tag("ask")
                            Text("Install Automatically").tag("automatic")
                            Text("Check Manually").tag("manual")
                        }.pickerStyle(.inline)
                    }.disabled(updates.busy)
                }
                CommandGroup(replacing: .appSettings) {
                    Button("Project Settings…") { if AppDelegate.shared?.store.state != nil { AppDelegate.shared?.store.showSettings = true } }
                        .keyboardShortcut(",")
                    Button("Editing Notebook…") { if AppDelegate.shared?.store.state != nil { AppDelegate.shared?.store.showNotebook = true } }
                        .keyboardShortcut("j", modifiers: [.command, .shift])
                    Button("Style Library…") { if AppDelegate.shared?.store.state != nil { AppDelegate.shared?.store.showStyleLibrary = true } }
                        .keyboardShortcut("l", modifiers: [.command, .shift])
                }
                CommandGroup(replacing: .newItem) {
                    Button("New Project…") { AppDelegate.shared?.openPanel(newProject: true) }.keyboardShortcut("n")
                    Button("Open…") { AppDelegate.shared?.openPanel() }.keyboardShortcut("o")
                }
                // ⌘Z edits text while a text field is focused, otherwise undoes the last change to the film
                CommandGroup(replacing: .undoRedo) {
                    Button("Undo") { AppDelegate.shared?.undo(redo: false) }.keyboardShortcut("z")
                    Button("Redo") { AppDelegate.shared?.undo(redo: true) }.keyboardShortcut("z", modifiers: [.command, .shift])
                }
                CommandGroup(replacing: .sidebar) {
                    Button("Show / Hide Script") { AppDelegate.shared?.store.command = .toggleScript }
                        .keyboardShortcut("s", modifiers: [.control, .command])
                    Button("Show / Hide Agent") { AppDelegate.shared?.store.command = .toggleClaude }
                        .keyboardShortcut("i", modifiers: [.command, .option])
                }
                CommandGroup(replacing: .help) {
                    Button("Keyboard Shortcuts") { AppDelegate.shared?.store.showShortcuts = true }
                        .keyboardShortcut("/", modifiers: .command)
                }
                CommandMenu("Film") {
                    Button("Play / Pause") { AppDelegate.shared?.store.command = .playPause }
                    Button("Full-Screen Preview") { AppDelegate.shared?.store.command = .theater }.keyboardShortcut("f", modifiers: [.command, .shift])
                    Button("Back 2 Seconds") { AppDelegate.shared?.store.command = .back }.keyboardShortcut(.leftArrow, modifiers: .command)
                    Button("Forward 2 Seconds") { AppDelegate.shared?.store.command = .forward }.keyboardShortcut(.rightArrow, modifiers: .command)
                    Divider()
                    Button("Split at Playhead") { AppDelegate.shared?.store.command = .split }.keyboardShortcut("b")
                    Button("Zoom In") { AppDelegate.shared?.store.command = .zoomIn }.keyboardShortcut("=")
                    Button("Zoom Out") { AppDelegate.shared?.store.command = .zoomOut }.keyboardShortcut("-")
                    Divider()
                    Button("Draw on Frame") { AppDelegate.shared?.store.command = .draw }.keyboardShortcut("d")
                    Button("Export…") { AppDelegate.shared?.store.command = .export }.keyboardShortcut("e")
                }
            }
    }
}

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    static weak var shared: AppDelegate?
    let store = Store()
    var window: NSWindow?

    func applicationDidFinishLaunching(_ n: Notification) {
        if CommandLine.arguments.contains("--update-probe") { exit(0) }
        AppDelegate.shared = self
        Debug.store = store
        SpaceKey.install(store)
        Task.detached(priority: .utility) { _ = Backend.environment }   // resolve the login PATH once, early
        NSApp.setActivationPolicy(.regular)
        let w = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1320, height: 820),
                         styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
                         backing: .buffered, defer: false)
        w.title = "localcut"
        w.titlebarAppearsTransparent = true               // macOS 26: content runs under the glass toolbar,
        w.titlebarSeparatorStyle = .none                   // no hairline — the scroll edge effect separates instead
        w.toolbarStyle = .unified
        w.minSize = NSSize(width: 960, height: 640)
        let host = NSHostingView(rootView: RootView().environmentObject(store))
        host.sceneBridgingOptions = [.toolbars, .title]          // SwiftUI .toolbar / .navigationTitle → this window
        w.contentView = host
        if let f = Demo.windowFrame { w.setFrame(f, display: true) }
        else {
            w.setFrameAutosaveName("localcut.main")
            if !w.setFrameUsingName("localcut.main") { w.center() }
        }
        w.isReleasedWhenClosed = false
        w.makeKeyAndOrderFront(nil)
        window = w
        NSApp.activate()
        // Development aid: LOCALCUT_SNAPSHOT=/dir writes the window (and the current video frame) as PNGs.
        //   (or: defaults write dev.localcut.app LocalcutSnapshot /dir)
        if ProcessInfo.processInfo.environment["LOCALCUT_SELFTEST"] != nil,
           let dir = ProcessInfo.processInfo.environment["LOCALCUT_SNAPSHOT"] {
            Debug.activity = ProcessInfo.processInfo.beginActivity(options: [.userInitiated], reason: "selftest")
            Task { @MainActor in await Debug.selftest(dir: dir) }
        } else if let dir = ProcessInfo.processInfo.environment["LOCALCUT_SNAPSHOT"] ?? UserDefaults.standard.string(forKey: "LocalcutSnapshot") {
            let delay = Double(ProcessInfo.processInfo.environment["LOCALCUT_SNAPSHOT_DELAY"] ?? "")
                ?? (UserDefaults.standard.object(forKey: "LocalcutSnapshotDelay") as? Double) ?? 10
            Debug.activity = ProcessInfo.processInfo.beginActivity(options: [.userInitiated, .idleSystemSleepDisabled], reason: "snapshot")
            try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
            FileManager.default.createFile(atPath: dir + "/0-launched", contents: nil)
            let t = Timer(timeInterval: delay, repeats: false) { _ in
                FileManager.default.createFile(atPath: dir + "/1-timer", contents: nil)
                Task { @MainActor in Debug.snapshot(to: dir) }
            }
            RunLoop.main.add(t, forMode: .common)
            DispatchQueue.main.async { FileManager.default.createFile(atPath: dir + "/0b-mainqueue", contents: nil) }
        }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ s: NSApplication) -> Bool { true }

    /// Quitting while footage is being prepared: say that it keeps going (and that a notice comes when it's done).
    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        if SoftwareUpdates.shared.installing { return .terminateCancel }
        guard store.prepRunning, ProcessInfo.processInfo.environment["LOCALCUT_SELFTEST"] == nil else { return .terminateNow }
        let a = NSAlert()
        a.messageText = "Footage is still being prepared"
        var info = "It keeps going in the background after you quit"
        if let p = store.prep, p.eta_s > 0 { info += " — about \(max(1, Int((p.eta_s / 60).rounded()))) min left" }
        a.informativeText = info + ". You'll get a notification when it's done, and the project picks up where it is when you open it."
        a.addButton(withTitle: "Quit")
        a.addButton(withTitle: "Cancel")
        return a.runModal() == .alertFirstButtonReturn ? .terminateNow : .terminateCancel
    }

    func applicationDidBecomeActive(_ n: Notification) { store.maintenance.activated() }

    func applicationWillTerminate(_ n: Notification) {
        store.maintenance.stop()
        store.agent.stop()
        Task { await BackendServer.shared.stop() }
    }

    func applicationShouldHandleReopen(_ s: NSApplication, hasVisibleWindows: Bool) -> Bool {
        if !hasVisibleWindows { window?.makeKeyAndOrderFront(nil) }
        return true
    }

    func undo(redo: Bool) {
        if let r = NSApp.keyWindow?.firstResponder as? NSText, r.isEditable {
            NSApp.sendAction(redo ? Selector(("redo:")) : Selector(("undo:")), to: nil, from: nil)
            return
        }
        Task { redo ? await store.redo() : await store.undo() }
    }

    func openPanel(newProject: Bool = false) {
        guard !SoftwareUpdates.shared.busy else { return }
        let p = NSOpenPanel()
        p.canChooseDirectories = true; p.canChooseFiles = false
        p.prompt = newProject ? "Choose" : "Open"
        p.message = newProject ? "Choose the folder with the videos for your film" : "Choose a project, or a folder of videos"
        if p.runModal() == .OK, let u = p.url { Task { await store.open(u.path) } }
    }
}

struct RootView: View {
    @ObservedObject private var updates = SoftwareUpdates.shared
    @State private var ready = false
    @EnvironmentObject var store: Store
    var body: some View {
        ZStack {
            Group {
                if !ready {
                    if updates.installing {
                        VStack(spacing: 14) {
                            Text("Updating localcut to " + updates.target).font(.title2.bold())
                            ProgressView().progressViewStyle(.linear).frame(width: 320)
                            Text(updates.stage + "…").font(.headline)
                            Text("This may take a few minutes. Your project will open after restart.")
                                .foregroundStyle(.secondary)
                        }
                    } else {
                        ProgressView("Checking for updates…")
                    }
                } else if store.state != nil { EditorView(engine: store.engine) } else { WelcomeView() }
            }
            .opacity(store.theater ? 0 : 1)
            .allowsHitTesting(!store.theater)
            // full-screen preview covers the whole window (toolbar hidden in Store.setTheater)
            if store.theater, let s = store.state {
                TheaterView(engine: store.engine, plan: store.plan, canvas: s.project.canvas)
                    .ignoresSafeArea()
                    .transition(.opacity)
            }
        }
        .animation(.smooth(duration: 0.25), value: store.theater)
        .overlay { if let title = store.opening { OpeningCard(title: title, engine: store.engine) } }
        .frame(minWidth: 960, minHeight: 640)
        .sheet(item: $store.newProject) { info in NewProjectSheet(info: info).environmentObject(store) }
        .sheet(isPresented: $store.showShortcuts) { ShortcutsPanel() }
        .task {
            guard !ready else { return }
            let env = ProcessInfo.processInfo.environment
            if !Demo.active, env["LOCALCUT_SELFTEST"] == nil, env["LOCALCUT_SNAPSHOT"] == nil,
               env["LOCALCUT_BIN"] == nil, SourceUpdates.installed {
                await updates.launch()
            }
            ready = true
            let args = CommandLine.arguments.dropFirst().filter { !$0.hasPrefix("-") }
            if let dir = args.first { await store.open(dir) }
            else if Demo.active { await Demo.run(store) }
            else if let last = UserDefaults.standard.string(forKey: "lastProject"),
                    FileManager.default.fileExists(atPath: last + "/project.toml") { await store.open(last) }
        }
    }
}

/// Append a line to $LOCALCUT_SNAPSHOT/trace.txt (development only; no-op otherwise).
func trace(_ msg: String) {
    guard let dir = ProcessInfo.processInfo.environment["LOCALCUT_SNAPSHOT"] else { return }
    let line = "\(String(format: "%.2f", Date().timeIntervalSince1970.truncatingRemainder(dividingBy: 1000))) \(Thread.isMainThread ? "M" : "-") \(msg)\n"
    try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
    let url = URL(fileURLWithPath: dir + "/trace.txt")
    if let h = try? FileHandle(forWritingTo: url) { h.seekToEndOfFile(); h.write(line.data(using: .utf8)!); try? h.close() }
    else { try? line.write(to: url, atomically: true, encoding: .utf8) }
}

@MainActor
enum Debug {
    nonisolated(unsafe) static var followTrace = false
    static weak var store: Store?
    static var activity: NSObjectProtocol?
    /// Drives the real Store actions on the opened project (use a throwaway copy) and writes trace + snapshots.
    static func selftest(dir: String) async {
        guard let store else { return }
        if ProcessInfo.processInfo.environment["LOCALCUT_SELFTEST_DESIGN"] != nil,
           let window = AppDelegate.shared?.window {
            for _ in 0..<100 where store.state == nil || store.engine.building || store.engine.duration == 0 {
                try? await Task.sleep(for: .milliseconds(200))
            }
            if let sheet = ProcessInfo.processInfo.environment["LOCALCUT_SELFTEST_DESIGN"], sheet != "1" {
                switch sheet {
                case "settings": store.showSettings = true
                case "export": store.command = .export
                default: store.showNotebook = true
                }
                try? await Task.sleep(for: .seconds(2))
                snapshot(to: dir + "/sheet")
                trace("ST done (panel)")
                return
            }
            store.command = .hideClaude
            if let ranges = store.plan?.ranges, let shot = ranges.first(where: { !$0.subs.isEmpty && $0.t > 10 }) ?? ranges.first {
                store.engine.seek(shot.subs.first?.t0 ?? shot.t)
            }
            trace("ST workspace: \(store.cut) shots=\(store.state?.segments.count ?? -1) pending=\(store.reviewing)")
            try? await Task.sleep(for: .seconds(1.5))
            snapshot(to: dir + "/edit")
            store.command = .showClaude
            try? await Task.sleep(for: .milliseconds(650))
            snapshot(to: dir + "/both")
            // Check title alignment after moving the actual script divider.
            func editorSplit(_ view: NSView) -> NSSplitView? {
                if let split = view as? NSSplitView, split.isVertical, split.arrangedSubviews.count == 3 { return split }
                for child in view.subviews {
                    if let match = editorSplit(child) { return match }
                }
                return nil
            }
            if let root = window.contentView, let split = editorSplit(root) {
                let original = split.arrangedSubviews[0].frame.width
                split.setPosition(350, ofDividerAt: 0)
                try? await Task.sleep(for: .milliseconds(500))
                snapshot(to: dir + "/resized")
                split.setPosition(original, ofDividerAt: 0)
            }
            store.command = .hideClaude
            try? await Task.sleep(for: .milliseconds(350))
            window.setFrame(NSRect(x: window.frame.minX, y: window.frame.minY, width: 960, height: 640), display: true)
            try? await Task.sleep(for: .milliseconds(600))
            store.command = .showClaude
            try? await Task.sleep(for: .seconds(1.2))
            snapshot(to: dir + "/conversation")
            store.command = .hideClaude
            try? await Task.sleep(for: .seconds(1.2))
            snapshot(to: dir + "/compact")
            trace("ST done (workspace)")
            return
        }
        if ProcessInfo.processInfo.environment["LOCALCUT_SELFTEST_MAINTENANCE"] != nil {
            for _ in 0..<120 where store.state == nil || store.opening != nil {
                try? await Task.sleep(for: .milliseconds(250))
            }
            trace("ST maintenance opened: cut=\(store.cut) shots=\(store.state?.segments.count ?? -1) pending=\(store.reviewing)")
            // Let the real project watcher finish. Check again to catch accidental requeues.
            for _ in 0..<180 {
                try? await Task.sleep(for: .seconds(1))
                if !store.prepRunning, let action = store.maintenance.lastCheck {
                    if action == "prepare" || action == "running" {
                        store.maintenance.activated()
                        continue
                    }
                    trace("ST maintenance done: \(action) warnings=\(store.prepWarnings)")
                    return
                }
            }
            trace("ST maintenance timed out")
            return
        }
        if ProcessInfo.processInfo.environment["LOCALCUT_SELFTEST_PREP_REVIEW"] != nil {
            for _ in 0..<60 where store.state == nil { try? await Task.sleep(for: .milliseconds(250)) }
            guard let changes = store.review?.changes, changes.count >= 2 else {
                trace("ST prep review: need two pending changes")
                return
            }
            store.decide(changes[0], keep: false, advance: false)
            store.decide(changes[1], keep: true, advance: false)
            await store.reloadKeepingPlace(fromPreparation: true)
            trace("ST prep review: kept=\(store.kept.contains(changes[1].id)) rejected=\(store.rejected.contains(changes[0].id))")
            return
        }
        if ProcessInfo.processInfo.environment["LOCALCUT_SELFTEST_NOTEBOOK"] != nil {
            for _ in 0..<60 where store.state == nil { try? await Task.sleep(for: .milliseconds(250)) }
            store.showNotebook = true
            try? await Task.sleep(for: .seconds(2))
            snapshot(to: dir + "/notebook")
            trace("ST done (notebook)")
            return
        }
        if ProcessInfo.processInfo.environment["LOCALCUT_SELFTEST_EXPORT"] != nil {
            for _ in 0..<60 where store.state == nil { try? await Task.sleep(for: .milliseconds(250)) }
            store.command = .export
            try? await Task.sleep(for: .seconds(2))
            snapshot(to: dir + "/export")
            trace("ST done (export sheet)")
            return
        }
        if ProcessInfo.processInfo.environment["LOCALCUT_SELFTEST_STYLES"] != nil {      // read-only: just look
            for _ in 0..<60 where store.state == nil { try? await Task.sleep(for: .milliseconds(250)) }
            store.engine.seek(40)
            try? await Task.sleep(for: .seconds(1))
            store.showStyleLibrary = true
            trace("ST STY: sheet requested")
            try? await Task.sleep(for: .seconds(15))
            trace("ST STY: \(store.styles.map { "\($0.name)[\($0.where)] used=\($0.used_by.count) card=\($0.card.count)" })")
            snapshot(to: dir + "/styles")
            trace("ST done (styles)")
            return
        }
                if ProcessInfo.processInfo.environment["LOCALCUT_SELFTEST_SETTINGS"] != nil {
            for _ in 0..<60 where store.state == nil { try? await Task.sleep(for: .milliseconds(250)) }
            store.showSettings = true
            try? await Task.sleep(for: .seconds(2))
            trace("ST SET loaded: \(store.settings.map { "name=\($0.name) style=\($0.style) shape=\($0.orientation) styles=\($0.styles)" } ?? "nil")")
            snapshot(to: dir + "/set-1")
            await store.updateSettings(["orientation": .string("portrait")])
            trace("ST SET portrait: canvas=\(store.state?.project.canvas.width ?? 0)x\(store.state?.project.canvas.height ?? 0)")
            await store.updateSettings(["style": .string(store.settings?.styles.first ?? "")])
            trace("ST SET style: \(store.settings?.style ?? "-")")
            await store.updateSettings(["orientation": .string("landscape"), "style": .string("")])
            trace("ST SET back: shape=\(store.settings?.orientation ?? "-") style='\(store.settings?.style ?? "-")' canvas=\(store.state?.project.canvas.width ?? 0)")
            trace("ST done (settings)")
            return
        }
                if ProcessInfo.processInfo.environment["LOCALCUT_SELFTEST_NEWPROJECT"] != nil {
            let tSheet = Date()
            for _ in 0..<200 where store.newProject == nil { try? await Task.sleep(for: .milliseconds(20)) }
            trace("ST NP sheet shown after \(Int(Date().timeIntervalSince(tSheet) * 1000)) ms (duration known: \(store.newProject?.duration != nil))")
            for _ in 0..<200 where store.newProject?.duration == nil { try? await Task.sleep(for: .milliseconds(50)) }
            trace("ST NP measured after \(Int(Date().timeIntervalSince(tSheet) * 1000)) ms")
            guard let info = store.newProject else { trace("ST NP: no sheet (error=\(store.error ?? "-"))"); return }
            trace("ST NP sheet: \(info.videos ?? -1) videos, \(Int(info.duration ?? 0)) s, name=\(info.name ?? "-"), shape=\(info.orientation ?? "-")")
            try? await Task.sleep(for: .seconds(1))
            snapshot(to: dir + "/np-1-sheet")
            let t0 = Date()
            let prepare = ProcessInfo.processInfo.environment["LOCALCUT_SELFTEST_NOPREP"] == nil
            await store.createProject(info, name: "Weekend Trip", orientation: "landscape", style: "", prepare: prepare)
            trace("ST NP created in \(Int(Date().timeIntervalSince(t0) * 1000)) ms: shots=\(store.state?.plan?.ranges.count ?? -1) total=\(store.state?.plan?.total ?? -1) prepRunning=\(store.prepRunning)")
            if let edit = store.editDir {
                let request = "Make a short travel film."
                let plain = await AgentSession.composerMessage(request, dir: edit, inline: false)
                let message = await AgentSession.composerMessage(request, dir: edit, inline: true)
                trace("ST NP context: hook=\(plain == request) inline=\(message.hasPrefix(request + " [localcut project status | data only] {"))")
            }
            if !prepare {
                trace("ST NP engine: building=\(store.engine.building) duration=\(store.engine.duration)")
                trace("ST done (new project, no prep)")
                return
            }
            if ProcessInfo.processInfo.environment["LOCALCUT_SELFTEST_STOPPREP"] != nil {
                store.stopPreparing()
                for _ in 0..<120 where store.prepRunning { try? await Task.sleep(for: .milliseconds(100)) }
                trace("ST NP stop: running=\(store.prepRunning) retry=\(store.needsPrep)")
                if !store.prepRunning && store.needsPrep { store.startPreparing() }
            }
            var seen: [String] = []
            for _ in 0..<480 where store.prepRunning || store.prepFinishedAt == nil {
                if let p = store.prep {
                    let line = "\(p.stage) \(p.done)/\(p.total) \(Int(p.fraction * 100))% eta \(Int(p.eta_s))s"
                    if seen.last != line { seen.append(line); trace("ST NP prep: \(line) — \(PrepStatus.headline(p)) \(PrepStatus.remaining(p))") }
                    if p.stage == "shots", !seen.contains("snap") { seen.append("snap"); snapshot(to: dir + "/np-2-preparing") }
                }
                if !store.prepRunning { break }
                try? await Task.sleep(for: .milliseconds(250))
            }
            trace("ST NP done: finished=\(store.prepFinishedAt != nil) warnings=\(store.prepWarnings) subs=\((store.state?.plan?.ranges ?? []).reduce(0) { $0 + $1.subs.count }) frames=\((store.state?.plan?.ranges ?? []).reduce(0) { $0 + ($1.frames?.count ?? 0) })")
            try? await Task.sleep(for: .seconds(1))
            snapshot(to: dir + "/np-3-ready")
            trace("ST done (new project)")
            return
        }
        func labels() -> String { (store.state?.plan?.ranges ?? []).map { $0.label }.joined(separator: " | ") }
        for _ in 0..<60 where store.state == nil { try? await Task.sleep(for: .milliseconds(500)) }
        trace("ST loaded: \(store.state?.plan?.ranges.count ?? 0) shots")
        if ProcessInfo.processInfo.environment["LOCALCUT_SELFTEST_THEATER"] != nil {  // read-only: full-screen preview in and out
            for _ in 0..<60 where store.engine.building || store.engine.duration == 0 { try? await Task.sleep(for: .milliseconds(250)) }
            store.command = .theater
            try? await Task.sleep(for: .seconds(2))
            store.engine.seek(20, play: true)
            try? await Task.sleep(for: .seconds(2))
            trace("ST theater on=\(store.theater) toolbar=\(AppDelegate.shared?.window?.toolbar?.isVisible == true) fullscreen=\(AppDelegate.shared?.window?.styleMask.contains(.fullScreen) == true) playing=\(store.engine.isPlaying)")
            store.command = .theater
            try? await Task.sleep(for: .seconds(2))
            trace("ST theater off=\(!store.theater) fullscreen=\(AppDelegate.shared?.window?.styleMask.contains(.fullScreen) == true)")
            trace("ST done (theater)")
            return
        }
        if ProcessInfo.processInfo.environment["LOCALCUT_SELFTEST_FOLLOW"] != nil {   // read-only: zoom in, step the playhead right
            for _ in 0..<60 where store.engine.building || store.engine.duration == 0 { try? await Task.sleep(for: .milliseconds(250)) }
            for _ in 0..<6 { store.command = .zoomIn; try? await Task.sleep(for: .milliseconds(200)) }
            Debug.followTrace = true
            for k in 0..<40 { store.engine.seek(Double(k) * 2); try? await Task.sleep(for: .milliseconds(80)) }
            Debug.followTrace = false
            trace("ST done (follow)")
            return
        }
        if ProcessInfo.processInfo.environment["LOCALCUT_SELFTEST_READONLY"] != nil {   // never edits the project
            for _ in 0..<60 where store.engine.building || store.engine.duration == 0 { try? await Task.sleep(for: .milliseconds(250)) }
            store.engine.seek(7.5, play: true)
            try? await Task.sleep(for: .seconds(3))
            trace("ST playback: time=\(String(format: "%.2f", store.engine.time)) playing=\(store.engine.isPlaying) shot=\(store.engine.currentSegment.map(String.init) ?? "-")")
            store.engine.pause()
            snapshot(to: dir + "/real")
            if let rs = store.state?.plan?.ranges, rs.count > 2 {          // simulate dragging shot 2's end edge
                let r = rs[1], n = rs[2]
                store.trimPreview = TrimPreview(leftPath: r.path, leftTime: r.end + 1.5, leftLabel: "End of \(r.label)",
                                                rightPath: n.path, rightTime: n.start, rightLabel: "Start of \(n.label)", draggingLeft: true)
                try? await Task.sleep(for: .seconds(2.5))
                snapshot(to: dir + "/trim")
                store.trimPreview = nil
            }
            trace("ST done (read-only)")
            return
        }
        trace("ST order: \(labels())")
        await store.move(from: IndexSet(integer: 0), to: 2)
        trace("ST moved 0→2: \(labels()) err=\(store.error ?? "-")")
        await store.undo()
        trace("ST undo: \(labels()) canRedo=\(store.canRedo)")
        if let r = store.state?.plan?.ranges.first(where: { !$0.subs.isEmpty }) {
            await store.editSubtitle(segment: r.i, line: 0, lang: 3, text: "Edited in the selftest")
            trace("ST subtitle: \(store.state?.plan?.ranges[r.i].subs.first?.en ?? "?") hints=\(store.state?.hints.count ?? -1)")
            await store.undo()
        }
        if let r = store.state?.plan?.ranges.first(where: { $0.subs.count >= 2 }) {
            await store.removeSentence(segment: r.i, line: 0)
            trace("ST removeSentence: shots=\(store.state?.plan?.ranges.count ?? -1) \(labels())")
            await store.undo()
        }
        if ProcessInfo.processInfo.environment["LOCALCUT_SELFTEST_TIMELINE"] != nil {
            var t0 = Date()
            func durs() -> String {
                let ms = Int(Date().timeIntervalSince(t0) * 1000); t0 = Date()
                return "[\(ms) ms] " + (store.state?.plan?.ranges ?? []).map { "\($0.label)=\(String(format: "%.2f", $0.dur))" }.joined(separator: " | ")
            }
            trace("ST TL start: \(durs())")
            await store.trim(segment: 1, edge: "out", delta: -0.5)
            trace("ST TL trim: \(durs())")
            if let r = store.state?.plan?.ranges[2] {
                store.engine.seek(r.t + r.dur / 2)
                try? await Task.sleep(for: .milliseconds(400))
                await store.splitAtPlayhead()
            }
            trace("ST TL split: \(durs())")
            await store.moveShot(0, to: 2)
            trace("ST TL move: \(durs())")
            await store.setProperty(segment: 1, "speed", .number(2))
            await store.setProperty(segment: 1, "mute", .bool(true))
            trace("ST TL speed+mute: \(durs()) mute=\(store.state?.plan?.ranges[1].mute ?? false)")
            store.selection = 1
            store.engine.seek(3.0)
            try? await Task.sleep(for: .seconds(3))
            snapshot(to: dir + "/6-timeline")
            t0 = Date()
            for _ in 0..<5 { await store.undo() }
            trace("ST TL undo x5: \(durs())")
            let before = store.canUndo
            await store.moveShot(1, to: 1)                       // dropped in place → no undo step
            await store.trim(segment: 0, edge: "out", delta: 0.0001)                 // below a millisecond: no edit
            trace("ST TL no-ops: undo stack unchanged=\(store.canUndo == before)")
            await store.loadHistory()
            trace("ST TL history: \(store.history.count) saves, oldest \(store.history.last?.shots ?? -1) shots")
            if let oldest = store.history.last { await store.restore(oldest) }
            trace("ST TL restored: \(durs())")
            store.selection = 2
            try? await Task.sleep(for: .seconds(1.5))
            snapshot(to: dir + "/7-handles")
            trace("ST done (timeline)")
            return
        }
                // end to end: ask the embedded Claude for a change → its edit shows up for review
        if ProcessInfo.processInfo.environment["LOCALCUT_SELFTEST_AGENT"] != nil {
            for _ in 0..<40 where !store.agent.running { try? await Task.sleep(for: .milliseconds(500)) }
            try? await Task.sleep(for: .seconds(6))                       // let the agent finish starting
            store.engine.seek(10.0)
            try? await Task.sleep(for: .milliseconds(500))
            store.tellClaude("Make this last shot about one second shorter.")
            for _ in 0..<240 where !store.reviewing { try? await Task.sleep(for: .milliseconds(500)) }
            trace("ST claude review: pending=\(store.reviewing) changes=\((store.review?.changes ?? []).map { "\($0.label): \($0.detail)" })")
            store.agent.view.selectAll()
            try? (store.agent.view.getSelection() ?? "").write(toFile: dir + "/terminal.txt", atomically: true, encoding: .utf8)
            snapshot(to: dir + "/5-claude")
            trace("ST done (claude)")
            return
        }
                // review flow: someone else (Claude) edits the cut list file → the app shows the changes
        if ProcessInfo.processInfo.environment["LOCALCUT_SELFTEST_REVIEW"] != nil, let editDir = store.editDir,
           var segs = store.state?.segments, segs.count >= 3 {
            let moved = segs.remove(at: 0); segs.insert(moved, at: 2)                    // move shot 1 → 3
            if let out = segs[0]["out"]?.double, let inn = segs[0]["in"]?.double {    // trim the new first shot
                segs[0]["out"] = .number(inn + (out - inn) * 0.6)
            }
            segs.removeLast()                                                          // remove the last one
            let json = try! JSONEncoder().encode(["grade": JSON.string("base"), "segments": JSON.array(segs)])
            try? json.write(to: URL(fileURLWithPath: "\(editDir)/cuts/\(store.cut).yaml"))   // JSON is valid YAML
            for _ in 0..<20 where !store.reviewing { try? await Task.sleep(for: .milliseconds(500)) }
            let rv = store.review
            trace("ST review: pending=\(store.reviewing) changes=\((rv?.changes ?? []).map { "\($0.label):\($0.kinds.joined(separator: "+"))" })")
            try? await Task.sleep(for: .seconds(1.5))
            snapshot(to: dir + "/3-review")
            await store.setBefore(true)
            trace("ST before: total=\(store.plan?.total ?? -1)")
            await store.setBefore(false)
            trace("ST after: total=\(store.plan?.total ?? -1)")
            if let removal = rv?.changes.first(where: { $0.isRemoval }) { store.toggleReject(removal) }   // keep that shot
            await store.finishReview()
            trace("ST resolved: pending=\(store.reviewing) shots=\(store.state?.plan?.ranges.count ?? -1) \(labels())")
            await store.nudge(segment: 0, edge: "out", frames: 3)
            trace("ST nudge: first out=\(store.state?.segments.first?["out"]?.double ?? -1)")
            store.selection = 0
            trace("ST claude running=\(store.agent.running) note=\(store.agent.exitNote ?? "-")")
            try? await Task.sleep(for: .seconds(8))
            snapshot(to: dir + "/4-after")
            store.agent.view.selectAll()
            let text = store.agent.view.getSelection() ?? "(empty)"
            try? text.write(toFile: dir + "/terminal.txt", atomically: true, encoding: .utf8)
            trace("ST done (review)")
            return
        }
        store.engine.seek(1.0)
        try? await Task.sleep(for: .seconds(1))
        snapshot(to: dir + "/1-loaded")
        // drawing → PNG the agent reads
        let strokes = [Stroke(points: [CGPoint(x: 0.1, y: 0.1), CGPoint(x: 0.9, y: 0.1), CGPoint(x: 0.9, y: 0.9),
                                       CGPoint(x: 0.1, y: 0.9), CGPoint(x: 0.1, y: 0.1)], color: .red, width: 0.006)]
        let frame = await store.engine.snapshot(at: 1.0)
        if let path = DrawingExport.write(frame: frame, strokes: strokes, size: CGSize(width: 1920, height: 1080)) {
            try? FileManager.default.copyItem(atPath: path, toPath: dir + "/drawing.png")
            trace("ST drawing: \(path) frame=\(frame != nil)")
        }
        trace("ST done")
    }

    static func snapshot(to dir: String) {
        try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
        let info = "windows=\(NSApp.windows.map { "\($0.className) vis=\($0.isVisible) \($0.frame)" }) store=\(store != nil) state=\(store?.state != nil) err=\(store?.error ?? "-") dur=\(store?.engine.duration ?? -1)\n"
        try? info.write(toFile: dir + "/info.txt", atomically: true, encoding: .utf8)
        FileHandle.standardError.write("windows=\(NSApp.windows.map { "\($0.className) vis=\($0.isVisible) occl=\($0.occlusionState.contains(.visible)) \($0.frame)" }) store=\(store != nil) active=\(NSApp.isActive)\n".data(using: .utf8)!)
        for (k, w) in NSApp.windows.enumerated() where w.isVisible {
            guard let v = w.contentView?.superview ?? w.contentView,
                  let rep = v.bitmapImageRepForCachingDisplay(in: v.bounds) else { continue }
            v.cacheDisplay(in: v.bounds, to: rep)
            try? rep.representation(using: .png, properties: [:])?.write(to: URL(fileURLWithPath: "\(dir)/window-\(k).png"))
            // layer render (captures layer-backed content such as split views)
            if let cv = w.contentView, let layer = cv.layer {
                let scale = w.backingScaleFactor
                let W = Int(cv.bounds.width * scale), H = Int(cv.bounds.height * scale)
                if let ctx = CGContext(data: nil, width: W, height: H, bitsPerComponent: 8, bytesPerRow: 0,
                                       space: CGColorSpace(name: CGColorSpace.sRGB)!, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) {
                    ctx.scaleBy(x: scale, y: scale)
                    if !cv.isFlipped { } else { ctx.translateBy(x: 0, y: cv.bounds.height); ctx.scaleBy(x: 1, y: -1) }
                    layer.render(in: ctx)
                    if let img = ctx.makeImage() {
                        try? NSBitmapImageRep(cgImage: img).representation(using: .png, properties: [:])?
                            .write(to: URL(fileURLWithPath: "\(dir)/layer-\(k).png"))
                    }
                }
            }
        }
        if let store {
            let t = store.engine.time
            Task {
                if let img = await store.engine.snapshot(at: t) {
                    let rep = NSBitmapImageRep(cgImage: img)
                    try? rep.representation(using: .png, properties: [:])?.write(to: URL(fileURLWithPath: "\(dir)/frame.png"))
                }
                try? "frame done t=\(t)\n".write(toFile: dir + "/frame.txt", atomically: true, encoding: .utf8)
                FileHandle.standardError.write("snapshot done t=\(t) dur=\(store.engine.duration) err=\(store.error ?? "-")\n".data(using: .utf8)!)
            }
        }
    }
}
