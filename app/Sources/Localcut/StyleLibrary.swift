import SwiftUI
import AppKit

/// Your style library: every style on this Mac (yours and built-in), what it looks like on your own footage, its
/// description (the style card — the words that define it), its settings, and where it was used. Built-in styles
/// are read-only; duplicate one to make it yours. New styles and bigger changes are worked out with Claude.
struct StyleLibrary: View {
    @EnvironmentObject var store: Store
    @Environment(\.dismiss) private var dismiss
    @State private var selection: String?
    @State private var showNew = false
    @State private var poll: Timer?

    var body: some View {
        NavigationSplitView {
            List(selection: $selection) {
                Section("My Styles") {
                    ForEach(store.styles.filter { $0.editable }) { row($0) }
                    if !store.styles.contains(where: { $0.editable }) {
                        Text("None yet").foregroundStyle(.secondary)
                    }
                }
                Section("Built-in") {
                    ForEach(store.styles.filter { !$0.editable }) { row($0) }
                }
            }
            .navigationSplitViewColumnWidth(min: 200, ideal: 230)
            .safeAreaInset(edge: .bottom) {
                Button { showNew = true } label: { Label("New Style…", systemImage: "plus") }
                    .buttonStyle(.borderless).padding(10).frame(maxWidth: .infinity, alignment: .leading)
            }
        } detail: {
            if let s = store.styles.first(where: { $0.name == selection }) {
                StyleDetail(style: s, close: { dismiss() }).id(s.name)
            } else {
                ContentUnavailableView("Choose a style", systemImage: "paintpalette")
            }
        }
        .frame(width: 940, height: 660)
        .toolbar {
            ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } }
        }
        .sheet(isPresented: $showNew) { NewStyleSheet { name in selection = name } .environmentObject(store) }
        .task {
            await store.loadSettings()
            await store.loadStyles()
            if selection == nil {
                let current = store.settings?.style.split(separator: "+").last.map(String.init)
                selection = current.flatMap { c in store.styles.first(where: { $0.name == c })?.name } ?? store.styles.first?.name
            }
        }
        .onAppear {   // Claude may be writing a style right now: pick up new / changed files
            poll = Timer.scheduledTimer(withTimeInterval: 2, repeats: true) { _ in Task { @MainActor in await store.loadStyles() } }
        }
        .onDisappear { poll?.invalidate() }
    }

    func row(_ s: StyleItem) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            HStack {
                Text(s.name)
                if (store.settings?.style ?? "").split(separator: "+").map(String.init).contains(s.name) {
                    Image(systemName: "checkmark.circle.fill").foregroundStyle(.tint).font(.caption)
                }
            }
            Text(s.used_by.isEmpty ? "Not used yet" : "Used in \(s.used_by.count) project\(s.used_by.count == 1 ? "" : "s")")
                .font(.caption).foregroundStyle(.secondary)
        }
        .tag(s.name)
    }
}

struct StyleDetail: View {
    @EnvironmentObject var store: Store
    let style: StyleItem
    let close: () -> Void
    @State private var card = ""
    @State private var preview: StylePreviewReply?
    @State private var loadingPreview = false
    @State private var ask = ""
    @State private var bed = -14.0
    @State private var duck = -26.0
    @State private var duplicateName = ""
    @State private var showDuplicate = false

