import SwiftUI

private struct SetupStatus: Decodable {
    let engine: Bool
    let missing: [String]
    let agents: [String]
    struct Speech: Decodable {
        let model: String
        let aligner: String
    }
    let speech: Speech
}

struct SetupPanel: View {
    @Environment(\.dismiss) private var dismiss
    @State private var status: SetupStatus?
    @State private var failure: String?
    @State private var attempt = 0

    private func row(_ title: String, _ detail: String, _ ready: Bool?) -> some View {
        HStack(alignment: .top, spacing: 12) {
            Image(systemName: ready == nil ? "info.circle" : ready == true ? "checkmark.circle.fill" : "exclamationmark.triangle.fill")
                .foregroundStyle(ready == nil ? Color.secondary : ready == true ? .green : .orange)
                .frame(width: 20)
            VStack(alignment: .leading, spacing: 3) {
                Text(title).fontWeight(.semibold)
                Text(detail).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
            }
        }
    }

    private func speechRow(_ title: String, _ state: String) -> some View {
        switch state {
        case "ready": return row(title, "Downloaded. Ready for offline use.", true)
        case "missing": return row(title, "Not downloaded. Downloads on first transcription.", nil)
        case "incomplete": return row(title, "Incomplete download. Re-download missing files before offline use.", false)
        default: return row(title, "Could not check local files. Check permissions and try again.", nil)
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text("LocalCut Setup").font(.title.bold())
            if let s = status {
                row("Python and film engine", s.engine ? "Ready" : "Film engine unavailable. Reinstall LocalCut.", s.engine)
                row("FFmpeg", s.missing.isEmpty ? "Ready for subtitles, HDR and VideoToolbox" :
                    "Missing " + s.missing.joined(separator: ", ") + ". Run brew install ffmpeg-full in Terminal.", s.missing.isEmpty)
                row("Editing agent", s.agents.isEmpty ? "Install Claude Code or Codex CLI and sign in." :
                    s.agents.joined(separator: " and ") + " detected. Sign in before editing.", !s.agents.isEmpty)
                speechRow("Speech recognition", s.speech.model)
                speechRow("Subtitle timing", s.speech.aligner)
            } else if let failure {
                row("Check unavailable", failure, false)
            } else {
                ProgressView("Checking local tools…").controlSize(.small)
            }
            Divider()
            HStack {
                Link("Installation Guide ↗", destination: URL(string: "https://github.com/yuboooo/localcut/blob/main/INSTALL.md")!)
                Spacer()
                Button("Check Again") { status = nil; failure = nil; attempt += 1 }
                    .disabled(status == nil && failure == nil)
                Button("Continue") { dismiss() }.keyboardShortcut(.defaultAction)
            }
        }
        .padding(26).frame(width: 490)
        .task(id: attempt) {
            do {
                let result = try await Backend.json(SetupStatus.self, ["app", "setup"])
                if !Task.isCancelled { status = result }
            } catch {
                if !Task.isCancelled { failure = error.localizedDescription }
            }
        }
    }
}
