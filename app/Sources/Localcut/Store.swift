import Foundation
import AppKit
import SwiftUI
import Combine

/// What the user sees and does. Every edit is: change the segment list → `localcut app save` → new plan →
/// rebuild the preview. Undo/redo are snapshots of the segment list.
struct SubRef: Equatable { var segment: Int; var line: Int }

/// Menu-bar commands routed to the editor view.
enum UICommand: Equatable { case hideClaude, theater, export, draw, playPause, back, forward, toggleScript, toggleClaude, showClaude, split, zoomIn, zoomOut }

@MainActor
final class Store: ObservableObject {
    @Published var editDir: String?
    @Published var state: AppState? { didSet { planVersion &+= 1; watchedInputs = inputsStamp() } }
    @Published var cut: String = "main"
    @Published var error: String?
    @Published var saving = false { didSet { if saving { maintenance.changed() } } }
    @Published var recent: [ProjectEntry] = []
    @Published var renders: [RenderItem] = []
    @Published var delivered: [ExportedVideo] = []
    @Published var nextVersion: Int?
    @Published var historyUnavailable = false
    @Published var staleTranslation: SubRef?
    @Published var command: UICommand?
    @Published var history: [SavedVersion] = []
    @Published var trimPreview: TrimPreview?
    // new project + footage preparation
    @Published var newProject: FolderInfo?
    @Published var askDraft = ""                   // the "Tell the agent…" field (shared so the demo driver can type)
    @Published var prep: PrepProgress?
    @Published var prepRunning = false
    @Published var stoppingPrep = false
    @Published var prepWarnings: [String] = []
    @Published var prepFinishedAt: Date?
    @Published var needsPrep = false
    /// Title of the project being opened (shows the "Opening…" view until the preview is ready).
    @Published var opening: String?
    @Published var settings: ProjectSettings?
    @Published var showSettings = false
    @Published var showNotebook = false
    let maintenance = Maintenance()
    @Published var reviewStatus: String?
    private var prepTask: Task<Void, Never>?
    private var prepStarted = Date()
    private var prepRun: String?

    // export
    @Published var exporting = false { didSet { maintenance.changed() } }
    @Published var exportLog: [String] = []
    @Published var exportDone: Bool? = nil

    // review of outside changes (Claude editing the cut list)
    @Published var rejected: Set<String> = []
    @Published var showBefore = false
    @Published var kept: Set<String> = []          // changes the user explicitly kept (undecided ones are kept on Apply)
    @Published var reviewIndex = 0                 // the change the review bar is on
    @Published var drawingActive = false           // Space doesn't play while drawing on the frame
    @Published var showSetup = false
    @Published var showShortcuts = false           // the keyboard shortcuts panel (⌘/ or ?)
    @Published var theater = false                 // full-screen preview (see TheaterView)
    private var theaterMadeFullScreen = false

    func setTheater(_ on: Bool) {
        guard on != theater, state != nil else { return }
        let w = AppDelegate.shared?.window
        w?.toolbar?.isVisible = !on                  // the film alone; the toolbar comes back on the way out
        if on {
            theater = true
            if let w, !w.styleMask.contains(.fullScreen) { theaterMadeFullScreen = true; w.toggleFullScreen(nil) }
        } else {
            theater = false
            if theaterMadeFullScreen, let w, w.styleMask.contains(.fullScreen) { w.toggleFullScreen(nil) }
            theaterMadeFullScreen = false
        }
    }
    private var beforePlan: Plan?
    private var watchedMTime: Date?
    private var watchedInputs: [String: Date] = [:]
    private var watchTimer: Timer?
    let agent = AgentSession()
    let agents = Agents()
    private var relay: [AnyCancellable] = []

    init() {
        // agent name / kind / choice show up all over the UI ("Tell Codex …"): re-render when they change
        relay = [agent.objectWillChange.sink { [weak self] _ in self?.objectWillChange.send() },
                 agents.objectWillChange.sink { [weak self] _ in self?.objectWillChange.send() }]
    }
    /// What the UI calls the agent in sentences ("Tell Claude …").
    var agentName: String { (agent.kind ?? agents.agent(for: editDir))?.short ?? "the agent" }
    @Published var selection: Int?

    private var undoStack: [[JSON]] = []
    private var redoStack: [[JSON]] = []
    let engine = PreviewEngine()

    var plan: Plan? { showBefore ? (beforePlan ?? state?.plan) : state?.plan }
    var review: Review? { state?.review }
    var reviewing: Bool { state?.review?.pending == true }
    func change(forShot i: Int) -> Change? { review?.changes.first { $0.new_index == i } }
    var canUndo: Bool { !undoStack.isEmpty }
    var canRedo: Bool { !redoStack.isEmpty }

    func cli(_ args: [String]) -> [String] {
        var a = args
        if let editDir { a += ["--edit-dir", editDir] }
        return a
    }

    // MARK: projects
    func loadRecent() async {
        if let r = try? await server.json(ProjectsReply.self, "projects", [:]) { recent = r.projects }
    }

