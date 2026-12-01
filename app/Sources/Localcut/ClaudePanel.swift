import SwiftUI
import AppKit
import SwiftTerm

/// Your own Claude Code, running in this project's folder, inside the app (the real CLI in a terminal view —
/// nothing re-implemented). It edits the cut list like it would from any terminal; the app notices and shows
/// every change for review. What "here" means comes from work/app/context.json, which the app keeps current.
@MainActor
final class ClaudeSession: NSObject, ObservableObject, LocalProcessTerminalViewDelegate {
    @Published var running = false
    @Published var exitNote: String?
    let view = LocalProcessTerminalView(frame: .zero)
    private var startedFor: String?

    static let brief = """
    You are running inside the localcut Mac app, next to the user's film. The user watches an instant preview \
    and a script of the shots. To change the film, edit the cut list named in work/app/context.json \
    (cuts/<cut>.yaml) directly and keep the change as small as asked: the app shows the user every change per \
    shot and they accept or reject each one, so do not ask for confirmation first. Before acting on "here", \
    "this shot", or a drawing, read work/app/context.json (playhead, current shot with its source time, the path \
    of any drawing — open that image). Every message also carries a fresh “localcut project status” block: trust \
    it over anything said earlier — if it says the footage is not ready, say so and do not plan or cut by \
    content yet. Do not render or export unless asked; the app previews instantly. \
    Follow the localcut skill (layout, cut-list fields, subtitles, overlays as transparent PNG frames). Reply in \
    one or two short sentences in the user's language.
    """

    override init() {
        super.init()
        view.processDelegate = self
        view.font = NSFont.monospacedSystemFont(ofSize: 12.5, weight: .regular)
        view.configureNativeColors()
        view.caretColor = .controlAccentColor
        view.optionAsMetaKey = true
    }

    func start(in editDir: String, fresh: Bool = false) {
        guard fresh || startedFor != editDir || !running else { return }
        if running { view.terminate() }
        startedFor = editDir
        exitNote = nil
        // a fresh, top-level Claude Code session: drop variables inherited from any parent Claude Code process
        var env = Backend.environment.filter { !$0.key.hasPrefix("CLAUDE_CODE_") && $0.key != "CLAUDECODE" }
        env["TERM"] = "xterm-256color"
        env["COLORTERM"] = "truecolor"
        env["LOCALCUT_APP"] = "1"
        let brief = ClaudeSession.brief.replacingOccurrences(of: "'", with: "’")
        // Live project status in Claude's context on every message (and at session start): a hook that runs
        // `localcut status --brief`. Only for this Claude — the user's own settings are not touched.
        let statusCmd = "\(Backend.executable) status --brief --edit-dir \(editDir)"
        let hook: [String: Any] = ["type": "command", "command": statusCmd, "timeout": 10]
        let settings: [String: Any] = ["hooks": ["UserPromptSubmit": [["hooks": [hook]]], "SessionStart": [["hooks": [hook]]]]]
        let settingsJSON = (try? JSONSerialization.data(withJSONObject: settings)).flatMap { String(data: $0, encoding: .utf8) } ?? "{}"
        let sj = settingsJSON.replacingOccurrences(of: "'", with: "'\\''")
        let flags = "--settings '\(sj)' --append-system-prompt '\(brief)'"
        // resume the last conversation in this folder when there is one; otherwise start a new one
        let cmd = fresh ? "exec claude \(flags)" : "claude --continue \(flags) || exec claude \(flags)"
        view.startProcess(executable: "/bin/zsh", args: ["-l", "-c", cmd],
                          environment: env.map { "\($0.key)=\($0.value)" }, execName: "zsh", currentDirectory: editDir)
        running = true
    }

    func stop() {
        if running { view.terminate() }
        running = false
        startedFor = nil
    }

    /// Type a message into Claude Code and submit it.
    func say(_ text: String) {
        guard running else { return }
        let oneLine = text.replacingOccurrences(of: "\n", with: " ")
        view.send(txt: oneLine)
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.15) { [weak self] in self?.view.send(txt: "\r") }
        view.window?.makeFirstResponder(view)
    }

    // MARK: LocalProcessTerminalViewDelegate
    func sizeChanged(source: LocalProcessTerminalView, newCols: Int, newRows: Int) {}
    func setTerminalTitle(source: LocalProcessTerminalView, title: String) {}
    func hostCurrentDirectoryUpdate(source: TerminalView, directory: String?) {}
    func processTerminated(source: TerminalView, exitCode: Int32?) {
        running = false
        exitNote = exitCode == 0 || exitCode == nil ? "Claude Code ended." : "Claude Code stopped (exit \(exitCode!)). Is `claude` installed and logged in?"
    }
    func processFailedToStart(source: TerminalView, error: LocalProcessError) {
        running = false
        exitNote = "Couldn't start Claude Code: \(error)"
    }
}

struct TerminalRep: NSViewRepresentable {
    let view: LocalProcessTerminalView
    func makeNSView(context: Context) -> LocalProcessTerminalView { view }
    func updateNSView(_ v: LocalProcessTerminalView, context: Context) {}
}

struct ClaudePanel: View {
    @EnvironmentObject var store: Store
    @ObservedObject var session: ClaudeSession

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 8) {
                Image(systemName: "sparkles").foregroundStyle(Color.accentColor)
                Text("Claude").font(.headline)
                Spacer()
                Button { if let d = store.editDir { session.start(in: d, fresh: true) } } label: {
                    Label("New conversation", systemImage: "square.and.pencil")
                }
                .labelStyle(.iconOnly).buttonStyle(.borderless)
                .help("Start a new conversation")
            }
            .padding(.horizontal, 12).padding(.vertical, 8)
            Divider()
            ZStack {
                TerminalRep(view: session.view)
                    .padding(.leading, 8).padding(.top, 4)
                if let note = session.exitNote {
                    VStack(spacing: 10) {
                        Text(note).font(.callout).foregroundStyle(.secondary).multilineTextAlignment(.center)
                        Button("Start Claude") { if let d = store.editDir { session.start(in: d, fresh: false) } }
                    }
                    .padding(20).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 12))
                }
            }
        }
        .background(Color(nsColor: .textBackgroundColor))
        .onAppear { if let d = store.editDir { session.start(in: d) } }
        .onChange(of: store.editDir) { _, d in if let d { session.start(in: d) } }
    }
}
