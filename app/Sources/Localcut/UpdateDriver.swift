#if LOCALCUT_DMG
import AppKit
import Sparkle

/// Own the normal approval and progress flow. Leave exceptional updates and
/// authorization to Sparkle, including its security and compatibility messaging.
@MainActor
final class UpdateDriver: SPUStandardUserDriver {
    private let panel = UpdateWindow()
    private var target = ""
    private var total: UInt64 = 0
    private var received: UInt64 = 0
    private var cancelDownload: (() -> Void)?
    private var lastDraw = Date.distantPast
    private var standard = false
    private var current: String { SoftwareUpdates.shared.version }

    private func bytes(_ n: UInt64) -> String {
        ByteCountFormatter.string(fromByteCount: Int64(clamping: n), countStyle: .file)
    }

    override func showUserInitiatedUpdateCheck(cancellation: @escaping () -> Void) {
        panel.present(UpdatePanel(title: "Checking for updates", subtitle: "LocalCut " + current,
                                  working: true, caption: "Looking for a newer version…",
                                  later: .init("Cancel", cancellation)))
    }

    override func showUpdateFound(with item: SUAppcastItem, state: SPUUserUpdateState,
                                  reply: @escaping (SPUUserUpdateChoice) -> Void) {
        target = item.displayVersionString
        if item.isMajorUpgrade || item.isCriticalUpdate || item.isInformationOnlyUpdate ||
            item.signingValidationStatus != .succeeded || item.releaseNotesURL != nil || state.stage == .installing {
            standard = true
            panel.hide()
            super.showUpdateFound(with: item, state: state, reply: reply)
            return
        }
        let size = state.stage == .downloaded ? "Downloaded" : item.contentLength > 0 ? bytes(item.contentLength) : ""
        let notes = ReleaseNote.read(item.itemDescription ?? "")
        let beta = target.contains("-beta.")
        panel.present(UpdatePanel(title: "Update available",
                                  subtitle: [current + "  →  " + target, size].filter { !$0.isEmpty }.joined(separator: "   ·   "),
                                  message: notes.isEmpty ? "A new version of LocalCut is available." : "",
                                  notes: notes, caption: beta ? "Beta build · No Apple Developer ID signature or notarization" : "",
                                  link: .init("Skip This Version") { reply(.skip) },
                                  later: .init("Remind Me Later") { reply(.dismiss) },
                                  primary: .init("Install Update") { reply(.install) }), focus: state.userInitiated)
    }

    override func showUpdateNotFoundWithError(_ error: Error, acknowledgement: @escaping () -> Void) {
        let reason = ((error as NSError).userInfo[SPUNoUpdateFoundReasonKey] as? NSNumber)?.int32Value
        guard reason == SPUNoUpdateFoundReason.onLatestVersion.rawValue ||
              reason == SPUNoUpdateFoundReason.onNewerThanLatestVersion.rawValue else {
            panel.hide()
            super.showUpdateNotFoundWithError(error, acknowledgement: acknowledgement)
            return
        }
        panel.present(UpdatePanel(title: "You’re up to date", subtitle: "LocalCut " + current,
                                  message: "No newer version is available on this channel.",
                                  symbol: "checkmark.circle.fill", tint: .green,
                                  primary: .init("Done", acknowledgement)))
    }

    override func showUpdaterError(_ error: Error, acknowledgement: @escaping () -> Void) {
        cancelDownload = nil
        let ns = error as NSError
        let detail = [ns.localizedDescription, ns.localizedFailureReason, ns.localizedRecoverySuggestion]
            .compactMap { $0 }.joined(separator: "\n")
        panel.present(UpdatePanel(title: "Update interrupted", subtitle: "LocalCut " + current,
                                  notes: [.init(id: 0, title: "Couldn’t complete the update", detail: detail)],
                                  symbol: "exclamationmark.triangle.fill",
                                  later: .init("Close", acknowledgement),
                                  primary: .init("Try Again") {
                                      acknowledgement()
                                      Task { @MainActor in await SoftwareUpdates.shared.check(startup: false) }
                                  }))
    }

