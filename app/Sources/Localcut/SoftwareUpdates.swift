import SwiftUI
import AppKit

struct ReleaseCheck: Decodable {
    let current: String
    let latest: String?
    let notes: String?
    let sha: String?
    let available: Bool
}

/// Keep the startup policy independent of distribution. A packaged build can supply Sparkle here.
@MainActor
protocol UpdateProvider {
    func check(cached: Bool) async throws -> ReleaseCheck
    func installAndRestart(_ release: ReleaseCheck) async throws
}

struct SourceUpdates: UpdateProvider {
    static var installed: Bool {
        Bundle.main.bundleURL.standardizedFileURL.path == NSHomeDirectory() + "/Applications/localcut.app"
    }

    func check(cached: Bool) async throws -> ReleaseCheck {
        let args = ["update", "--check", "--json"] + (cached ? ["--cached"] : [])
        return try JSONDecoder().decode(ReleaseCheck.self, from: await Backend.run(args))
    }

    func installAndRestart(_ release: ReleaseCheck) async throws {
        guard Self.installed, let sha = release.sha else {
            throw Backend.Failure(message: "Use the installed app in ~/Applications to update.")
        }
        let installedPath = Bundle.main.bundlePath
        _ = try await Backend.run(["update", "--app", "--install", sha])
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
    @Published var busy = false
    @Published var installing = false
    @Published var mode = UserDefaults.standard.string(forKey: "updateMode") ?? "ask" {
        didSet {
            UserDefaults.standard.set(mode, forKey: "updateMode")
            UserDefaults.standard.removeObject(forKey: "approvedUpdate")
        }
    }

    init(provider: UpdateProvider) { self.provider = provider }

    func check(startup: Bool) async {
        guard !busy, !startup || mode != "manual" || UserDefaults.standard.string(forKey: "approvedUpdate") != nil else { return }
        busy = true
        defer { busy = false; installing = false }
        let defaults = UserDefaults.standard
        do {
            let release = try await provider.check(cached: startup && defaults.string(forKey: "approvedUpdate") == nil)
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
            installing = true
            try await provider.installAndRestart(release)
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
