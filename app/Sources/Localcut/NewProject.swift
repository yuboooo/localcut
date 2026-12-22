import SwiftUI
import AppKit

/// "New Project" for a folder of videos: confirm what was found, name it, pick the shape. Creating is instant;
/// the footage is prepared afterwards in the background (see PrepStatus).
struct NewProjectSheet: View {
    @EnvironmentObject var store: Store
    let info: FolderInfo
    @State private var name = ""
    @State private var displayName = ""
    @State private var orientation = "landscape"
    @State private var style = ""
    @State private var creating = false
    @State private var prepare = true

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            HStack(spacing: 12) {
                Image(systemName: "film.stack").font(.system(size: 30)).foregroundStyle(.tint)
                VStack(alignment: .leading, spacing: 2) {
                    Text("New Project").font(.title2.weight(.semibold))
                    Text(info.folder).font(.caption).foregroundStyle(.secondary).lineLimit(1).truncationMode(.middle)
                }
            }

            if (info.videos ?? 0) == 0 {
                noVideos
            } else {
                if let d = info.duration {
                    Label {
                        Text("\(info.videos ?? 0) video\(info.videos == 1 ? "" : "s") · \(duration(d)) of footage")
                    } icon: { Image(systemName: "checkmark.circle.fill").foregroundStyle(.green) }
                    .font(.callout)
                } else {
                    HStack(spacing: 8) {
                        ProgressView().controlSize(.small)
                        Text("\(info.videos ?? 0) video\(info.videos == 1 ? "" : "s") · measuring how long they are…")
                    }
                    .font(.callout).foregroundStyle(.secondary)
                }

                Form {
                    TextField("Project name", text: $displayName, prompt: Text(info.title ?? "Project name"))
                    TextField("Export prefix", text: $name, prompt: Text("my-film"))
                    Picker("Shape", selection: $orientation) {
                        Label("Landscape 16:9", systemImage: "rectangle").tag("landscape")
                        Label("Portrait 9:16", systemImage: "rectangle.portrait").tag("portrait")
                    }
                    .pickerStyle(.segmented)
                }
                .formStyle(.grouped)
                .scrollDisabled(true)
                .frame(height: 140)
                VStack(alignment: .leading, spacing: 6) {
                    Toggle("Prepare footage on this Mac", isOn: $prepare)
                    Text(prepare ? "Start editing right away. Speech, shots and sound are analyzed in the background (about \(estimate))."
                                 : "You can start later from Prepare Footage in the toolbar.")
                        .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                }
            }

            HStack {
                if (info.videos ?? 0) > 0 {
                    Label("Originals stay untouched", systemImage: "lock")
                        .font(.caption).foregroundStyle(.secondary)
                        .help("Project files are saved in an edit folder beside the videos.")
                }
                Spacer()
                Button("Cancel") { store.newProject = nil }.keyboardShortcut(.cancelAction)
                Button {
                    creating = true
                    Task { await store.createProject(info, name: name, displayName: displayName, orientation: orientation, style: style, prepare: prepare); creating = false }
                } label: {
                    if creating { ProgressView().controlSize(.small).padding(.horizontal, 14) } else { Text("Create Project") }
                }
                .buttonStyle(.glassProminent)
                .keyboardShortcut(.defaultAction)
                .disabled(creating || (info.videos ?? 0) == 0)
            }
        }
        .padding(24)
        .frame(width: 500)
        .onAppear {
            name = info.name ?? ""
            orientation = info.orientation ?? "landscape"
        }
        .onChange(of: info.orientation) { _, o in if let o { orientation = o } }   // measured shape arrives
    }

    var estimate: String {
        // measured: speech ≈ 4 s per minute of audio, shots ≈ 1/3 of real time
        guard info.duration != nil else { return "a while, depending on how much footage there is" }
        let s = (info.duration ?? 0) * (4.0 / 60 + 1.0 / 3) + 10
        return s < 90 ? "a minute" : "\(Int((s / 60).rounded())) minutes"
    }

    @ViewBuilder var noVideos: some View {
        VStack(alignment: .leading, spacing: 8) {
            Label("No videos directly in this folder.", systemImage: "exclamationmark.triangle.fill")
                .foregroundStyle(.orange).font(.callout)
            if let subs = info.subfolders_with_videos, !subs.isEmpty {
                Text("These folders inside it have videos — pick one:").font(.callout).foregroundStyle(.secondary)
                ForEach(subs.prefix(8), id: \.self) { sub in
                    Button { Task { await store.open(info.folder + "/" + sub) } } label: {
                        Label(sub, systemImage: "folder")
                    }
                    .buttonStyle(.borderless)
                }
            } else {
                Text("Choose the folder that holds the videos for one film.").font(.callout).foregroundStyle(.secondary)
            }
        }
    }
}

