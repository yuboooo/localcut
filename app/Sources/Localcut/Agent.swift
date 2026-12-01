import Foundation

/// The AI agent that edits with you: the user's own CLI agent, run inside the app. localcut supports
/// Claude Code and Codex; which one is a per-user default, optionally overridden per project.
enum AgentKind: String, CaseIterable, Identifiable, Codable {
    case claude, codex
    var id: String { rawValue }
    var name: String { self == .claude ? "Claude Code" : "Codex" }
    /// What the UI calls it in sentences ("Tell Claude …").
    var short: String { self == .claude ? "Claude" : "Codex" }
    var binary: String { self == .claude ? "claude" : "codex" }
    var install: String {
        self == .claude ? "curl -fsSL https://claude.ai/install.sh | bash" : "npm install -g @openai/codex"
    }
    var site: URL {
        URL(string: self == .claude ? "https://docs.anthropic.com/en/docs/claude-code" : "https://developers.openai.com/codex/cli")!
    }
}

/// Which agents are installed, the default, and per-project choices.
@MainActor
final class Agents: ObservableObject {
    @Published private(set) var installed: Set<AgentKind> = []
    @Published private(set) var checked = false
    @Published var defaultAgent: AgentKind? {
        didSet { UserDefaults.standard.set(defaultAgent?.rawValue, forKey: "defaultAgent") }
    }

    init() {
        defaultAgent = UserDefaults.standard.string(forKey: "defaultAgent").flatMap(AgentKind.init(rawValue:))
    }

    /// Look for the CLIs on the login PATH (where a terminal would find them).
    func detect() async {
        let found = await Task.detached(priority: .userInitiated) { () -> Set<AgentKind> in
            var s = Set<AgentKind>()
            let path = (Backend.environment["PATH"] ?? "").split(separator: ":").map(String.init)
                + ["\(NSHomeDirectory())/.local/bin", "\(NSHomeDirectory())/.claude/local", "/opt/homebrew/bin", "/usr/local/bin"]
            for a in AgentKind.allCases where path.contains(where: { FileManager.default.isExecutableFile(atPath: "\($0)/\(a.binary)") }) {
                s.insert(a)
            }
            return s
        }.value
        installed = found
        checked = true
    }

    /// The agent for a project: its own choice, else the default, else the only one installed.
    /// nil means the user still has to choose (or install one).
    func agent(for editDir: String?) -> AgentKind? {
        if let f = ProcessInfo.processInfo.environment["LOCALCUT_AGENT"].flatMap(AgentKind.init(rawValue:)) { return f }   // tests
        if let d = editDir, let a = projectChoice(d), installed.contains(a) { return a }
        if let a = defaultAgent, installed.contains(a) { return a }
        return installed.count == 1 ? installed.first : nil
    }

    func projectChoice(_ editDir: String) -> AgentKind? {
        (try? String(contentsOfFile: editDir + "/work/app/agent", encoding: .utf8))
            .flatMap { AgentKind(rawValue: $0.trimmingCharacters(in: .whitespacesAndNewlines)) }
    }

    func setProjectChoice(_ a: AgentKind?, for editDir: String) {
        let f = editDir + "/work/app/agent"
        if let a {
            try? FileManager.default.createDirectory(atPath: editDir + "/work/app", withIntermediateDirectories: true)
            try? a.rawValue.write(toFile: f, atomically: true, encoding: .utf8)
        } else {
            try? FileManager.default.removeItem(atPath: f)
        }
        objectWillChange.send()
    }
}

/// Codex hooks only run once the user has trusted them, so the status hook lives in the user's
/// ~/.codex/hooks.json (trusted once, works for every project) — added only when the user agrees.
enum CodexHook {
    static var file: String { (ProcessInfo.processInfo.environment["CODEX_HOME"] ?? NSHomeDirectory() + "/.codex") + "/hooks.json" }
    /// Prints the project status inside a localcut project, nothing anywhere else.
    static var command: String { "\"\(Backend.executable)\" status --brief --quiet-outside" }
    static let marker = "status --brief --quiet-outside"

    static var installed: Bool {
        guard let d = FileManager.default.contents(atPath: file), let s = String(data: d, encoding: .utf8) else { return false }
        return s.contains(marker)
    }

    /// Add the hook for SessionStart and UserPromptSubmit, keeping everything already in the file.
    static func install() throws {
        var root: [String: Any] = [:]
        if let d = FileManager.default.contents(atPath: file), !d.isEmpty {
            guard let o = try JSONSerialization.jsonObject(with: d) as? [String: Any] else {
                throw NSError(domain: "localcut", code: 1, userInfo: [NSLocalizedDescriptionKey: "\(file) isn't a JSON object; not changing it."])
            }
            root = o
            try? FileManager.default.copyItem(atPath: file, toPath: file + ".before-localcut")
        }
        var hooks = root["hooks"] as? [String: Any] ?? [:]
        let handler: [String: Any] = ["type": "command", "command": command, "timeout": 10,
                                      "statusMessage": "localcut project status"]
        for event in ["SessionStart", "UserPromptSubmit"] {
            var groups = hooks[event] as? [[String: Any]] ?? []
            groups.removeAll { g in ((g["hooks"] as? [[String: Any]]) ?? []).contains { ($0["command"] as? String)?.contains(marker) == true } }
            groups.append(["hooks": [handler]])
            hooks[event] = groups
        }
        root["hooks"] = hooks
        try FileManager.default.createDirectory(atPath: (file as NSString).deletingLastPathComponent, withIntermediateDirectories: true)
        let data = try JSONSerialization.data(withJSONObject: root, options: [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes])
        try data.write(to: URL(fileURLWithPath: file), options: .atomic)
    }
}
