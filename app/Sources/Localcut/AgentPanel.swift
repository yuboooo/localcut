import SwiftUI
import AppKit
import SwiftTerm

/// Your own agent (Claude Code or Codex), running in this project's folder, inside the app — the real CLI in a
/// terminal view, nothing re-implemented. It edits the cut list like it would from any terminal; the app notices
/// and shows every change for review. What "here" means comes from work/app/context.json, which the app keeps current.
@MainActor
final class AgentSession: NSObject, ObservableObject, LocalProcessTerminalViewDelegate {
    @Published var running = false
    @Published var exitNote: String?
    @Published private(set) var kind: AgentKind?
    let view = LocalProcessTerminalView(frame: .zero)
    private let clock = OutputClock()
    /// When the agent last printed anything (it is idle once this stops changing).
    var lastOutput: Date { clock.last }
    private var startedFor: String?
    private var replacing = 0          // terminations still to come from sessions we replaced (not "ended")

    static func brief(_ kind: AgentKind) -> String {
        var s = """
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
        if kind == .codex {
            s += " If a message has no “localcut project status” block, run `localcut status --brief` first and use that."
            if let skill = skillPath { s += " The localcut skill is \(skill) — read it before your first edit." }
        }
        return s
    }

    /// The localcut skill on this Mac (installed for Claude Code), for agents that don't load it themselves.
    static var skillPath: String? {
        for d in ["\(NSHomeDirectory())/.codex/skills/localcut", "\(NSHomeDirectory())/.claude/skills/localcut"] {
            let f = (try? FileManager.default.destinationOfSymbolicLink(atPath: d)).map { $0 + "/SKILL.md" } ?? d + "/SKILL.md"
            if FileManager.default.fileExists(atPath: f) { return f }
        }
        return nil
    }

    override init() {
        super.init()
        view.processDelegate = self
        view.font = NSFont.monospacedSystemFont(ofSize: 12.5, weight: .regular)
        view.configureNativeColors()
        view.caretColor = .controlAccentColor
        view.optionAsMetaKey = true
        let clock = clock
        view.setProcessOutputHandler { clock.tick() }
    }

    private var pending: (AgentKind, String, Bool)?

    func start(_ kind: AgentKind, in editDir: String, fresh: Bool = false) {
        guard fresh || startedFor != editDir || self.kind != kind || !running else { return }
        // replacing a running session: wait until it has really exited — starting the new one on the same
        // terminal while the old is still closing takes the new one down with it
        if running {
            pending = (kind, editDir, fresh)
            replacing += 1
            running = false
            view.terminate()
            DispatchQueue.main.asyncAfter(deadline: .now() + 2) { [weak self] in self?.startPending() }
            return
        }
        launch(kind, in: editDir, fresh: fresh)
    }

    private func startPending() {
        guard let (k, d, f) = pending else { return }
        pending = nil
        launch(k, in: d, fresh: f)
    }

    private func launch(_ kind: AgentKind, in editDir: String, fresh: Bool) {
        // a hidden panel has a zero-size terminal, and CLI agents quit on 0 columns: give it a real size
        if view.frame.width < 40 { view.setFrameSize(NSSize(width: 380, height: 800)) }
        startedFor = editDir
        self.kind = kind
        exitNote = nil
        // a fresh, top-level session: drop variables inherited from any parent agent process
        var env = Backend.environment.filter { !$0.key.hasPrefix("CLAUDE_CODE_") && $0.key != "CLAUDECODE" && !$0.key.hasPrefix("CODEX_THREAD") }
        env["TERM"] = "xterm-256color"
        env["COLORTERM"] = "truecolor"
        env["LOCALCUT_APP"] = "1"
        let cmd: String
        switch kind {
        case .claude:
            // Live project status in context on every message (and at session start): a hook that runs
            // `localcut status --brief`. Only for this session — the user's own settings are not touched.
            let statusCmd = "\(Backend.executable) status --brief --edit-dir \(editDir)"
            let hook: [String: Any] = ["type": "command", "command": statusCmd, "timeout": 10]
            var settings: [String: Any] = ["hooks": ["UserPromptSubmit": [["hooks": [hook]]], "SessionStart": [["hooks": [hook]]]]]
            // demo recordings: the status line shows only the model name — nothing personal or company-specific
            if Demo.active {
                settings["statusLine"] = ["type": "command",
                                          "command": "/usr/bin/python3 -c \"import json,sys; print(json.load(sys.stdin).get('model',{}).get('display_name',''))\""]
            }
            let json = (try? JSONSerialization.data(withJSONObject: settings)).flatMap { String(data: $0, encoding: .utf8) } ?? "{}"
            let flags = "--settings \(shq(json)) --append-system-prompt \(shq(Self.brief(kind)))"
            // resume the last conversation in this folder when there is one; otherwise start a new one
            cmd = fresh ? "exec claude \(flags)" : "claude --continue \(flags) || exec claude \(flags)"
        case .codex:
            // The status hook is in ~/.codex/hooks.json (see CodexHook); the brief goes in as developer instructions.
            let flags = "-c \(shq("developer_instructions=" + tomlString(Self.brief(kind))))"
            // Resume only when this app has started Codex here before: `resume --last` with no earlier session
            // in the folder doesn't start a new one.
            let flag = editDir + "/work/app/codex-session"
            let resume = !fresh && FileManager.default.fileExists(atPath: flag)
            try? FileManager.default.createDirectory(atPath: editDir + "/work/app", withIntermediateDirectories: true)
            FileManager.default.createFile(atPath: flag, contents: Data())
            cmd = resume ? "codex resume --last \(flags) || exec codex \(flags)" : "exec codex \(flags)"
        }
        trace("agent start \(kind.rawValue) fresh=\(fresh) size=\(Int(view.frame.width))x\(Int(view.frame.height)) cmd=\(cmd.prefix(80))")
        view.startProcess(executable: "/bin/zsh", args: ["-l", "-c", cmd],
                          environment: env.map { "\($0.key)=\($0.value)" }, execName: "zsh", currentDirectory: editDir)
        running = true
    }

    func stop() {
        pending = nil
        if running { replacing += 1; view.terminate() }
        running = false
        startedFor = nil
    }

    /// Type a message into the agent and submit it.
    func say(_ text: String) {
        guard running else { return }
        let oneLine = text.replacingOccurrences(of: "\n", with: " ")
        view.send(txt: oneLine)
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.15) { [weak self] in self?.view.send(txt: "\r") }
        view.window?.makeFirstResponder(view)
    }

    private func shq(_ s: String) -> String { "'" + s.replacingOccurrences(of: "'", with: "'\\''") + "'" }
    /// A TOML basic string (JSON string escaping is valid TOML).
    private func tomlString(_ s: String) -> String {
        { let e = JSONEncoder(); e.outputFormatting = .withoutEscapingSlashes; return try? e.encode(s) }().flatMap { String(data: $0, encoding: .utf8) } ?? "\"\""
    }

    // MARK: LocalProcessTerminalViewDelegate
    func sizeChanged(source: LocalProcessTerminalView, newCols: Int, newRows: Int) {}
    func setTerminalTitle(source: LocalProcessTerminalView, title: String) {}
    func hostCurrentDirectoryUpdate(source: TerminalView, directory: String?) {}
    func processTerminated(source: TerminalView, exitCode: Int32?) {
        trace("agent terminated exit=\(exitCode.map(String.init) ?? "nil") replacing=\(replacing)")
        if replacing > 0 { replacing -= 1; startPending(); return }   // the session we replaced has exited
        running = false
        let name = kind?.name ?? "The agent"
        exitNote = exitCode == 0 || exitCode == nil ? "\(name) ended." : "\(name) stopped (exit \(exitCode!)). Is `\(kind?.binary ?? "")` installed and logged in?"
    }
    func processFailedToStart(source: TerminalView, error: LocalProcessError) {
        running = false
        exitNote = "Couldn't start \(kind?.name ?? "the agent"): \(error)"
    }
}

/// When the agent's terminal last printed anything (updated from SwiftTerm's I/O thread).
final class OutputClock: @unchecked Sendable {
    private let lock = NSLock()
    private var t = Date.distantPast
    func tick() { lock.lock(); t = Date(); lock.unlock() }
    var last: Date { lock.lock(); defer { lock.unlock() }; return t }
}

struct TerminalRep: NSViewRepresentable {
    let view: LocalProcessTerminalView
    func makeNSView(context: Context) -> LocalProcessTerminalView { view }
    func updateNSView(_ v: LocalProcessTerminalView, context: Context) {}
}

/// The inspector: the agent's terminal — or, before that, choosing / installing one.
struct AgentPanel: View {
    @EnvironmentObject var store: Store
    @ObservedObject var session: AgentSession
    @ObservedObject var agents: Agents
    @AppStorage("codexHookDeclined") private var hookDeclined = false
    @State private var hookNote: String?

    var current: AgentKind? { agents.agent(for: store.editDir) }

    var body: some View {
        VStack(spacing: 0) {
            header
            if !agents.checked {
                ProgressView().frame(maxWidth: .infinity, maxHeight: .infinity)
            } else if agents.installed.isEmpty {
                InstallGuide(agents: agents)
            } else if current == nil {
                ChooseAgent(agents: agents)
            } else {
                if current == .codex, !CodexHook.installed, !hookDeclined { hookCard }
                if let hookNote { noteRow(hookNote) }
                terminal
            }
        }
        .background(Color(nsColor: .textBackgroundColor))
        .task { if !agents.checked { await agents.detect() }; startIfReady() }
        .onChange(of: store.editDir) { _, _ in startIfReady() }
        .onChange(of: current) { _, _ in startIfReady() }
    }

    func startIfReady() {
        guard let d = store.editDir, let a = current else { return }
        session.start(a, in: d)
    }

    var header: some View {
        HStack(spacing: 6) {
            Image(systemName: "sparkles").foregroundStyle(Color.accentColor)
            if agents.installed.count > 1, let a = current, let d = store.editDir {
                Menu {
                    ForEach(AgentKind.allCases) { k in
                        Button { agents.setProjectChoice(k == agents.defaultAgent ? nil : k, for: d) } label: {
                            if k == a { Label(k.name, systemImage: "checkmark") } else { Text(k.name) }
                        }
                        .disabled(!agents.installed.contains(k))
                    }
                    Divider()
                    Text("Default for new projects: \(agents.defaultAgent?.name ?? "—") · change in Settings")
                } label: { Text(a.short).font(.headline) }
                .menuStyle(.borderlessButton).fixedSize()
                .help("Which agent edits this project")
            } else {
                Text(current?.short ?? "Agent").font(.headline)
            }
            Spacer()
            if let a = current {
                Button { if let d = store.editDir { session.start(a, in: d, fresh: true) } } label: {
                    Label("New conversation", systemImage: "square.and.pencil")
                }
                .labelStyle(.iconOnly).buttonStyle(.borderless)
                .help("Start a new conversation")
            }
        }
        .padding(.horizontal, 14).padding(.top, 10).padding(.bottom, 6)
    }

    var terminal: some View {
        ZStack {
            TerminalRep(view: session.view)
                .padding(.leading, 10).padding(.top, 2)
            if let note = session.exitNote, let a = current {
                VStack(spacing: 10) {
                    Text(note).font(.callout).foregroundStyle(.secondary).multilineTextAlignment(.center)
                    Button("Start \(a.short)") { if let d = store.editDir { session.start(a, in: d) } }
                        .buttonStyle(.glassProminent)
                }
                .padding(20).glassEffect(.regular, in: .rect(cornerRadius: 16))
            }
        }
    }

    var hookCard: some View {
        VStack(alignment: .leading, spacing: 8) {
            Label("Let Codex see the project status", systemImage: "info.circle").font(.callout.weight(.semibold))
            Text("Adds one hook to ~/.codex/hooks.json that runs `localcut status --brief` before each message. "
                 + "It prints nothing outside localcut projects. Codex then asks you once to trust it (type /hooks).")
                .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            HStack {
                Spacer()
                Button("Not Now") { hookDeclined = true }.buttonStyle(.borderless)
                Button("Add Hook") {
                    do {
                        try CodexHook.install()
                        hookNote = "Hook added. In Codex, type /hooks and trust “localcut project status”."
                        if let d = store.editDir { session.start(.codex, in: d, fresh: false) }
                        session.objectWillChange.send()
                    } catch { hookNote = error.localizedDescription }
                }
                .buttonStyle(.glassProminent)
            }
        }
        .padding(12)
        .background(.quaternary.opacity(0.5), in: RoundedRectangle(cornerRadius: 12))
        .padding(.horizontal, 12).padding(.bottom, 8)
    }

    func noteRow(_ s: String) -> some View {
        HStack(alignment: .top) {
            Text(s).font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            Spacer()
            Button { hookNote = nil } label: { Image(systemName: "xmark") }.buttonStyle(.borderless).font(.caption)
        }
        .padding(.horizontal, 14).padding(.bottom, 6)
    }
}

/// Two agents on this Mac and no default yet: pick one (it becomes the default; Settings can change it).
struct ChooseAgent: View {
    @ObservedObject var agents: Agents
    var body: some View {
        VStack(spacing: 16) {
            Text("Who should edit with you?").font(.title3.weight(.semibold))
            Text("Both are on this Mac. Your choice becomes the default — change it any time in Settings, or per project.")
                .font(.callout).foregroundStyle(.secondary).multilineTextAlignment(.center)
            HStack(spacing: 12) {
                ForEach(AgentKind.allCases) { k in
                    Button { agents.defaultAgent = k } label: {
                        VStack(spacing: 6) {
                            Image(systemName: k == .claude ? "sparkles" : "chevron.left.forwardslash.chevron.right").font(.title2)
                            Text(k.name).font(.headline)
                        }
                        .frame(width: 130, height: 90)
                    }
                    .buttonStyle(.glass)
                }
            }
        }
        .padding(24).frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}

/// No agent installed: what localcut needs and how to get it. Editing by hand works without one.
struct InstallGuide: View {
    @ObservedObject var agents: Agents
    @State private var checking = false
    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                Text("Edit by asking").font(.title3.weight(.semibold))
                Text("localcut works with an AI agent on your Mac — Claude Code or Codex. It reads your footage, "
                     + "changes the cut when you ask, and you review every change. Everything else in localcut works without one.")
                    .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                ForEach(AgentKind.allCases) { k in
                    VStack(alignment: .leading, spacing: 6) {
                        HStack {
                            Text(k.name).font(.headline)
                            Spacer()
                            Link("Learn more", destination: k.site).font(.caption)
                        }
                        HStack {
                            Text(k.install).font(.caption.monospaced()).textSelection(.enabled).lineLimit(1).truncationMode(.middle)
                            Spacer()
                            Button { NSPasteboard.general.clearContents(); NSPasteboard.general.setString(k.install, forType: .string) } label: {
                                Image(systemName: "doc.on.doc")
                            }
                            .buttonStyle(.borderless).help("Copy")
                        }
                        .padding(8).background(.quaternary.opacity(0.5), in: RoundedRectangle(cornerRadius: 8))
                    }
                }
                Text("Run it in Terminal, sign in once, then come back.").font(.caption).foregroundStyle(.secondary)
                HStack {
                    Spacer()
                    Button { Task { checking = true; await agents.detect(); checking = false } } label: {
                        if checking { ProgressView().controlSize(.small) } else { Text("Check Again") }
                    }
                    .buttonStyle(.glassProminent)
                }
            }
            .padding(20)
        }
    }
}