/// Toolbar status while footage is being prepared: one line + a bar; click for the steps.
struct PrepStatus: View {
    @EnvironmentObject var store: Store
    @State private var showDetails = false

    var body: some View {
        if store.prepRunning || store.prep != nil || store.needsPrep {
            Button { showDetails.toggle() } label: {
                HStack(spacing: 8) {
                    if store.prepFinishedAt != nil {
                        if store.prepWarnings.isEmpty {
                            Label("Footage ready", systemImage: "checkmark.circle.fill").foregroundStyle(.green)
                        } else {
                            Label("Ready with warnings", systemImage: "exclamationmark.triangle").foregroundStyle(.orange)
                        }
                    } else if store.prepRunning, let p = store.prep {
                        ProgressView(value: max(0.02, p.fraction)).frame(width: 48)
                        Text("Preparing \(Int(p.fraction * 100))%").monospacedDigit().lineLimit(1)
                    } else {
                        Image(systemName: "waveform")
                        Text("Prepare Footage")
                    }
                }
                .font(.callout)
                .padding(.horizontal, 4)
            }
            .help("Footage preparation")
            .popover(isPresented: $showDetails, arrowEdge: .bottom) { PrepDetails().environmentObject(store) }
        }
    }

    static func headline(_ p: PrepProgress) -> String {
        switch p.stage {
        case "speech": return p.total > 0 ? "Listening to speech · \(min(p.done + 1, p.total)) of \(p.total)" : "Listening to speech"
        case "shots": return p.total > 0 ? "Finding shots · \(min(p.done + 1, p.total)) of \(p.total)" : "Finding shots"
        case "audio": return "Scanning sound · \(min(p.done + 1, p.total)) of \(p.total)"
        case "reading": return "Building the script"
        case "done": return "Footage ready"
        default: return "Getting started…"
        }
    }

    static func remaining(_ p: PrepProgress) -> String {
        guard p.stage != "done", p.fraction > 0.03 else { return "" }
        let s = p.eta_s
        return s < 60 ? "· under a minute left" : "· about \(Int((s / 60).rounded())) min left"
    }
}

struct PrepDetails: View {
    @EnvironmentObject var store: Store

