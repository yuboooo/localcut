import AppKit
import Foundation

/// Only the open project gets automatic work. Cached preparation can outlive the UI.
/// A separate, explicitly enabled review belongs to this window and yields to editing.
@MainActor
final class Maintenance {
    private(set) var lastCheck: String?
    private let unavailable = "Could not check footage. Check the drive and clip names."
    private var check: Task<Void, Never>?
    private var review: Task<Void, Never>?
    private var nextCheck = Date.distantPast
    private var nextReview = Date.distantPast
    private var agent: AgentKind?
    private var generation = UUID()
    private var inputMonitor: Any?
    private var lastInput = Date()

    private static func key(_ dir: String, _ agent: AgentKind) -> String {
        "backgroundReview." + agent.rawValue + "." + dir
    }

    func enabled(_ store: Store) -> Bool {
        guard let dir = store.editDir, let kind = store.agents.agent(for: dir) else { return false }
        return UserDefaults.standard.bool(forKey: Self.key(dir, kind))
    }

    func setEnabled(_ value: Bool, store: Store) {
        guard let dir = store.editDir, let kind = store.agents.agent(for: dir) else { return }
        UserDefaults.standard.set(value, forKey: Self.key(dir, kind))
        store.objectWillChange.send()
        store.reviewStatus = nil
        changed()
    }

    func changed() {
        lastInput = Date()
        nextReview = lastInput.addingTimeInterval(90)
        cancelReview()
    }

    private func cancelReview() {
        if review != nil { nextReview = Date().addingTimeInterval(90) }
        review?.cancel()
        review = nil
    }

    func stop() {
        lastCheck = nil
        generation = UUID()
        check?.cancel()
        check = nil
        cancelReview()
        if let inputMonitor { NSEvent.removeMonitor(inputMonitor) }
        inputMonitor = nil
    }

    func begin(_ store: Store, new: Bool) {
        stop()
        guard !Demo.active else { return }
        let env = ProcessInfo.processInfo.environment
        guard env["LOCALCUT_SELFTEST"] == nil || env["LOCALCUT_SELFTEST_MAINTENANCE"] != nil else { return }
        store.reviewStatus = nil
        changed()
        nextCheck = new ? Date().addingTimeInterval(90) : .distantPast
        inputMonitor = NSEvent.addLocalMonitorForEvents(matching: [.keyDown, .leftMouseDown, .rightMouseDown, .scrollWheel]) { [weak self] event in
            self?.lastInput = Date()
            self?.cancelReview()
            return event
        }
        tick(store)
    }

    func activated() { nextCheck = .distantPast }

    func tick(_ store: Store) {
        guard inputMonitor != nil, let dir = store.editDir, store.state != nil else { return }
        let kind = store.agents.agent(for: dir)
        if kind != agent {
            agent = kind
            store.reviewStatus = nil
            changed()
        }
        if store.exporting || store.prepRunning || store.saving || store.engine.isPlaying || store.opening != nil {
            cancelReview()
            return
        }
        let now = Date()
        if now >= nextCheck, check == nil, review == nil {
            nextCheck = now.addingTimeInterval(90)
            checkFootage(store, dir: dir)
        }
        guard now.timeIntervalSince(store.agent.lastOutput) >= 90, !store.reviewing, !store.showNotebook, !store.showSettings,
              ProcessInfo.processInfo.environment["LOCALCUT_SELFTEST"] == nil,
              let kind, enabled(store) else { cancelReview(); return }
        guard check == nil, review == nil, now >= nextReview, now.timeIntervalSince(lastInput) >= 90 else { return }
        nextReview = now.addingTimeInterval(900)
        review = Task { [weak store] in
            struct Reply: Decodable { let state: String }
            defer { if !Task.isCancelled { self.review = nil } }
            guard !Task.isCancelled else { return }
            let result = try? await Backend.json(Reply.self, [
                "reflect", "--enabled", "--agent", kind.rawValue, "--edit-dir", dir
            ])
            guard !Task.isCancelled, let store, store.editDir == dir else { return }
            switch result?.state {
            case "done", "idle": store.reviewStatus = nil
            case "budget": store.reviewStatus = "Background review paused to limit usage."
            case "timeout": store.reviewStatus = "Review timed out. You can keep editing."
            case nil, "error": store.reviewStatus = "Review unavailable. Check your agent sign-in and version."
            default: break
            }
        }
    }

    private func checkFootage(_ store: Store, dir: String) {
        let token = generation
        check = Task { [weak store] in
            struct Plan: Decodable { let action: String }
            defer { if self.generation == token { self.check = nil } }
            let result = try? await Backend.json(Plan.self, ["app", "ingest", "--check", "--edit-dir", dir])
            guard !Task.isCancelled, self.generation == token, let store, store.editDir == dir,
                  !store.prepRunning, !store.exporting else { return }
            self.lastCheck = result?.action
            trace("maintenance: " + (result?.action ?? "check failed"))
            switch result?.action {
            case "prepare":
                if store.engine.isPlaying || store.saving { self.nextCheck = .distantPast }
                else { store.startPreparing(automatic: true) }
            case "running": store.attachToRunningPreparation(dir)
            case "paused": store.needsPrep = true
            case "unavailable", nil:
                store.needsPrep = true
                store.prepWarnings = [self.unavailable]
            case "ready":
                if store.prepWarnings.isEmpty || store.prepWarnings == [self.unavailable] {
                    store.prepWarnings = []
                    store.needsPrep = false
                }
            default: break
            }
        }
    }
}