    /// Open a project — or, for a folder of videos that isn't one yet, offer to create it.
    func open(_ dir: String, newlyCreated: Bool = false) async {
        var d = dir
        if FileManager.default.fileExists(atPath: d + "/edit/project.toml") { d += "/edit" }
        guard FileManager.default.fileExists(atPath: d + "/project.toml") else {
            // show the New Project sheet right away (count from the folder listing); measurements fill in after
            let exts: Set<String> = ["mp4", "mov", "mkv", "m4v", "avi", "mts", "mxf"]
            let n = ((try? FileManager.default.contentsOfDirectory(atPath: dir)) ?? [])
                .filter { exts.contains(($0 as NSString).pathExtension.lowercased()) }.count
            let base = (dir as NSString).lastPathComponent
            let slug = base.lowercased().replacingOccurrences(of: "[^a-z0-9.]+", with: "-", options: .regularExpression)
                .trimmingCharacters(in: CharacterSet(charactersIn: "-."))
            newProject = FolderInfo(folder: dir, is_project: false, edit_dir: nil, videos: n, duration: nil, orientation: nil,
                                    name: slug.isEmpty ? "my-film" : slug, title: base, styles: nil, subfolders_with_videos: nil)
            do {
                let info = try await server.json(FolderInfo.self, "inspect", ["folder": .string(dir)])
                if info.is_project, let e = info.edit_dir { newProject = nil; await open(e) }
                else if newProject?.folder == dir || newProject?.folder == info.folder { newProject = info }
            } catch { self.error = error.localizedDescription }
            return
        }
        maintenance.stop()
        opening = recent.first(where: { $0.edit_dir == d })?.title ?? ""
        defer { opening = nil }
        trace("open \(d)")
        if d != editDir {
            prepTask?.cancel()
            askDraft = ""
            lastDrawing = nil
            showNotebook = false
            agent.stop()
            delivered = []; nextVersion = nil; renders = []
            if !exporting { exportDone = nil; exportLog = []; exportFailures = [] }
        }
        editDir = d
        if ProcessInfo.processInfo.environment["LOCALCUT_SELFTEST"] == nil {      // tests never become "last project"
            if !Demo.active { UserDefaults.standard.set(d, forKey: "lastProject") }
        }
        undoStack = []; redoStack = []
        await reload(cut: nil)
        guard editDir == d else { return }
        await refreshRenders()
        guard editDir == d else { return }
        startWatching()
        Task { await loadRecent() }
        prepTask?.cancel(); prepRunning = false; prep = nil; prepFinishedAt = nil
        prepWarnings = []
        stoppingPrep = false
        needsPrep = !FileManager.default.fileExists(atPath: d + "/work/takes_packed.md")
        attachToRunningPreparation(d)
        maintenance.begin(self, new: newlyCreated)
    }

    /// Make the folder a project (instant), open it, and start preparing the footage in the background.
    func createProject(_ info: FolderInfo, name: String, displayName: String = "", orientation: String, style: String, prepare: Bool = true) async {
        do {
            let r = try await server.json(EditDirReply.self, "create", ["body": .object([
                "folder": .string(info.folder), "name": .string(name), "display_name": .string(displayName), "orientation": .string(orientation),
                "style": .string(style), "prepare": .bool(prepare)])])
            newProject = nil
            await open(r.edit_dir, newlyCreated: true)
            if prepare, editDir == r.edit_dir { startPreparing() }
        } catch { self.error = error.localizedDescription }
    }

    /// One local worker, independent of the editor. Pass filenames as arguments, never shell source.
    func startPreparing(automatic: Bool = false) {
        guard let dir = editDir, !prepRunning else { return }
        let log = dir + "/work/app/prep.log"
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/nohup")
        let awake = UserDefaults.standard.bool(forKey: "keepAwakeWhilePreparing")
        process.arguments = (awake ? ["/usr/bin/caffeinate", "-i"] : []) +
            [Backend.executable, "app", "ingest", "--edit-dir", dir] + (automatic ? ["--auto"] : [])
        var env = Backend.environment.filter { !$0.key.hasPrefix("LOCALCUT_SNAPSHOT") }
        if ProcessInfo.processInfo.environment["LOCALCUT_SELFTEST"] == nil { env["LOCALCUT_NOTIFY"] = "1" }
        process.environment = env
        process.standardInput = FileHandle.nullDevice
        prepStarted = Date()
        prepRun = nil
        do {
            try FileManager.default.createDirectory(atPath: dir + "/work/app", withIntermediateDirectories: true)
            let fd = Darwin.open(log, O_WRONLY | O_APPEND | O_CREAT | O_NOFOLLOW, 0o600)
            guard fd >= 0 else { throw POSIXError(.EACCES) }
            let output = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
            process.standardOutput = output
            process.standardError = output
            try process.run()
        } catch {
            prepWarnings = ["Could not start preparation. " + error.localizedDescription]
            needsPrep = true
            return
        }
        prepWarnings = []
        prepFinishedAt = nil
        prep = PrepProgress(stage: "start", file: nil, done: 0, total: 0, fraction: 0, eta_s: 0, note: nil)
        followPreparation(dir, since: prepStarted.timeIntervalSince1970)
    }

