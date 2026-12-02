import AppKit

/// Scripted walkthrough for recording the README demo: LOCALCUT_DEMO=<script.json>. Each step is one action the
/// user would take; the app writes `MARK <name>` lines to $LOCALCUT_SNAPSHOT/trace.txt so a recorder can grab
/// screenshots at the right moments. Demo mode never opens or remembers your last project.
///
///   [{"do": "window", "x": 80, "y": 60, "w": 1600, "h": 1000}, {"do": "open", "path": "/footage"},
///    {"do": "create", "name": "my-film"}, {"do": "waitPrep"}, {"do": "type", "text": "…"}, {"do": "send"},
///    {"do": "waitReview", "timeout": 600}, {"do": "step"}, {"do": "keep"}, {"do": "undo"}, {"do": "apply"},
///    {"do": "seek", "t": 12, "play": true}, {"do": "pause"}, {"do": "theater", "on": true},
///    {"do": "styles", "on": true}, {"do": "mark", "name": "editor"}, {"do": "wait", "s": 2}, {"do": "quit"}]
@MainActor
enum Demo {
    static let path = ProcessInfo.processInfo.environment["LOCALCUT_DEMO"]
    static var active: Bool { path != nil }

    static var steps: [[String: Any]] {
        guard let path, let d = FileManager.default.contents(atPath: path),
              let a = try? JSONSerialization.jsonObject(with: d) as? [[String: Any]] else { return [] }
        return a
    }

    static var windowFrame: NSRect? {
        guard let w = steps.first(where: { $0["do"] as? String == "window" }) else { return nil }
        func n(_ k: String) -> CGFloat { CGFloat((w[k] as? Double) ?? 0) }
        // script coordinates are top-left based; AppKit's are bottom-left
        let screenH = NSScreen.main?.frame.height ?? 1000
        return NSRect(x: n("x"), y: screenH - n("y") - n("h"), width: n("w"), height: n("h"))
    }

