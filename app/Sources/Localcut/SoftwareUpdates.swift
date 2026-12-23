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
    let needsCleanup: Bool?
}

#if LOCALCUT_DMG
import Sparkle

@MainActor
private final class RestartGuard: NSObject, SPUUpdaterDelegate {
    func updaterShouldRelaunchApplication(_ updater: SPUUpdater) -> Bool {
        guard let store = AppDelegate.shared?.store else { return false }
        return !store.saving && !store.exporting && !store.prepRunning && store.opening == nil
    }
}
#else
/// Source builds use the CLI transaction. Packaged builds use Sparkle for the whole transaction.
@MainActor
protocol UpdateProvider {
    func status() async throws -> UpdateStatus
    func check(startup: Bool) async throws -> ReleaseCheck
    func installAndRestart(_ release: ReleaseCheck,
                           progress: @escaping @MainActor @Sendable (String) -> Void) async throws
}

struct SourceUpdates: UpdateProvider {
    static var installed: Bool {
        Bundle.main.bundleURL.standardizedFileURL.path == NSHomeDirectory() + "/Applications/localcut.app"
    }

    func status() async throws -> UpdateStatus {
        let info = try await Backend.json(UpdateStatus.self, ["update", "--status", "--json"])
        if info.needsCleanup == true {
            // Older updaters leave a full backup. This installed app has now launched successfully.
            _ = try? await Backend.run(["update", "--finalize"])
        }
        return info
    }

