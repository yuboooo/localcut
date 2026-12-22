import SwiftUI
import AppKit

struct ReleaseCheck: Decodable {
    let current: String
    let latest: String?
    let notes: String?
    let sha: String?
    let available: Bool
    let checkedAt: TimeInterval?
}

struct UpdateStatus: Decodable {
    let current: String
    let checkedAt: TimeInterval?
    let installedCommit: String?
}

/// Keep the startup policy independent of distribution. A packaged build can supply Sparkle here.
@MainActor
protocol UpdateProvider {
    func status() async throws -> UpdateStatus
    func check(cached: Bool) async throws -> ReleaseCheck
    func installAndRestart(_ release: ReleaseCheck,
                           progress: @escaping @MainActor @Sendable (String) -> Void) async throws
}

struct SourceUpdates: UpdateProvider {
    static var installed: Bool {
        Bundle.main.bundleURL.standardizedFileURL.path == NSHomeDirectory() + "/Applications/localcut.app"
    }

    func status() async throws -> UpdateStatus {
        try await Backend.json(UpdateStatus.self, ["update", "--status", "--json"])
    }

    func check(cached: Bool) async throws -> ReleaseCheck {
        let args = ["update", "--check", "--json"] + (cached ? ["--cached"] : [])
        return try JSONDecoder().decode(ReleaseCheck.self, from: await Backend.run(args))
    }

    func installAndRestart(_ release: ReleaseCheck,
                           progress: @escaping @MainActor @Sendable (String) -> Void) async throws {
        guard Self.installed, let sha = release.sha else {
            throw Backend.Failure(message: "Use the installed app in ~/Applications to update.")
        }
        let installedPath = Bundle.main.bundlePath
        var log: [String] = []
        var exitStatus: Int32?
        for await event in Backend.stream(["update", "--app", "--install", sha], cwd: nil) {
            switch event {
            case .line(let line) where line.hasPrefix("Step: "):
                progress(String(line.dropFirst(6)))
            case .line(let line):
                log.append(line)
            case .exit(let code):
                exitStatus = code
            }
        }
        guard exitStatus == 0 else {
            throw Backend.Failure(message: log.isEmpty ? "The update did not finish." : log.suffix(4).joined(separator: "\n"))
        }
        progress("Restarting localcut")
        let launcher = Process()
        launcher.executableURL = URL(fileURLWithPath: "/usr/bin/open")
        let arguments = Array(CommandLine.arguments.dropFirst())
        launcher.arguments = ["-n", installedPath] + (arguments.isEmpty ? [] : ["--args"] + arguments)
        try launcher.run()
        launcher.waitUntilExit()
        guard launcher.terminationStatus == 0 else {
            throw Backend.Failure(message: "Update installed. Quit and reopen localcut.")
        }
    }
}

@MainActor
final class SoftwareUpdates: ObservableObject {
    static let shared = SoftwareUpdates(provider: SourceUpdates())
    private let provider: UpdateProvider
    let version = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "Development"
    @Published var lastCheck: Date?
    @Published var stage = ""
    @Published var target = ""
    @Published var busy = false
    @Published var installing = false
    @Published var mode = UserDefaults.standard.string(forKey: "updateMode") ?? "ask" {
        didSet {
            UserDefaults.standard.set(mode, forKey: "updateMode")
            UserDefaults.standard.removeObject(forKey: "approvedUpdate")
        }
    }

    init(provider: UpdateProvider) { self.provider = provider }

    var checkLabel: String {
        guard let lastCheck else { return "Last checked: Never" }
        return "Last checked: " + lastCheck.formatted(date: .abbreviated, time: .shortened)
    }

    func whatsNew() {
        let alert = NSAlert()
        alert.messageText = "What’s New in localcut " + version
        if let url = Bundle.main.url(forResource: "WhatsNew", withExtension: "txt"),
           let notes = try? String(contentsOf: url, encoding: .utf8) {
            alert.informativeText = notes
        }
        alert.addButton(withTitle: "Continue")
        alert.addButton(withTitle: "Release Notes ↗")
        if alert.runModal() == .alertSecondButtonReturn,
           let url = URL(string: "https://github.com/yuboooo/localcut/releases/tag/v" + version) {
            NSWorkspace.shared.open(url)
        }
    }

    func launch() async {
        if let info = try? await provider.status(), info.current == version {
            lastCheck = info.checkedAt.map(Date.init(timeIntervalSince1970:))
            let defaults = UserDefaults.standard
            if let commit = info.installedCommit, defaults.string(forKey: "seenReleaseCommit") != commit {
                whatsNew()
                defaults.set(commit, forKey: "seenReleaseCommit")
            }
        }
        await check(startup: true)
    }

    func check(startup: Bool) async {
        guard !busy, !startup || mode != "manual" || UserDefaults.standard.string(forKey: "approvedUpdate") != nil else { return }
        busy = true
        defer { busy = false; installing = false }
        let defaults = UserDefaults.standard
        do {
            let release = try await provider.check(cached: startup && defaults.string(forKey: "approvedUpdate") == nil)
            if let checked = release.checkedAt { lastCheck = Date(timeIntervalSince1970: checked) }
            guard release.available, let latest = release.latest, let sha = release.sha else {
                if !startup { notice("No newer stable release found", "Installed version \(release.current)") }
                return
            }
            let approved = defaults.string(forKey: "approvedUpdate") == sha
            if startup && mode == "manual" && !approved {
                defaults.removeObject(forKey: "approvedUpdate")
                return
            }
            if !startup || (!approved && mode != "automatic") {
                let alert = NSAlert()
                alert.messageText = "localcut \(latest) is available"
                alert.informativeText = "Installed version \(release.current). Download and build from GitHub, then restart localcut. This can take several minutes. Restart your agent to reload its skill.\n\n" + (release.notes ?? "")
                alert.addButton(withTitle: startup ? "Update & Restart" : "Install on Next Launch")
                alert.addButton(withTitle: "Later").keyEquivalent = "\u{1b}"
                alert.showsSuppressionButton = true
                alert.suppressionButton?.title = "Automatically install future updates"
                alert.suppressionButton?.state = mode == "automatic" ? .on : .off
                guard alert.runModal() == .alertFirstButtonReturn else { return }
                if alert.suppressionButton?.state == .on {
                    mode = "automatic"
                } else if mode == "automatic" {
                    mode = "ask"
                }
                if !startup {
                    defaults.set(sha, forKey: "approvedUpdate")
                    return
                }
            }
            defaults.removeObject(forKey: "approvedUpdate")
            target = latest
            stage = "Confirming release"
            installing = true
            try await provider.installAndRestart(release) { [weak self] message in
                self?.stage = message
            }
            installing = false
            NSApp.terminate(nil)
        } catch {
            if !startup || installing { notice("Software Update", error.localizedDescription) }
        }
    }

    private func notice(_ title: String, _ message: String) {
        let alert = NSAlert()
        alert.messageText = title
        alert.informativeText = message
        alert.runModal()
    }
}
