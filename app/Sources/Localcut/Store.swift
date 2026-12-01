import Foundation
import AppKit
import SwiftUI

/// What the user sees and does. Every edit is: change the segment list → `localcut app save` → new plan →
/// rebuild the preview. Undo/redo are snapshots of the segment list.
struct SubRef: Equatable { var segment: Int; var line: Int }

/// Menu-bar commands routed to the editor view.
enum UICommand: Equatable { case export, draw, playPause, back, forward }

@MainActor
final class Store: ObservableObject {
    @Published var editDir: String?
    @Published var state: AppState?
    @Published var cut: String = "main"
    @Published var error: String?
    @Published var saving = false
    @Published var recent: [ProjectEntry] = []
    @Published var renders: [RenderItem] = []
    @Published var staleTranslation: SubRef?
    @Published var command: UICommand?

    // AI
    enum AIPhase: Equatable { case idle, thinking(String), proposal, failed(String) }
    @Published var ai: AIPhase = .idle
    @Published var proposal: Proposal?
    private var lastRequest: (text: String, t: Double?, image: String?)?
    private var aiTask: Task<Void, Never>?

    // export
    @Published var exporting = false
    @Published var exportLog: [String] = []
    @Published var exportDone: Bool? = nil

    private var undoStack: [[JSON]] = []
    private var redoStack: [[JSON]] = []
    let engine = PreviewEngine()

    var plan: Plan? { proposal?.state?.plan ?? state?.plan }
    var showingProposal: Bool { proposal?.state != nil }
    var canUndo: Bool { !undoStack.isEmpty }
    var canRedo: Bool { !redoStack.isEmpty }

    func cli(_ args: [String]) -> [String] {
        var a = args
        if let editDir { a += ["--edit-dir", editDir] }
        return a
    }

    // MARK: projects
    func loadRecent() async {
        if let r = try? await Backend.json(ProjectsReply.self, ["app", "projects"]) { recent = r.projects }
    }

    func open(_ dir: String) async {
        var d = dir
        if FileManager.default.fileExists(atPath: d + "/edit/project.toml") { d += "/edit" }
        guard FileManager.default.fileExists(atPath: d + "/project.toml") else {
            error = "This folder isn't a localcut project yet. Ask your agent to start one (localcut init)."
            return
        }
        trace("open \(d)")
        editDir = d
        UserDefaults.standard.set(d, forKey: "lastProject")
        undoStack = []; redoStack = []; proposal = nil; ai = .idle
        await reload(cut: nil)
        await refreshRenders()
    }

    func reload(cut c: String?) async {
        do {
            var args = ["app", "state"]
            if let c { args += ["--cut", c] }
            trace("reload: calling state")
            let s = try await Backend.json(AppState.self, cli(args))
            trace("reload: got state, ranges=\(s.plan?.ranges.count ?? -1)")
            state = s
            cut = s.cut
            error = nil
            await engine.load(plan: s.plan, canvas: s.project.canvas, seekTo: c == nil ? 0 : nil)
            trace("reload: engine loaded")
        } catch { trace("reload error \(error)"); self.error = error.localizedDescription }
    }

    func switchCut(_ c: String) async {
        guard c != cut else { return }
        undoStack = []; redoStack = []; discardProposal()
        await reload(cut: c)
    }

    func refreshRenders() async {
        if let r = try? await Backend.json(RendersReply.self, cli(["app", "renders"])) { renders = r.renders }
    }

    // MARK: editing
    private func commit(_ segments: [JSON], recordUndo: Bool = true) async {
        guard let old = state?.segments else { return }
        if recordUndo { undoStack.append(old); redoStack = [] }
        saving = true
        defer { saving = false }
        do {
            let body = try JSONEncoder().encode(["segments": segments])
            let s = try await Backend.json(AppState.self, cli(["app", "save", "--cut", cut]), stdin: body)
            state = s
            error = nil
            await engine.load(plan: s.plan, canvas: s.project.canvas)
        } catch {
            if recordUndo { _ = undoStack.popLast() }
            self.error = error.localizedDescription
        }
    }

    func undo() async {
        guard let prev = undoStack.popLast(), let cur = state?.segments else { return }
        redoStack.append(cur)
        await commit(prev, recordUndo: false)
    }
    func redo() async {
        guard let next = redoStack.popLast(), let cur = state?.segments else { return }
        undoStack.append(cur)
        await commit(next, recordUndo: false)
    }

    func move(from: IndexSet, to: Int) async {
        guard var segs = state?.segments else { return }
        segs.move(fromOffsets: from, toOffset: to)
        await commit(segs)
    }