    private func readPreparation(_ dir: String) -> PrepProgress? {
        guard let data = FileManager.default.contents(atPath: dir + "/work/app/prep.json") else { return nil }
        return try? JSONDecoder().decode(PrepProgress.self, from: data)
    }

    /// Only the current watcher may publish progress. A previous run's terminal record can still be on disk.
    func followPreparation(_ dir: String, since: Double = 0) {
        prepTask?.cancel()
        prepRunning = true
        stoppingPrep = false
        needsPrep = false
        prepTask = Task {
            var lastStage = ""
            var sawProcess = false
            while editDir == dir {
                do { try await Task.sleep(for: .milliseconds(500)) } catch { return }
                guard editDir == dir, !Task.isCancelled else { return }
                guard let p = readPreparation(dir),
                      (p.updated ?? 0) >= since || (p.state == "running" && p.alive) else {
                    if Date().timeIntervalSince(prepStarted) > 30 { break }
                    continue
                }
                prepRun = p.run
                if p != prep { prep = p }
                if p.stage != lastStage, lastStage == "speech" {
                    await reloadKeepingPlace(fromPreparation: true)
                    guard editDir == dir, !Task.isCancelled else { return }
                }
                lastStage = p.stage
                if ["done", "incomplete", "cancelled"].contains(p.stage) {
                    prepRunning = false
                    stoppingPrep = false
                    prepWarnings = p.warnings ?? []
                    needsPrep = p.stage != "done" || !prepWarnings.isEmpty
                    prepFinishedAt = p.stage == "done" ? Date() : nil
                    if p.stage != "done", let note = p.note { prepWarnings.append(note) }
                    await reloadKeepingPlace(fromPreparation: true)
                    guard !Task.isCancelled, editDir == dir else { return }
                    if !needsPrep {
                        do { try await Task.sleep(for: .seconds(6)) } catch { return }
                    }
                    if editDir == dir && !Task.isCancelled { prep = nil }
                    return
                }
                if p.alive { sawProcess = true }
                else if sawProcess || Date().timeIntervalSince(prepStarted) > 15 { break }
            }
            guard editDir == dir, !Task.isCancelled else { return }
            prepRunning = false
            stoppingPrep = false
            prepWarnings = ["Preparation stopped. Choose Prepare Footage to resume from cached work."]
            needsPrep = true
            prep = nil
        }
    }

    func attachToRunningPreparation(_ dir: String) {
        guard let p = readPreparation(dir) else { return }
        if p.state == "running", p.alive {
            prepStarted = Date()
            prep = p
            prepRun = p.run
            followPreparation(dir)
        } else if p.state != "done" || !(p.warnings ?? []).isEmpty {
            needsPrep = true
            prepWarnings = p.warnings ?? []
            if p.state != "done", let note = p.note { prepWarnings.append(note) }
            if p.state == "done" { prepFinishedAt = Date() }
        }
    }

    func stopPreparing() {
        guard let dir = editDir, prepRunning, !stoppingPrep else { return }
        stoppingPrep = true
        let run = prepStarted
        Task {
            struct Reply: Decodable { let requested: Bool }
            do {
                // Stop may be pressed before the worker has acquired the project lock.
                for _ in 0..<12 {
                    guard editDir == dir, prepRunning, prepStarted == run else { return }
                    if let token = prepRun {
                        let result = try await Backend.json(Reply.self, ["app", "ingest", "--edit-dir", dir, "--cancel", "--run", token])
                        if result.requested { return }
                    }
                    try await Task.sleep(for: .milliseconds(250))
                }
                throw Backend.Failure(message: "Could not request a stop. Try again.")
            } catch {
                guard editDir == dir, prepRunning, prepStarted == run else { return }
                stoppingPrep = false
                self.error = error.localizedDescription
            }
        }
    }

    var canInstallUpdate: Bool {
        opening == nil && !saving && !exporting && !prepRunning && !engine.isPlaying &&
        newProject == nil && !theater && NSApp.modalWindow == nil && AppDelegate.shared?.window?.attachedSheet == nil
    }

    func pauseForUpdate() {
        maintenance.stop()
        watchTimer?.invalidate()
        agent.stop()
    }

    func resumeAfterUpdate() {
        guard editDir != nil else { return }
        startWatching()
        maintenance.begin(self, new: false)
    }

    /// Back to the project gallery.
    func closeProject() {
        maintenance.stop()
        prepTask?.cancel()
        prepRunning = false
        stoppingPrep = false
        watchTimer?.invalidate()
        agent.stop()
        engine.pause()
        state = nil
        editDir = nil
        UserDefaults.standard.removeObject(forKey: "lastProject")
        Task { await loadRecent() }
    }

    private var cutPreferences: UserDefaults? {
        if ProcessInfo.processInfo.environment["LOCALCUT_SELFTEST"] != nil || Demo.active { return nil }
        return .standard
    }