    var inUse: Bool { (store.settings?.style ?? "").split(separator: "+").map(String.init).contains(style.name) }
    var dirty: Bool { style.editable && card != style.card }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 22) {
                header
                previewSection
                descriptionSection
                if style.editable { claudeSection }
                settingsSection
                usedSection
            }
            .padding(24)
        }
        .task { card = style.card; bed = style.music.bed_db ?? -14; duck = style.music.duck_db ?? -26; await loadPreview() }
        .onChange(of: style.card) { _, new in if !dirty { card = new } }          // Claude edited it
        .onChange(of: style.updated) { _, _ in Task { await loadPreview() } }
        .alert("Duplicate “\(style.name)”", isPresented: $showDuplicate) {
            TextField("Name", text: $duplicateName)
            Button("Duplicate") {
                Task {
                    if let r = await store.styleCall("style_duplicate", ["name": .string(style.name), "new_name": .string(duplicateName)]),
                       r.created != nil { /* the list now shows it */ }
                }
            }
            Button("Cancel", role: .cancel) {}
        } message: { Text("Your copy goes in your style library, where you can change it.") }
    }

    var header: some View {
        HStack(alignment: .firstTextBaseline) {
            VStack(alignment: .leading, spacing: 4) {
                Text(style.name).font(.largeTitle.weight(.bold))
                Text(style.editable ? "My style" : "Built-in · read-only").font(.callout).foregroundStyle(.secondary)
            }
            Spacer()
            Menu {
                Button("Duplicate…") { duplicateName = style.name + "-copy"; showDuplicate = true }
                Button("Show in Finder") { NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: style.path)]) }
            } label: { Image(systemName: "ellipsis.circle") }
            .menuStyle(.borderlessButton).fixedSize()
            Button(inUse ? "In Use" : "Use for This Project") {
                Task { await store.updateSettings(["style": .string(style.name)]) }
            }
            .buttonStyle(.glassProminent)
            .disabled(inUse || store.state == nil)
        }
    }

    var previewSection: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Text("On your footage").font(.headline)
                Spacer()
                if loadingPreview { ProgressView().controlSize(.small) }
                Button("Use Current Frame") { Task { await loadPreview() } }.buttonStyle(.borderless)
                    .help("Preview on the frame under the playhead")
            }
            HStack(spacing: 10) {
                frame(preview?.before, "Original")
                frame(preview?.after, style.name)
            }
            Text(preview.map { $0.grade.isEmpty ? "This style doesn't change the colour — it sets subtitles, pacing and sound." : "Colour look: \($0.grade)" } ?? " ")
                .font(.caption).foregroundStyle(.secondary).lineLimit(2).textSelection(.enabled)
        }
    }

    func frame(_ path: String?, _ label: String) -> some View {
        ZStack(alignment: .bottomLeading) {
            Rectangle().fill(.black)
            if let path { Thumb(path: path).id(path) }
            Text(label).font(.caption.weight(.semibold)).padding(.horizontal, 8).padding(.vertical, 3)
                .background(.black.opacity(0.55), in: Capsule()).foregroundStyle(.white).padding(8)
        }
        .aspectRatio(16 / 9, contentMode: .fit)
        .clipShape(.rect(cornerRadius: 10))
    }

    var descriptionSection: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Text("Description").font(.headline)
                Text("— the words that define this style; \(store.agentName) follows them when it edits").font(.caption).foregroundStyle(.secondary)
                Spacer()
                if dirty {
                    Button("Revert") { card = style.card }.buttonStyle(.borderless)
                    Button("Save") { Task { await store.styleCall("style_save_card", ["name": .string(style.name), "card": .string(card)]) } }
                        .buttonStyle(.borderedProminent).keyboardShortcut("s")
                }
            }
            if style.editable {
                TextEditor(text: $card)
                    .font(.body)
                    .frame(minHeight: 200)
                    .padding(6)
                    .background(.background, in: RoundedRectangle(cornerRadius: 8))
                    .overlay(RoundedRectangle(cornerRadius: 8).strokeBorder(.separator))
            } else {
                Text(style.card.isEmpty ? "No description." : style.card)
                    .font(.body).textSelection(.enabled)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(12)
                    .background(.quaternary.opacity(0.4), in: RoundedRectangle(cornerRadius: 8))
                Button("Duplicate to Edit…") { duplicateName = style.name + "-mine"; showDuplicate = true }
            }
        }
    }

    var claudeSection: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Change it with \(store.agentName)").font(.headline)
            HStack {
                TextField("e.g. “warmer, a bit more contrast, subtitles smaller”", text: $ask)
                    .textFieldStyle(.roundedBorder)
                    .onSubmit(sendAsk)
                Button("Send", action: sendAsk).disabled(ask.trimmingCharacters(in: .whitespaces).isEmpty)
            }
            Text("\(store.agentName) updates the settings and the description together; the preview refreshes when it's done.")
                .font(.caption).foregroundStyle(.secondary)
        }
    }

    func sendAsk() {
        let text = ask.trimmingCharacters(in: .whitespaces)
        guard !text.isEmpty else { return }
        store.askClaudeAboutStyle("Update my localcut style “\(style.name)” (\(style.path) and \(style.card_path)): \(text). "
            + "Keep the description (.md) and the settings (.toml) consistent; the colour look is [grades] base, an ffmpeg filter. "
            + "Change only this style.")
        ask = ""
        close()
    }

    var settingsSection: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Settings").font(.headline)
            if style.summary.isEmpty { Text("Nothing beyond the defaults.").foregroundStyle(.secondary) }
            ForEach(style.summary, id: \.self) { r in
                LabeledContent(r.label) { Text(r.value).lineLimit(2).textSelection(.enabled) }
            }
            if style.editable {
                LabeledContent("Music volume") {
                    Slider(value: $bed, in: -36...0, step: 1) { e in if !e { set("bed_db", bed) } }.frame(width: 180)
                    Text("\(Int(bed)) dB").monospacedDigit().frame(width: 50, alignment: .trailing)
                }
                LabeledContent("Music under speech") {
                    Slider(value: $duck, in: -48...(-6), step: 1) { e in if !e { set("duck_db", duck) } }.frame(width: 180)
                    Text("\(Int(duck)) dB").monospacedDigit().frame(width: 50, alignment: .trailing)
                }
            }
        }
    }

    func set(_ key: String, _ v: Double) {
        Task {
            await store.styleCall("style_set", ["name": .string(style.name), key: .number(v)])
            if inUse { await store.updateSettings([:]) }                // re-plan with the new levels
        }
    }

    var usedSection: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text("Used in").font(.headline)
            if style.used_by.isEmpty { Text("No project uses this style yet.").foregroundStyle(.secondary) }
            ForEach(style.used_by, id: \.self) { u in
                Button { close(); Task { await store.open(u.edit_dir) } } label: { Label(u.title, systemImage: "film") }
                    .buttonStyle(.borderless)
                    .disabled(u.edit_dir == store.editDir)
            }
        }
    }

    func loadPreview() async {
        loadingPreview = true
        preview = await store.stylePreview(style.name)
        loadingPreview = false
    }
}