    override func showDownloadInitiated(cancellation: @escaping () -> Void) {
        if standard { super.showDownloadInitiated(cancellation: cancellation); return }
        cancelDownload = cancellation
        total = 0
        received = 0
        drawDownload()
    }

    private func drawDownload() {
        guard let cancelDownload else { return }
        lastDraw = Date()
        let fraction = total > 0 ? min(1, Double(received) / Double(total)) : nil
        panel.present(UpdatePanel(title: "Downloading update", subtitle: "LocalCut " + target,
                                  progress: fraction, working: true,
                                  caption: total > 0 ? bytes(received) + " of " + bytes(total) : bytes(received) + " downloaded",
                                  later: .init("Cancel") { [weak self] in
                                      self?.cancelDownload = nil
                                      cancelDownload()
                                  }))
    }

    override func showDownloadDidReceiveExpectedContentLength(_ length: UInt64) {
        if standard { super.showDownloadDidReceiveExpectedContentLength(length); return }
        total = length
        drawDownload()
    }

    override func showDownloadDidReceiveData(ofLength length: UInt64) {
        if standard { super.showDownloadDidReceiveData(ofLength: length); return }
        received += length
        if Date().timeIntervalSince(lastDraw) >= 0.15 || received == total { drawDownload() }
    }

    override func showDownloadDidStartExtractingUpdate() {
        if standard { super.showDownloadDidStartExtractingUpdate(); return }
        cancelDownload = nil
        lastDraw = .distantPast
        panel.present(UpdatePanel(title: "Preparing update", subtitle: "LocalCut " + target,
                                  working: true, caption: "Unpacking the new version…"))
    }

    override func showExtractionReceivedProgress(_ progress: Double) {
        if standard { super.showExtractionReceivedProgress(progress); return }
        guard Date().timeIntervalSince(lastDraw) >= 0.15 || progress >= 1 else { return }
        lastDraw = Date()
        panel.present(UpdatePanel(title: "Preparing update", subtitle: "LocalCut " + target,
                                  progress: min(1, max(0, progress)), working: true,
                                  caption: "Unpacking the new version…"))
    }

    override func showReady(toInstallAndRelaunch reply: @escaping (SPUUserUpdateChoice) -> Void) {
        if standard { super.showReady(toInstallAndRelaunch: reply); return }
        panel.present(UpdatePanel(title: "Ready to restart", subtitle: "LocalCut " + target,
                                  message: "Save your work before restarting. If you choose Later, the update may finish when you quit.",
                                  symbol: "arrow.clockwise.circle.fill",
                                  link: .init("Cancel Update") { reply(.skip) },
                                  later: .init("Later") { reply(.dismiss) },
                                  primary: .init("Restart & Install") { reply(.install) }))
    }

    override func showInstallingUpdate(withApplicationTerminated terminated: Bool,
                                      retryTerminatingApplication retry: @escaping () -> Void) {
        if standard { super.showInstallingUpdate(withApplicationTerminated: terminated, retryTerminatingApplication: retry); return }
        if terminated {
            panel.present(UpdatePanel(title: "Installing update", subtitle: "LocalCut " + target,
                                      working: true, caption: "LocalCut will reopen when ready."))
        } else {
            panel.present(UpdatePanel(title: "Waiting to restart", subtitle: "LocalCut " + target,
                                      message: "Finish active tasks and save your work. If you canceled quitting, try again when ready.",
                                      later: .init("Hide") {}, primary: .init("Retry Restart") { retry() }), focus: false)
        }
    }

    override func dismissUpdateInstallation() {
        panel.hide()
        cancelDownload = nil
        target = ""
        standard = false
        super.dismissUpdateInstallation()
    }

    override func showUpdateInFocus() {
        if panel.isVisible { panel.makeKeyAndOrderFront(nil) } else { super.showUpdateInFocus() }
    }
}
#endif