    var body: some View {
        let p = store.prep
        VStack(alignment: .leading, spacing: 14) {
            Text(store.prepFinishedAt != nil ? "Footage ready" : (store.prepRunning ? "Preparing your footage" : "Footage not prepared"))
                .font(.headline)
            if let p {
                ProgressView(value: p.fraction) {
                    HStack {
                        Text(PrepStatus.headline(p))
                        Text("\(Int(p.fraction * 100))%").monospacedDigit()
                        Spacer()
                        Text(PrepStatus.remaining(p).replacingOccurrences(of: "· ", with: "")).foregroundStyle(.secondary)
                    }
                    .font(.caption)
                }
            }
            VStack(alignment: .leading, spacing: 10) {
                row(1, "Listening to speech", "Turns every spoken word into text with timings — this is what subtitles and \(store.agentName) read.",
                    stage: "speech", p: p)
                row(2, "Finding shots", "Detects every camera cut and saves frames, so the timeline and \(store.agentName) can see the footage.",
                    stage: "shots", p: p)
                row(3, "Scanning sound", "Finds changes in sound level, including between words.", stage: "audio", p: p)
                row(4, "Building the script", "Writes the readable overview of all takes.", stage: "reading", p: p)
            }
            if !store.prepWarnings.isEmpty {
                VStack(alignment: .leading, spacing: 4) {
                    ScrollView {
                        ForEach(store.prepWarnings.indices, id: \.self) { i in
                            Label(store.prepWarnings[i], systemImage: "exclamationmark.triangle").font(.caption).foregroundStyle(.orange)
                        }
                    }.frame(maxHeight: 84)
                }
            }
            Text("Preparation runs locally. You can keep editing and talking to your agent. Missing analysis is checked when you reopen. Stopping pauses automatic work and keeps completed analysis.")
                .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            Toggle("Keep this Mac awake while preparing", isOn: Binding(
                get: { UserDefaults.standard.bool(forKey: "keepAwakeWhilePreparing") },
                set: { UserDefaults.standard.set($0, forKey: "keepAwakeWhilePreparing") }))
                .font(.caption)
                .help("Stops the Mac from going to sleep on its own while footage is prepared (closing the lid still sleeps). Applies the next time preparation starts.")
            HStack {
                Spacer()
                if store.prepRunning {
                    Button(store.stoppingPrep ? "Stopping…" : "Stop") { store.stopPreparing() }.disabled(store.stoppingPrep)
                } else if store.needsPrep {
                    Button("Prepare Footage") { store.startPreparing() }.buttonStyle(.glassProminent)
                }
            }
        }
        .padding(18)
        .frame(width: 380)
    }

    func row(_ n: Int, _ title: String, _ detail: String, stage: String, p: PrepProgress?) -> some View {
        let order = ["start": 0, "speech": 1, "shots": 2, "audio": 3, "reading": 4, "done": 5]
        let cur = order[p?.stage ?? "start"] ?? 0
        let mine = order[stage] ?? 0
        let state: Int = store.prepFinishedAt != nil || cur > mine ? 2 : (cur == mine && store.prepRunning ? 1 : 0)
        return HStack(alignment: .top, spacing: 10) {
            Group {
                switch state {
                case 2: Image(systemName: "checkmark.circle.fill").foregroundStyle(.green)
                case 1: ProgressView().controlSize(.small)
                default: Image(systemName: "circle").foregroundStyle(.tertiary)
                }
            }
            .frame(width: 18)
            VStack(alignment: .leading, spacing: 2) {
                HStack {
                    Text(title).font(.callout.weight(state == 1 ? .semibold : .regular))
                    if state == 1, let p, p.total > 0 {
                        Text("\(min(p.done + 1, p.total)) of \(p.total)").font(.caption.monospacedDigit()).foregroundStyle(.secondary)
                    }
                }
                if state == 1, let f = p?.file { Text(f).font(.caption).foregroundStyle(.secondary).lineLimit(1).truncationMode(.middle) }
                else { Text(detail).font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true) }
            }
        }
    }
}