/// A new style, worked out with Claude: describe it, optionally add reference videos to learn from.
struct NewStyleSheet: View {
    @EnvironmentObject var store: Store
    @Environment(\.dismiss) private var dismiss
    let created: (String) -> Void
    @State private var name = ""
    @State private var description = ""
    @State private var references: [String] = []

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("New Style").font(.title2.weight(.semibold))
            Text("Describe the look and feel. \(store.agentName) asks what it needs to know, then writes the style into your library.")
                .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            TextField("Name", text: $name, prompt: Text("e.g. soft-japanese"))
                .textFieldStyle(.roundedBorder)
            TextEditor(text: $description)
                .frame(height: 110)
                .padding(6)
                .background(.background, in: RoundedRectangle(cornerRadius: 8))
                .overlay(RoundedRectangle(cornerRadius: 8).strokeBorder(.separator))
                .overlay(alignment: .topLeading) {
                    if description.isEmpty {
                        Text("e.g. “calm Japanese-film look, low contrast, lifted blacks; slow cuts; small white subtitles; quiet acoustic music”")
                            .foregroundStyle(.tertiary).padding(11).allowsHitTesting(false)
                    }
                }
            VStack(alignment: .leading, spacing: 6) {
                HStack {
                    Text("Reference videos (optional)").font(.callout.weight(.medium))
                    Spacer()
                    Button("Add Videos…") { addVideos() }
                }
                ForEach(references, id: \.self) { r in
                    HStack {
                        Image(systemName: "film").foregroundStyle(.secondary)
                        Text(URL(fileURLWithPath: r).lastPathComponent).lineLimit(1)
                        Spacer()
                        Button { references.removeAll { $0 == r } } label: { Image(systemName: "xmark.circle.fill") }
                            .buttonStyle(.borderless).foregroundStyle(.secondary)
                    }
                    .font(.callout)
                }
                if !references.isEmpty {
                    Text("localcut measures their cut rhythm, speech, loudness and look first; \(store.agentName) turns that into the style.")
                        .font(.caption).foregroundStyle(.secondary)
                }
            }
            HStack {
                Spacer()
                Button("Cancel") { dismiss() }.keyboardShortcut(.cancelAction)
                Button("Create with \(store.agentName)") { create() }
                    .buttonStyle(.glassProminent)
                    .keyboardShortcut(.defaultAction)
                    .disabled(slugged.isEmpty || (description.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && references.isEmpty))
            }
        }
        .padding(22)
        .frame(width: 520)
    }

    var slugged: String {
        name.lowercased().replacingOccurrences(of: "[^a-z0-9]+", with: "-", options: .regularExpression)
            .trimmingCharacters(in: CharacterSet(charactersIn: "-"))
    }

    func addVideos() {
        let p = NSOpenPanel()
        p.allowsMultipleSelection = true
        p.allowedContentTypes = [.movie]
        p.message = "Videos whose style you like"
        if p.runModal() == .OK { references += p.urls.map(\.path).filter { !references.contains($0) } }
    }

    func create() {
        let dir = store.styleUserDir.isEmpty ? "~/.config/localcut/styles" : store.styleUserDir
        var msg = "Create a new localcut style called “\(slugged)” in my style library: \(dir)/\(slugged).toml (settings) and \(dir)/\(slugged).md (the description). "
        if !description.isEmpty { msg += "What I want: \(description.replacingOccurrences(of: "\n", with: " ")). " }
        if !references.isEmpty {
            msg += "First measure these reference videos with `localcut style new \(slugged) --from \(references.map { "\"\($0)\"" }.joined(separator: " "))`, look at the analysis it writes, then refine. "
        }
        // name the templates exactly, so the agent doesn't go looking through the disk for them
        let tpl = store.styleBuiltinDir.isEmpty ? "the built-in styles folder (`localcut config paths`)" : store.styleBuiltinDir
        msg += "Follow the templates _template.toml and _template.md in \(tpl): the colour look is [grades] base (an ffmpeg filter), "
            + "plus subtitles, music levels and loudness; the .md says in plain words how the style looks, cuts, titles and sounds. "
            + "Ask me anything that is unclear before writing, and keep it short."
        store.askClaudeAboutStyle(msg)
        created(slugged)
        dismiss()
    }
}