    func reload(cut c: String?) async {
        do {
            guard let dir = editDir else { return }
            let key = "lastCut:" + URL(fileURLWithPath: dir).resolvingSymlinksInPath().path
            let preference = cutPreferences
            var args = baseArgs()
            args["cut"] = c.map(JSON.string)
            if c == nil, let saved = preference?.string(forKey: key) {
                args["preferred_cut"] = .string(saved)
            }
            let s = try await server.json(AppState.self, "state", args)
            guard editDir == dir else { return }
            preference?.set(s.cut, forKey: key)
            state = s
            cut = s.cut
            error = nil
            watchedMTime = cutMTime()
            await prepareReview()
            await engine.load(plan: s.plan, seekTo: c == nil ? 0 : nil)
        } catch { self.error = error.localizedDescription }
    }

    func switchCut(_ c: String) async {
        guard c != cut else { return }
        undoStack = []; redoStack = []
        delivered = []; nextVersion = nil
        if !exporting { exportDone = nil; exportLog = []; exportFailures = [] }
        await reload(cut: c)
        await refreshRenders()
    }

    // MARK: watching the cut list (Claude, an editor, another tool)
    private func cutMTime() -> Date? {
        guard let editDir else { return nil }
        let path = "\(editDir)/cuts/\(cut).yaml"
        return (try? FileManager.default.attributesOfItem(atPath: path))?[.modificationDate] as? Date
    }

    private func startWatching() {
        watchTimer?.invalidate()
        watchTimer = Timer.scheduledTimer(withTimeInterval: 1.0, repeats: true) { [weak self] _ in
            Task { @MainActor [weak self] in
                guard let self else { return }
                self.maintenance.tick(self)
                await self.checkForOutsideChange()
            }
        }
    }

    /// modification dates of everything the film depends on (see AppState.inputs)
    private func inputsStamp() -> [String: Date] {
        var out: [String: Date] = [:]
        for p in state?.inputs ?? [] {
            out[p] = (try? FileManager.default.attributesOfItem(atPath: p))?[.modificationDate] as? Date ?? .distantPast
        }
        return out
    }

    private func checkForOutsideChange() async {
        guard !saving, editDir != nil else { return }
        let m = cutMTime()
        let cutChanged = m != nil && m != watchedMTime
        // the agent may also change project.toml (music, levels), a style, the music file or graphics frames
        let inputsChanged = !cutChanged && inputsStamp() != watchedInputs
        guard cutChanged || inputsChanged else { return }
        if cutChanged { watchedMTime = m }
        watchedInputs = inputsStamp()
        try? await Task.sleep(for: .milliseconds(300))        // let the writer finish
        await reloadKeepingPlace()
    }

    /// Re-read state without moving the playhead (outside change, or after a review).
    func reloadKeepingPlace(fromPreparation: Bool = false) async {
        guard !fromPreparation || !saving else { return }
        let project = editDir, name = cut
        do {
            let s = try await server.json(AppState.self, "state", baseArgs())
            guard project == editDir, name == cut, !Task.isCancelled else { return }
            guard !fromPreparation || !saving else { return }
            // Background preparation changes thumbnails and subtitles, not the user's review choices.
            let sameReview = reviewing && s.review?.pending == true && state?.segments == s.segments &&
                review?.base_segments == s.review?.base_segments
            state = s
            watchedMTime = cutMTime()
            if !sameReview { await prepareReview() }
            guard project == editDir, name == cut, !Task.isCancelled else { return }
            await engine.load(plan: plan)
            await refreshRenders()
        } catch { self.error = error.localizedDescription }
    }

    private func prepareReview() async {
        rejected = []
        kept = []
        reviewIndex = 0
        showBefore = false
        beforePlan = nil
        guard let rv = state?.review, rv.pending, let base = rv.base_segments else { return }
        if let st = try? await server.json(AppState.self, "preview", baseArgs(body: .object(["segments": .array(base)]))) {
            beforePlan = st.plan
        }
        if let first = rv.changes.first, let t = first.t { engine.seek(max(0, t - 2)) }
    }

    func toggleReject(_ c: Change) { decide(c, keep: rejected.contains(c.id), advance: false) }

    /// Keep or undo one change; then (by default) move on to the next undecided one and play it.
    func decide(_ c: Change, keep: Bool, advance: Bool = true) {
        if keep { kept.insert(c.id); rejected.remove(c.id) } else { rejected.insert(c.id); kept.remove(c.id) }
        guard advance, let all = review?.changes, !all.isEmpty else { return }
        let start = all.firstIndex(where: { $0.id == c.id }) ?? reviewIndex
        let order = (1...all.count).map { (start + $0) % all.count }
        if let next = order.first(where: { !isDecided(all[$0]) }) { reviewIndex = next; jump(to: all[next]) }
    }

    func isDecided(_ c: Change) -> Bool { kept.contains(c.id) || rejected.contains(c.id) }

    /// The review bar's ‹ ›: step through the changes, playing each one.
    func stepReview(_ d: Int) {
        guard let all = review?.changes, !all.isEmpty else { return }
        reviewIndex = (reviewIndex + d + all.count) % all.count
        jump(to: all[reviewIndex])
    }

    func setBefore(_ before: Bool) async {
        guard before != showBefore, state != nil else { return }
        showBefore = before
        await engine.load(plan: plan)
    }