/// Project Settings (⌘,): everything that isn't the cut itself. Changes apply right away.
struct SettingsSheet: View {
    @EnvironmentObject var store: Store
    @Environment(\.dismiss) private var dismiss
    private enum Pane: String, CaseIterable {
        case film = "Film", music = "Music", export = "Export", agent = "Agent"
    }
    @State private var pane = Pane.film
    @State private var name = ""
    @State private var displayName = ""
    @State private var bed = -14.0
    @State private var duck = -26.0
    @State private var busy = false

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text("Project Settings").font(.title2.weight(.semibold))
            if let st = store.settings {
                Picker("Settings category", selection: $pane) {
                    ForEach(Pane.allCases, id: \.self) { tab in Text(tab.rawValue).tag(tab) }
                }.pickerStyle(.segmented).labelsHidden()
                Form {
                    switch pane {
                    case .film:
                        Section {
                            TextField("Project name", text: $displayName, prompt: Text("Use folder name"))
                                .onSubmit { change([:]) }
                            TextField("Export prefix", text: $name, prompt: Text("my-film"))
                                .onSubmit { change([:]) }
                            Picker("Shape", selection: Binding(get: { st.orientation }, set: { change(["orientation": .string($0)]) })) {
                                Label("Landscape 16:9", systemImage: "rectangle").tag("landscape")
                                Label("Portrait 9:16", systemImage: "rectangle.portrait").tag("portrait")
                            }
                            .pickerStyle(.segmented)
                        } footer: {
                            Text("Renaming the project keeps your folder and files in place. The prefix applies to future exports.").font(.caption).foregroundStyle(.secondary)
                        }
                        Section {
                            Picker("Style", selection: Binding(get: { st.style }, set: { change(["style": .string($0)]) })) {
                                Text("None").tag("")
                                ForEach(st.styles, id: \.self) { Text($0).tag($0) }
                                if !st.style.isEmpty, !st.styles.contains(st.style) { Text(st.style).tag(st.style) }
                            }
                            Button("Style Library…") { dismiss(); DispatchQueue.main.asyncAfter(deadline: .now() + 0.3) { store.showStyleLibrary = true } }
                        } footer: {
                            Text("Styles set colour, subtitles and music levels.")
                                .font(.caption).foregroundStyle(.secondary)
                        }
                    case .music:
                        Section("Music") {
                            Picker("Track", selection: Binding(get: { st.music.file ?? "" }, set: { change(["music_file": .string($0)]) })) {
                                Text("No music").tag("")
                                ForEach(st.music_files, id: \.self) { Text($0).tag($0) }
                            }
                            Button("Add a Track…") { addTrack() }
                            if st.music.file != nil {
                                LabeledContent("Volume") {
                                    Slider(value: $bed, in: -36...0, step: 1) { e in if !e { change(["bed_db": .number(bed)]) } }
                                        .frame(width: 180)
                                    Text("\(Int(bed)) dB").monospacedDigit().frame(width: 52, alignment: .trailing)
                                }
                                LabeledContent("Under speech") {
                                    Slider(value: $duck, in: -48...(-6), step: 1) { e in if !e { change(["duck_db": .number(duck)]) } }
                                        .frame(width: 180)
                                    Text("\(Int(duck)) dB").monospacedDigit().frame(width: 52, alignment: .trailing)
                                }
                            }
                        }
                    case .export:
                        Section {
                            Picker("Default resolution", selection: Binding(get: { st.output.resolution }, set: {
                                change(["resolution": .number(Double($0))])
                            })) {
                                Text("1080p HD").tag(1080)
                                Text("4K UHD").tag(2160)
                            }.pickerStyle(.segmented)
                            Picker("Video codec", selection: Binding(get: { st.output.codec }, set: {
                                change(["codec": .string($0)])
                            })) {
                                Text("H.264").tag("h264")
                                Text("HEVC (10-bit)").tag("hevc")
                            }
                            VideoBitratePicker(selection: Binding(get: { st.output.bitrate_mbps }, set: {
                                change(["bitrate_mbps": .number(Double($0))])
                            }), projectRate: st.output.bitrate_mbps,
                               automatic: VideoBitratePicker.target(resolution: st.output.resolution, codec: st.output.codec))
                            LabeledContent("Destination") {
                                Button("Open Exports Folder") { store.revealExports() }
                            }
                        } header: {
                            Text("Export")
                        } footer: {
                            Text("Override these defaults for a single export with ⌘E.")
                        }
                        Section { CoverPicker().environmentObject(store) }
                    case .agent:
                        if let d = store.editDir { AgentSettings(agents: store.agents, editDir: d) }
                    }
                }
                .formStyle(.grouped)
                .disabled(busy)
                .onChange(of: pane) { old, _ in
                    if old == .film { change([:]) }
                }
            } else {
                ProgressView().frame(maxWidth: .infinity, minHeight: 200)
            }
            HStack {
                if busy { ProgressView().controlSize(.small); Text("Applying…").foregroundStyle(.secondary).font(.callout) }
                Spacer()
                Button("Done") { change([:]); dismiss() }.disabled(busy || store.settings == nil)
                    .keyboardShortcut(.defaultAction)
            }
        }
        .padding(22)
        .frame(width: 560, height: 510)
        .task { await store.loadSettings(); sync() }
        .onChange(of: store.settings) { _, _ in sync() }
    }

    func sync() {
        guard let st = store.settings else { return }
        displayName = st.display_name; name = st.name; bed = st.music.bed_db; duck = st.music.duck_db
    }

    func change(_ c: [String: JSON]) {
        guard !busy, let st = store.settings else { return }
        var changes = c
        if displayName != st.display_name { changes["display_name"] = .string(displayName) }
        if !name.isEmpty && name != st.name { changes["name"] = .string(name) }
        guard !changes.isEmpty else { sync(); return }
        busy = true
        Task { await store.updateSettings(changes); sync(); busy = false }
    }

    func addTrack() {
        let p = NSOpenPanel()
        p.allowedContentTypes = [.audio]
        p.message = "Choose a music track (it is copied into the project; the original stays where it is)"
        if p.runModal() == .OK, let u = p.url { change(["music_import": .string(u.path)]) }
    }
}