    func check(startup: Bool) async throws -> ReleaseCheck {
        let args = ["update", "--check", "--json"] + (startup ? ["--startup"] : [])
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

#endif

@MainActor
final class SoftwareUpdates: ObservableObject {
    #if LOCALCUT_DMG
    static let shared = SoftwareUpdates()
    private let restartGuard = RestartGuard()
    private lazy var driver = UpdateDriver(hostBundle: .main, delegate: nil)
    private lazy var updater = SPUUpdater(hostBundle: .main, applicationBundle: .main, userDriver: driver, delegate: restartGuard)
    private var started = false
    private var checkObserver: NSKeyValueObservation?
    var shouldLaunch: Bool { true }
    #else
    static let shared = SoftwareUpdates(provider: SourceUpdates())
    private let provider: UpdateProvider
    var shouldLaunch: Bool { ProcessInfo.processInfo.environment["LOCALCUT_BIN"] == nil && SourceUpdates.installed }
    #endif
    let version = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "Development"
    @Published var lastCheck: Date?
    @Published var stage = ""
    @Published var target = ""
    @Published var busy = false
    @Published var installing = false
    @Published var mode: String = {
        if CommandLine.arguments.contains("--update-probe") { return "ask" }
        return UpdatePreference.initialMode(.standard)
    }() {
        didSet {
            UserDefaults.standard.set(mode, forKey: "updateMode")
            UserDefaults.standard.removeObject(forKey: "approvedUpdate")
            #if LOCALCUT_DMG
            if started { configureSparkle() }
            #endif
        }
    }

    #if !LOCALCUT_DMG
    init(provider: UpdateProvider) { self.provider = provider }
    #endif

    var checkLabel: String {
        guard let lastCheck else { return "Last checked: Never" }
        return "Last checked: " + lastCheck.formatted(date: .abbreviated, time: .shortened)
    }

    private lazy var highlights = UpdateWindow()

    func whatsNew() {
        let url = Bundle.main.url(forResource: "WhatsNew", withExtension: "txt")
        let text = url.flatMap { try? String(contentsOf: $0, encoding: .utf8) } ?? ""
        let notes = ReleaseNote.read(text)
        let done = { NSApp.stopModal() }
        let tag = version
        let view = UpdatePanel(title: "What’s new", subtitle: "LocalCut " + tag,
                               message: notes.isEmpty ? "See the release notes for details." : "",
                               notes: notes,
                               link: .init("Release Notes ↗") {
                                   done()
                                   if let link = URL(string: "https://github.com/yuboooo/localcut/releases/tag/v" + tag) {
                                       NSWorkspace.shared.open(link)
                                   }
                               }, primary: .init("Continue", done))
        highlights.present(view)
        NSApp.runModal(for: highlights)
        highlights.hide()
    }

    #if LOCALCUT_DMG
    func probe() {
        guard updater.feedURL?.scheme == "https",
              FileManager.default.isExecutableFile(atPath: Backend.executable) else { exit(1) }
    }

    private func configureSparkle() {
        updater.automaticallyChecksForUpdates = mode != "manual"
        updater.automaticallyDownloadsUpdates = mode == "automatic"
    }

    private func startSparkle() -> Bool {
        guard !started else { return true }
        configureSparkle()
        do { try updater.start() } catch {
            NSAlert(error: error).runModal()
            return false
        }
        started = true
        checkObserver = updater.observe(\.lastUpdateCheckDate, options: [.initial, .new]) { [weak self] _, _ in
            Task { @MainActor in self?.lastCheck = self?.updater.lastUpdateCheckDate }
        }
        return true
    }

    func launch(store: Store) async {
        guard startSparkle() else { return }
        let defaults = UserDefaults.standard
        let previous = defaults.string(forKey: "lastPackagedVersion")
        defaults.set(version, forKey: "lastPackagedVersion")
        if let previous, previous != version { whatsNew() }
        if mode != "manual", updater.canCheckForUpdates {
            updater.checkForUpdatesInBackground()
        }
        if !defaults.bool(forKey: "didShowSetupV1"), store.newProject == nil {
            store.showSetup = true
            defaults.set(true, forKey: "didShowSetupV1")
        }
    }

    func check(startup: Bool) async {
        guard startSparkle() else { return }
        updater.checkForUpdates()
    }
    #else
    private var interacted = false

    func launch(store: Store) async {
        let monitor = NSEvent.addLocalMonitorForEvents(matching: [.keyDown, .leftMouseDown, .rightMouseDown, .scrollWheel]) { [weak self] event in
            self?.interacted = true
            return event
        }
        defer { if let monitor { NSEvent.removeMonitor(monitor) } }
        if let info = try? await provider.status(), info.current == version {
            lastCheck = info.checkedAt.map(Date.init(timeIntervalSince1970:))
            let defaults = UserDefaults.standard
            if let commit = info.installedCommit, defaults.string(forKey: "seenReleaseCommit") != commit {
                whatsNew()
                defaults.set(commit, forKey: "seenReleaseCommit")
            }
        }
        await check(startup: true, store: store)
    }

    func check(startup: Bool, store: Store? = nil) async {
        guard !busy, !startup || mode != "manual" || UserDefaults.standard.string(forKey: "approvedUpdate") != nil else { return }
        busy = true
        defer { busy = false; installing = false }
        let defaults = UserDefaults.standard
        do {
            let release = try await provider.check(startup: startup && defaults.string(forKey: "approvedUpdate") == nil)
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
            if let store {
                // The project opens independently. Never restart over new user input or active work.
                while store.opening != nil && !interacted && !Task.isCancelled {
                    try await Task.sleep(for: .milliseconds(50))
                }
                guard !interacted, !Task.isCancelled, store.canInstallUpdate else { return }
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
            guard let store, store.canInstallUpdate else { return }
            target = latest
            stage = "Confirming release"
            installing = true
            store.pauseForUpdate()
            guard await BackendServer.shared.pauseForUpdate() else {
                store.resumeAfterUpdate()
                return
            }
            defaults.removeObject(forKey: "approvedUpdate")
            try await provider.installAndRestart(release) { [weak self] message in
                self?.stage = message
            }
            installing = false
            NSApp.terminate(nil)
        } catch {
            if installing {
                await BackendServer.shared.resumeAfterUpdate()
                store?.resumeAfterUpdate()
            }
            if !startup || installing { notice("Software Update", error.localizedDescription) }
        }
    }

    private func notice(_ title: String, _ message: String) {
        let alert = NSAlert()
        alert.messageText = title
        alert.informativeText = message
        alert.runModal()
    }
    #endif
}

struct UpdateProgress: View {
    @ObservedObject var updates: SoftwareUpdates
    var body: some View {
        VStack(spacing: 14) {
            UpdatePanel(title: "Updating LocalCut", subtitle: updates.target,
                        message: updates.stage + "…", working: true,
                        caption: "Your project will reopen after the update.")
        }
    }
}