    func jump(to c: Change) {
        if let k = review?.changes.firstIndex(where: { $0.id == c.id }) { reviewIndex = k }
        if let t = c.t { engine.seek(max(0, t - 2), play: true) }
    }

    /// Finish the review: rejected changes are undone, the rest kept. all: true = accept / reject everything.
    func finishReview(rejectAll: Bool = false) async {
        guard let rv = state?.review, let old = state?.segments else { return }
        let ids = rejectAll ? rv.changes.map { $0.id } : Array(rejected)
        saving = true
        defer { saving = false }
        do {
            let s = try await server.json(AppState.self, "resolve", baseArgs(body: .object([
                "rejected": .array(ids.map { .string($0) }),
                "kept": .array(kept.map { .string($0) })
            ])))
            if s.segments != old { undoStack.append(old); redoStack = [] }
            state = s
            watchedMTime = cutMTime()
            await prepareReview()
            await engine.load(plan: s.plan)
        } catch { self.error = error.localizedDescription }
    }

    // MARK: fine-tuning
    /// Move a shot's start or end by whole frames (1/30 s).
    func nudge(segment i: Int, edge: String, frames: Int) async {
        guard var segs = currentSegments, i < segs.count, let v = segs[i][edge]?.double,
              let a = segs[i]["in"]?.double, let b = segs[i]["out"]?.double else { return }
        var nv = ((v + Double(frames) / 30.0) * 1000).rounded() / 1000
        if edge == "in" { nv = min(max(0, nv), b - 0.1) } else { nv = max(nv, a + 0.1) }
        segs[i][edge] = .number(nv)
        if segs[i]["max_out"] != nil, edge == "out" { segs[i]["max_out"] = .number(max(nv, segs[i]["max_out"]?.double ?? nv)) }
        await commit(segs)
    }

    // MARK: timeline editing
    /// Trim one edge of a shot by `delta` source seconds (only that edge changes; the other stays exactly as
    /// written in the cut list). A change under 1 ms is not an edit.
    func trim(segment i: Int, edge: String, delta: Double) async {
        guard abs(delta) >= 0.001, var segs = currentSegments, i < segs.count,
              let a = segs[i]["in"]?.double, let b = segs[i]["out"]?.double else { return }
        if edge == "in" {
            segs[i]["in"] = .number(((min(b - 0.1, max(0, a + delta))) * 1000).rounded() / 1000)
        } else {
            let nb = ((max(a + 0.1, b + delta)) * 1000).rounded() / 1000
            segs[i]["out"] = .number(nb)
            if let mo = segs[i]["max_out"]?.double, mo < nb { segs[i]["max_out"] = .number(nb) }
        }
        await commit(segs)
    }

    /// Cut the shot under the playhead in two (⌘B).
    func splitAtPlayhead() async {
        let t = engine.time
        guard var segs = currentSegments, let r = state?.plan?.ranges.first(where: { t > $0.t + 0.1 && t < $0.t + $0.dur - 0.1 }),
              r.i < segs.count else { return }
        let cut = ((r.start + (t - r.t) * r.speed) * 1000).rounded() / 1000
        guard cut > r.start + 0.05, cut < r.end - 0.05 else { return }
        var a = segs[r.i], b = segs[r.i]
        a["out"] = .number(cut)
        b["in"] = .number(cut)
        a["max_out"] = nil; b["anchor"] = nil; b["captions"] = nil; b["overlays"] = nil; b["hold"] = nil
        if let subs = segs[r.i]["subs"]?.array {
            a["subs"] = .array(subs.filter { ($0.array?[0].double ?? 0) < cut })
            b["subs"] = .array(subs.filter { ($0.array?[0].double ?? 0) >= cut })
        }
        if let label = segs[r.i]["label"]?.string { b["label"] = .string(label + " (2)") }
        segs[r.i] = a
        segs.insert(b, at: r.i + 1)
        await commit(segs)
        selection = r.i + 1
    }

    /// Change one property of a shot (nil removes it, i.e. back to the default).
    func setProperty(segment i: Int, _ key: String, _ value: JSON?) async {
        guard var segs = currentSegments, i < segs.count, segs[i][key] != value else { return }
        if let value { segs[i][key] = value } else if case .object(var o) = segs[i] { o.removeValue(forKey: key); segs[i] = .object(o) }
        await commit(segs)
    }

    /// Move one shot to a new position (0-based, in the final order).
    func moveShot(_ i: Int, to j: Int) async {
        guard var segs = currentSegments, i < segs.count, i != j else { return }
        let s = segs.remove(at: i)
        segs.insert(s, at: max(0, min(segs.count, j)))
        await commit(segs)
        selection = max(0, min(segs.count - 1, j))
    }