/// Shown while a project opens: what is happening, and how far along.
struct OpeningCard: View {
    let title: String
    let engine: PreviewEngine
    var body: some View {
        ZStack {
            Rectangle().fill(.background.opacity(0.6))
            VStack(spacing: 14) {
                Text(title.isEmpty ? "Opening project…" : "Opening “\(title)”").font(.title3.weight(.semibold))
                if engine.loadTotal > 0 {
                    ProgressView(value: Double(engine.loadDone), total: Double(max(1, engine.loadTotal))).frame(width: 260)
                    Text("Loading clips · \(engine.loadDone) of \(engine.loadTotal)").font(.callout).foregroundStyle(.secondary).monospacedDigit()
                } else {
                    ProgressView().controlSize(.regular)
                    Text("Reading the cut…").font(.callout).foregroundStyle(.secondary)
                }
            }
            .padding(28)
            .glassEffect(.regular, in: .rect(cornerRadius: 22))
        }
        .transition(.opacity)
    }
}


/// Settings → Agent: who edits this project, and the default for every project.
struct AgentSettings: View {
    @ObservedObject var agents: Agents
    let editDir: String
    var body: some View {
        Section {
            Picker("This project", selection: Binding(get: { agents.projectChoice(editDir) },
                                                      set: { agents.setProjectChoice($0, for: editDir) })) {
                Text("Default (\(agents.defaultAgent?.name ?? "not set"))").tag(AgentKind?.none)
                ForEach(AgentKind.allCases) { k in
                    Text(k.name + (agents.installed.contains(k) ? "" : " — not installed")).tag(AgentKind?.some(k))
                }
            }
            Picker("Default for all projects", selection: $agents.defaultAgent) {
                if agents.defaultAgent == nil { Text("Not set").tag(AgentKind?.none) }
                ForEach(AgentKind.allCases) { k in
                    Text(k.name + (agents.installed.contains(k) ? "" : " — not installed")).tag(AgentKind?.some(k))
                }
            }
        } header: { Text("Agent") } footer: {
            Text("Switching agents starts a new session for this project.")
                .font(.caption).foregroundStyle(.secondary)
        }
        .task { if !agents.checked { await agents.detect() } }
    }
}