    func delete(_ i: Int) async {
        guard var segs = state?.segments, segs.count > 1, i < segs.count else { return }
        segs.remove(at: i)
        await commit(segs)
    }

    func duplicateCheckIndex(_ i: Int) -> Bool { (state?.segments.count ?? 0) > i }

    /// Edit one subtitle line. lang: 2 = first language (e.g. Chinese), 3 = second (e.g. English).
    func editSubtitle(segment i: Int, line k: Int, lang: Int, text: String) async {
        guard var segs = state?.segments, i < segs.count, var subs = segs[i]["subs"]?.array, k < subs.count,
              var row = subs[k].array, row.count >= 4 else { return }
        if row[lang].string == text { return }
        row[lang] = .string(text)
        subs[k] = .array(row)
        segs[i]["subs"] = .array(subs)
        await commit(segs)
    }

    /// "Delete this sentence": trim the segment around a subtitle line, or split it when the line is in the middle.
    func removeSentence(segment i: Int, line k: Int) async {
        guard var segs = state?.segments, i < segs.count, let subs = segs[i]["subs"]?.array, k < subs.count,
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
    func ask(_ text: String, at t: Double?, image: String? = nil, retry: String? = nil) {
        guard editDir != nil else { return }
        lastRequest = (text, t, image)
        ai = .thinking(text.isEmpty ? "Looking at your drawing…" : text)
        engine.pause()
        aiTask?.cancel()
        aiTask = Task {
            let activity = ProcessInfo.processInfo.beginActivity(options: .userInitiated, reason: "AI edit")
            defer { ProcessInfo.processInfo.endActivity(activity) }
            var args = ["app", "propose", "--cut", cut, "--text", text]
            if let t { args += ["--t", String(format: "%.3f", t)] }
            if let image { args += ["--image", image] }
            if let retry { args += ["--retry", retry] }
            do {
                let p = try await Backend.json(Proposal.self, cli(args))
                if Task.isCancelled { return }
                if p.changed, let s = p.state {
                    proposal = p
                    ai = .proposal
                    await engine.load(plan: s.plan, canvas: s.project.canvas, seekTo: max(0, (t ?? 0) - 2), autoplay: true)
                } else {
                    proposal = nil
                    ai = .failed(p.summary)
                }
            } catch {
                if !Task.isCancelled { ai = .failed(error.localizedDescription) }
            }
        }
    }

    func cancelAI() { aiTask?.cancel(); ai = .idle }

    func keepProposal() async {
        guard let p = proposal, let old = state?.segments else { return }
        do {
            let s = try await Backend.json(AppState.self, cli(["app", "accept", "--cut", cut, "--id", p.id]))
            undoStack.append(old); redoStack = []
            state = s
            proposal = nil
            ai = .idle
            await engine.load(plan: s.plan, canvas: s.project.canvas)
        } catch { ai = .failed(error.localizedDescription) }
    }

    func tryAgain() {
        guard let r = lastRequest else { return }
        let prev = proposal?.id
        discardProposal(reload: false)
        ask(r.text, at: r.t, image: r.image, retry: prev)
    }

    func discardProposal(reload: Bool = true) {
        let had = proposal != nil
        proposal = nil
        ai = .idle
        if had, reload, let s = state { Task { await engine.load(plan: s.plan, canvas: s.project.canvas) } }
    }

    // MARK: export
    func export() async {
        guard let editDir, !exporting else { return }
        exporting = true; exportDone = nil; exportLog = []
        let activity = ProcessInfo.processInfo.beginActivity(options: [.userInitiated, .idleSystemSleepDisabled], reason: "Exporting video")
        defer { ProcessInfo.processInfo.endActivity(activity) }
        engine.pause()
        let steps: [(String, [String])] = [
            ("Making the full-quality video", ["render", "--final", "--cut", cut, "--edit-dir", editDir]),
            ("Checking it", ["verify", "--cut", cut, "--edit-dir", editDir]),
            ("Putting it in your exports folder", ["deliver", "--cut", cut, "--edit-dir", editDir, "--render", "__NEWEST__"]),
        ]
        var ok = true
        for (label, var args) in steps {
            exportLog.append("▸ \(label)")
            if args.contains("__NEWEST__") {
                await refreshRenders()
                let newest = renders.filter { $0.cut == cut && $0.mode == "final" && !$0.nomusic }.max { $0.mtime < $1.mtime }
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
        exportDone = ok
        exporting = false
        await refreshRenders()
    }

    func revealExports() {
        guard let s = state else { return }
        NSWorkspace.shared.open(URL(fileURLWithPath: s.project.exports))
    }
}