    // MARK: context for Claude (work/app/context.json)
    private var lastContextWrite = Date.distantPast
    func writeContext(drawing: String? = nil, force: Bool = false) {
        guard ProcessInfo.processInfo.environment["LOCALCUT_SELFTEST_DESIGN"] == nil else { return }
        guard let editDir, state != nil else { return }
        if !force, Date().timeIntervalSince(lastContextWrite) < 1.0 { return }
        lastContextWrite = Date()
        let t = engine.time
        var shot: [String: Any]? = nil
        if let r = state?.plan?.ranges.first(where: { t >= $0.t && t < $0.t + $0.dur }) {
            shot = ["index": r.i, "number": r.i + 1, "label": r.label, "source": r.source,
                    "source_time": ((r.start + (t - r.t) * r.speed) * 1000).rounded() / 1000,
                    "in": r.start, "out": r.end,
                    "subtitles": r.subs.map { ["zh": $0.zh, "en": $0.en] }]
        }
        var ctx: [String: Any] = ["cut": cut, "cut_list": "cuts/\(cut).yaml", "edit_dir": editDir,
                                  "playhead": (t * 100).rounded() / 100, "film_length": state?.plan?.total ?? 0,
                                  "updated": ISO8601DateFormatter().string(from: Date()),
                                  "review_pending": reviewing]
        if let shot { ctx["shot"] = shot }
        if let sel = selection { ctx["selected_shot"] = sel + 1 }
        if let drawing { ctx["drawing"] = drawing; lastDrawing = drawing } else if let d = lastDrawing { ctx["drawing"] = d }
        let dir = "\(editDir)/work/app"
        try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
        if let data = try? JSONSerialization.data(withJSONObject: ctx, options: [.prettyPrinted, .sortedKeys]) {
            try? data.write(to: URL(fileURLWithPath: dir + "/context.json"), options: .atomic)
        }
    }
    private var lastDrawing: String?

    /// Send a request to Claude, anchored to where the user is.
    func tellClaude(_ text: String, drawing: String? = nil) {
        writeContext(drawing: drawing, force: true)
        let t = engine.time
        var where_ = "[at \(timecode(t))"
        if let i = segmentIndex(at: t) { where_ += ", shot \(i + 1)" }
        where_ += "]"
        var msg = "\(where_) \(text)"
        if let drawing { msg += " [I drew on this frame: \(drawing)]" }
        if !Demo.active { command = .showClaude }
        agent.say(msg)
    }

    func loadSettings() async {
        settings = try? await server.json(ProjectSettings.self, "settings", baseArgs())
    }

    /// Change one or more project settings; applied right away (the film is re-planned and the preview rebuilt).
    func updateSettings(_ changes: [String: JSON]) async {
        do {
            let r = try await server.json(SettingsReply.self, "set_settings", baseArgs(body: .object(changes)))
            settings = r.settings
            await apply(r.state)
            Task { await loadRecent() }
        } catch { self.error = error.localizedDescription; await loadSettings() }
    }

    // MARK: style library
    @Published var styles: [StyleItem] = []
    @Published var showStyleLibrary = false
    var styleUserDir = ""
    var styleBuiltinDir = ""

    func loadStyles() async {
        do {
            let r = try await server.json(StylesReply.self, "styles", [:])
            if r.styles != styles { styles = r.styles }
            styleUserDir = r.user_dir
            styleBuiltinDir = r.builtin_dir ?? ""
        } catch { trace("styles: \(error)") }
    }

    @discardableResult
    func styleCall(_ method: String, _ body: [String: JSON]) async -> StylesReply? {
        do {
            let r = try await server.json(StylesReply.self, method, ["body": .object(body)])
            styles = r.styles
            return r
        } catch { self.error = error.localizedDescription; return nil }
    }

    /// Real frame (the shot under the playhead) before/after a style's colour look.
    func stylePreview(_ name: String) async -> StylePreviewReply? {
        var body: [String: JSON] = ["name": .string(name)]
        let t = engine.time
        if let r = state?.plan?.ranges.first(where: { t >= $0.t && t < $0.t + $0.dur }), let path = r.path {
            body["source"] = .string(path)
            body["source_time"] = .number(r.start + (t - r.t) * r.speed)
        }
        return try? await server.json(StylePreviewReply.self, "style_preview", baseArgs(body: .object(body)))
    }

    /// Hand a style job to Claude (it writes the files in the style library; the library refreshes on its own).
    func askClaudeAboutStyle(_ message: String) {
        command = .showClaude
        agent.say(message)
    }

    func loadHistory() async {
        if let h = try? await server.json(HistoryReply.self, "history", baseArgs()) { history = h.versions }
    }

    /// Go back to an earlier saved version (an ordinary edit: ⌘Z undoes it).
    func restore(_ v: SavedVersion) async {
        guard let old = currentSegments, !reviewing else { return }
        do {
            let s = try await server.json(AppState.self, "restore", baseArgs(body: .object(["id": .string(v.id)])))
            if s.segments != old { undoStack.append(old); redoStack = [] }
            await apply(s)
            await loadHistory()
        } catch { self.error = error.localizedDescription }
    }

    func refreshRenders() async {
        let project = editDir, requestedCut = cut
        let reply = try? await server.json(RendersReply.self, "renders", baseArgs())
        guard project == editDir, requestedCut == cut else { return }
        historyUnavailable = reply == nil
        renders = reply?.renders ?? []
        delivered = reply?.videos ?? []
        nextVersion = reply?.next_version
    }