    /// Words that must never be on screen in a recording (e.g. an agent's start-up notice): LOCALCUT_DEMO_FORBIDDEN,
    /// comma-separated, case-insensitive. Empty = nothing to hide.
    static let forbidden = (ProcessInfo.processInfo.environment["LOCALCUT_DEMO_FORBIDDEN"] ?? "")
        .lowercased().split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }

    /// Is any forbidden word within the last screenful of the terminal?
    static func bannerVisible(_ store: Store) -> Bool {
        let v = store.agent.view
        v.selectAll()
        let text = v.getSelection() ?? ""
        v.selectNone()
        let tail = text.split(separator: "\n", omittingEmptySubsequences: false).suffix(70).joined(separator: "\n").lowercased()
        return forbidden.contains { tail.contains($0) }
    }

    static func run(_ store: Store) async {
        // a recorder can ask for a terminal wipe at the right moment (panel visible, final size)
        DistributedNotificationCenter.default().addObserver(forName: Notification.Name("dev.localcut.demo.clearTerminal"),
                                                            object: nil, queue: .main) { _ in
            MainActor.assumeIsolated { store.agent.view.feed(text: "\u{1b}[3J\u{1b}[2J\u{1b}[H"); trace("DEMO terminal wiped") }
        }
        // the agent panel starts hidden: the agent's own start-up banner never reaches the screen
        UserDefaults.standard.set(false, forKey: "showClaude")
        for step in steps {
            let what = step["do"] as? String ?? ""
            func num(_ k: String, _ d: Double = 0) -> Double { (step[k] as? Double) ?? (step[k] as? Int).map(Double.init) ?? d }
            trace("DEMO \(what)")
            switch what {
            case "wait": try? await Task.sleep(for: .seconds(num("s", 1)))
            case "open": if let p = step["path"] as? String { await store.open(p) }
            case "create":
                for _ in 0..<200 where store.newProject?.duration == nil { try? await Task.sleep(for: .milliseconds(100)) }
                if let info = store.newProject {
                    await store.createProject(info, name: step["name"] as? String ?? info.name ?? "film",
                                              orientation: info.orientation ?? "landscape", style: "")
                }
            case "waitPrep":
                for _ in 0..<7200 where store.prepFinishedAt == nil { try? await Task.sleep(for: .milliseconds(250)) }
            case "waitAgent":
                for _ in 0..<240 where !store.agent.running { try? await Task.sleep(for: .milliseconds(250)) }
                try? await Task.sleep(for: .seconds(num("s", 6)))
            case "pushBanner":                               // keep the agent busy (panel hidden) until its start-up
                // banner has scrolled out of the visible rows; each prompt is useful work, not filler
                let prompts = step["prompts"] as? [String] ?? []
                // (the hidden terminal is only a few rows tall, so "is it still visible" can't be judged here:
                // send them all — long answers push the banner far above one screenful)
                for p in prompts {
                    store.agent.say(p)
                    try? await Task.sleep(for: .seconds(4))
                    while Date().timeIntervalSince(store.agent.lastOutput) < 10 { try? await Task.sleep(for: .milliseconds(500)) }
                }
                trace("DEMO banner visible after push: \(bannerVisible(store)) running=\(store.agent.running)")
                        case "say":                                      // a message straight to the agent (panel may be hidden)
                store.agent.say(step["text"] as? String ?? "")
                        case "type":
                store.askDraft = ""
                for ch in step["text"] as? String ?? "" {
                    store.askDraft.append(ch)
                    try? await Task.sleep(for: .milliseconds(Int(num("ms", 35))))
                }
            case "send":
                let text = store.askDraft
                store.askDraft = ""
                store.tellClaude(text)
            case "waitReview":
                let deadline = Date().addingTimeInterval(num("timeout", 600))
                while !store.reviewing && Date() < deadline { try? await Task.sleep(for: .milliseconds(500)) }
            case "waitIdle":                                 // the agent finished its turn: no output for `quiet` s
                let quiet = num("quiet", 12), deadline = Date().addingTimeInterval(num("timeout", 900))
                try? await Task.sleep(for: .seconds(3))
                while Date() < deadline && Date().timeIntervalSince(store.agent.lastOutput) < quiet {
                    try? await Task.sleep(for: .milliseconds(500))
                }
            case "step": store.stepReview(Int(num("n", 1)))
            case "keep", "undo":
                if let all = store.review?.changes, !all.isEmpty {
                    store.decide(all[min(store.reviewIndex, all.count - 1)], keep: what == "keep")
                }
            case "apply": await store.finishReview()
            case "seek": store.engine.seek(num("t"), play: (step["play"] as? Bool) ?? false)
            case "pause": store.engine.pause()
            case "theater": store.setTheater((step["on"] as? Bool) ?? true)
            case "styles": store.showStyleLibrary = (step["on"] as? Bool) ?? true
            case "settings": store.command = nil; store.showSettings = (step["on"] as? Bool) ?? true
            case "mark": trace("MARK \(step["name"] as? String ?? "shot")")
            case "keys":                                     // raw keys to the agent terminal (e.g. "\r" for a prompt)
                store.agent.view.send(txt: step["text"] as? String ?? "")
            case "music":                                    // add a track in Project Settings
                if let p = step["path"] as? String { await store.updateSettings(["music_import": .string(p)]) }
            case "select": store.selection = Int(num("i"))
            case "clearScreen":                              // wipe what the terminal shows (and its scrollback),
                store.agent.view.feed(text: "\u{1b}[3J\u{1b}[2J\u{1b}[H")   // e.g. the agent's start-up banner
                        case "assertClean":                              // never show the panel while the banner is on screen
                if bannerVisible(store) || !store.agent.running {
                    trace("DEMO ABORT banner visible or agent not running"); NSApp.terminate(nil)
                }
            case "waitProject":                              // the user (or a driver) opens / creates a project
                for _ in 0..<2400 where store.state == nil || store.editDir == nil { try? await Task.sleep(for: .milliseconds(250)) }
            case "acceptTrust":                              // the agent asks to trust a new folder: say yes
                for _ in 0..<Int(num("tries", 3)) {
                    let v = store.agent.view
                    v.selectAll(); let t = (v.getSelection() ?? "").suffix(2500).lowercased(); v.selectNone()
                    if t.contains("trust") && (t.contains("safety check") || t.contains("do you trust")) {
                        v.send(txt: "1"); try? await Task.sleep(for: .seconds(1)); v.send(txt: "\r")
                        trace("DEMO trust accepted")
                    }
                    try? await Task.sleep(for: .seconds(3))
                }
            case "waitNoReview":
                for _ in 0..<2400 where store.reviewing { try? await Task.sleep(for: .milliseconds(250)) }
                        case "panel":                                    // show / hide the agent panel
                store.command = ((step["on"] as? Bool) ?? true) ? .showClaude : .hideClaude
            case "startAgent":                               // start the agent while its panel is hidden
                if let d = store.editDir, let k = store.agents.agent(for: d) ?? AgentKind(rawValue: "claude") {
                    if !store.agents.checked { await store.agents.detect() }
                    // hidden panel = a zero-size terminal, and a CLI agent quits on a 0-column terminal: size it first
                    store.agent.start(k, in: d, fresh: (step["fresh"] as? Bool) ?? false)
                    try? await Task.sleep(for: .seconds(2))
                    trace("DEMO agent running=\(store.agent.running) note=\(store.agent.exitNote ?? "-")")
                    if !store.agent.running {
                        store.agent.view.selectAll()
                        trace("DEMO agent terminal: " + (store.agent.view.getSelection() ?? "").suffix(1500).replacingOccurrences(of: "\n", with: " | "))
                        store.agent.view.selectNone()
                    }
                }
            case "quit": NSApp.terminate(nil)
            default: break
            }
        }
    }
}