    // MARK: editing
    let server = BackendServer.shared
    /// Bumped whenever a new plan is applied (lets views drop drag previews exactly when the result lands).
    @Published private(set) var planVersion = 0
    private var latestRequested: (segments: [JSON], origin: String)?
    /// The segment list including edits whose save hasn't come back yet.
    private var working: [JSON]?
    var currentSegments: [JSON]? { working ?? state?.segments }

    func baseArgs(body: JSON? = nil) -> [String: JSON] {
        var a: [String: JSON] = ["edit_dir": .string(editDir ?? ""), "cut": .string(cut)]
        if let body { a["body"] = body }
        return a
    }

    private func apply(_ s: AppState, rebuildPreview: Bool = true) async {
        state = s
        error = nil
        watchedMTime = cutMTime()
        if rebuildPreview { await engine.load(plan: plan) }
    }

    /// Every edit: record undo, show it, save in the background. Rapid edits coalesce: while a save is running,
    /// only the newest list is kept and sent next. An edit that changes nothing is ignored (no undo step).
    private func commit(_ segments: [JSON], recordUndo: Bool = true, origin: String = "edit") async {
        guard let old = currentSegments, !reviewing, segments != old else { return }
        if recordUndo { undoStack.append(old); redoStack = [] }
        working = segments                                 // later edits build on this one immediately
        latestRequested = (segments, latestRequested == nil ? origin : "save")
        guard !saving else { return }
        saving = true
        defer { saving = false }
        while let request = latestRequested {
            latestRequested = nil
            do {
                let s = try await server.json(AppState.self, "save", baseArgs(body: .object([
                    "segments": .array(request.segments), "origin": .string(request.origin)])))
                if latestRequested == nil { working = nil; await apply(s) }
            } catch {
                self.error = error.localizedDescription
                working = nil
                await reloadKeepingPlace()                     // resync with what is on disk
            }
        }
    }

    func undo() async {
        guard let prev = undoStack.popLast(), let cur = currentSegments else { return }
        redoStack.append(cur)
        await commit(prev, recordUndo: false, origin: "undo")
    }
    func redo() async {
        guard let next = redoStack.popLast(), let cur = currentSegments else { return }
        undoStack.append(cur)
        await commit(next, recordUndo: false, origin: "redo")
    }

    func move(from: IndexSet, to: Int) async {
        guard var segs = currentSegments else { return }
        segs.move(fromOffsets: from, toOffset: to)
        await commit(segs)
    }

    func delete(_ i: Int) async {
        guard var segs = currentSegments, segs.count > 1, i < segs.count else { return }
        segs.remove(at: i)
        await commit(segs)
    }

    /// Edit one subtitle line. lang: 2 = first language (e.g. Chinese), 3 = second (e.g. English).
    func editSubtitle(segment i: Int, line k: Int, lang: Int, text: String) async {
        guard var segs = currentSegments, i < segs.count, var subs = segs[i]["subs"]?.array, k < subs.count,
              var row = subs[k].array, row.count >= 4 else { return }
        if row[lang].string == text { return }
        row[lang] = .string(text)
        subs[k] = .array(row)
        segs[i]["subs"] = .array(subs)
        await commit(segs)
    }

    /// "Delete this sentence": trim the segment around a subtitle line, or split it when the line is in the middle.
    func removeSentence(segment i: Int, line k: Int) async {
        guard var segs = currentSegments, i < segs.count, let subs = segs[i]["subs"]?.array, k < subs.count,
              let segIn = segs[i]["in"]?.double, let segOut = segs[i]["out"]?.double else { return }
        let rows = subs.compactMap { $0.array }
        guard rows.count == subs.count else { return }
        func t(_ r: [JSON], _ j: Int) -> Double { r[j].double ?? 0 }
        let pad = 0.12
        if rows.count == 1 { return await delete(i) }
        var seg = segs[i]
        if k == 0 {
            seg["in"] = .number(max(segIn, t(rows[1], 0) - pad))
            seg["subs"] = .array(Array(subs.dropFirst()))
            segs[i] = seg
        } else if k == rows.count - 1 {
            seg["out"] = .number(min(segOut, t(rows[k - 1], 1) + pad))
            seg["subs"] = .array(Array(subs.dropLast()))
            segs[i] = seg
        } else {
            var a = seg, b = seg
            a["out"] = .number(t(rows[k - 1], 1) + pad)
            a["subs"] = .array(Array(subs[..<k]))
            b["in"] = .number(t(rows[k + 1], 0) - pad)
            b["subs"] = .array(Array(subs[(k + 1)...]))
            b["anchor"] = nil
            b["captions"] = nil
            segs[i] = a
            segs.insert(b, at: i + 1)
        }
        await commit(segs)
    }

    func segmentIndex(at t: Double) -> Int? {
        plan?.ranges.first(where: { t >= $0.t && t < $0.t + $0.dur })?.i
    }

    // MARK: AI
    // MARK: export
    // MARK: covers (edit/covers/ — usually made by the agent; the chosen one is embedded on export)
    @Published var covers: CoversReply?

    func loadCovers() async {
        guard let editDir else { return }
        if let r = try? await server.json(CoversReply.self, "covers", ["edit_dir": .string(editDir)]), r != covers { covers = r }
    }

    func setCover(path: String? = nil, intro: Bool? = nil) async {
        guard let editDir else { return }
        var body: [String: JSON] = [:]
        if let path { body["path"] = .string(path) }
        if let intro { body["intro"] = .bool(intro) }
        do { covers = try await server.json(CoversReply.self, "set_cover", ["edit_dir": .string(editDir), "body": .object(body)]) }
        catch { self.error = error.localizedDescription }
    }

    /// The frame under the playhead becomes a cover (saved in covers/) and is chosen.
    func coverFromCurrentFrame() async {
        guard let editDir, let img = await engine.snapshot(at: engine.time) else { return }
        let dir = editDir + "/covers"
        try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
        let path = dir + "/frame-" + timecode(engine.time).replacingOccurrences(of: ":", with: "-") + ".png"
        let rep = NSBitmapImageRep(cgImage: img)
        guard let data = rep.representation(using: .png, properties: [:]) else { return }
        try? data.write(to: URL(fileURLWithPath: path))
        await setCover(path: path)
    }

    /// What the self-check failed on, in plain lines (shown in the Export sheet).
    @Published var exportFailures: [String] = []

    /// Why the last export stopped, in one sentence (the details are in exportLog).
    var exportReason: String {
        let lines = exportLog.filter { !$0.hasPrefix("▸") && !$0.trimmingCharacters(in: .whitespaces).isEmpty }
        if let e = lines.last(where: { $0.contains("Error:") || $0.hasPrefix("error") || $0.contains("failed") }) {
            return e.components(separatedBy: "Error: ").last ?? e
        }
        return lines.last ?? "The last step didn't finish."
    }

    func export(resolution: Int, bitrate: Int, force: Bool = false) async {
        guard let editDir, !exporting else { return }
        exporting = true; exportDone = nil; exportLog = []
        let activity = ProcessInfo.processInfo.beginActivity(options: [.userInitiated, .idleSystemSleepDisabled], reason: "Exporting video")
        defer { ProcessInfo.processInfo.endActivity(activity) }
        engine.pause()
        let cut = self.cut
        let steps: [(String, [String])] = [
            ("Making the full-quality video", ["render", "--final", "--res", String(resolution), "--bitrate", String(bitrate), "--cut", cut, "--edit-dir", editDir]),
            ("Checking it", ["verify", "--cut", cut, "--edit-dir", editDir]),
            ("Putting it in your exports folder", ["deliver", "--cut", cut, "--edit-dir", editDir, "--render", "__NEWEST__"]
                + (force ? ["--accept-rules"] : [])),
        ]
        var ok = true
        for (label, var args) in steps {
            exportLog.append("▸ \(label)")
            if args.contains("__NEWEST__") {
                // The user may be viewing a different project by the time rendering finishes.
                let argsForCut: [String: JSON] = ["edit_dir": .string(editDir), "cut": .string(cut)]
                let reply = try? await server.json(RendersReply.self, "renders", argsForCut)
                let newest = reply?.renders.filter { $0.cut == cut && $0.mode == "final" && !$0.nomusic }.max { $0.mtime < $1.mtime }
                guard let newest else { ok = false; break }
                args = args.map { $0 == "__NEWEST__" ? newest.name : $0 }
            }
            var rc: Int32 = -1
            for await ev in Backend.stream(args, cwd: editDir) {
                switch ev {
                case .line(let line):
                    exportLog.append(line)
                    if exportLog.count > 400 { exportLog.removeFirst(100) }
                case .exit(let code): rc = code
                }
            }
            if rc != 0 { ok = false; break }
        }
        guard self.editDir == editDir, self.cut == cut else {
            exporting = false; exportDone = nil; exportLog = []; exportFailures = []
            await refreshRenders()
            return
        }
        exportFailures = ok ? [] : exportLog.filter { $0.hasPrefix("- FAIL") }.map { String($0.dropFirst(7)) }
        exportDone = ok
        exporting = false
        await refreshRenders()
    }

    /// The self-check failed but the user wants the film anyway: deliver the newest final as it is.
    func exportAnyway() async {
        guard let editDir, !exporting else { return }
        await refreshRenders()
        guard let newest = renders.filter({ $0.cut == cut && $0.mode == "final" && !$0.nomusic }).max(by: { $0.mtime < $1.mtime }) else { return }
        exporting = true; exportDone = nil
        exportLog.append("▸ Putting it in your exports folder (checks overridden)")
        var rc: Int32 = -1
        for await ev in Backend.stream(["deliver", "--cut", cut, "--edit-dir", editDir, "--render", newest.name, "--force"], cwd: editDir) {
            switch ev {
            case .line(let line): exportLog.append(line)
            case .exit(let code): rc = code
            }
        }
        exportDone = rc == 0
        if rc == 0 { exportFailures = [] }
        exporting = false
        await refreshRenders()
    }

    func revealExports() {
        guard let s = state else { return }
        let folder = URL(fileURLWithPath: s.project.exports)
        do {
            try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
            if !NSWorkspace.shared.open(folder) { error = "Could not open the exports folder." }
        } catch { self.error = error.localizedDescription }
    }
}
