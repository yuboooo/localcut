import SwiftUI
import AVKit

private struct Observation: Decodable, Identifiable {
    let id, source, observation, interpretation, evidence: String
    let path: String?
    let start, end: Double
    let stale: Bool
}

private struct Observations: Decodable {
    let items: [Observation]
    let total, offset: Int
}

private struct StoryCatalog: Decodable {
    struct Entry: Decodable { let name, title: String; let cut: String? }
    let stories: [Entry]
}

private struct Outline: Decodable {
    struct Event: Decodable {
        let title, purpose: String
        let insights: [String]
        let uncertainty: String?
    }
    let name: String
    let events: [Event]
    let insights: [String: Observation]
    let warnings: [String]
}

private struct Preference: Decodable, Identifiable {
    let id, text, context, status, scope, reason, cut: String
    let evidence_summary: [String]?
    let expired: Bool?
    let revision: Int
    var pending: Bool { status == "pending" }
}

private struct Preferences: Decodable {
    let items: [Preference]
    let recording: Bool
    let review: IdleReview?
}

private struct IdleReview: Decodable {
    let note, state: String
    let agent: String?
    let completed: Double?
    let proposed: Bool?
    let names: [String: String]?
    let evidence: Evidence?

    struct Evidence: Decodable {
        struct Cut: Decodable { let cut: String; let shots, exports: Int }
        struct Change: Decodable {
            struct Shot: Decodable { let index: Int? }
            let cut, batch: String
            let decision, origin: String?
            let kinds, fields: [String]
            let before, after, proposed: Shot?
        }
        struct Pair: Decodable { let left, right: String; let counts: [String: Int] }
        let cuts: [Cut]
        let changes: [Change]
        let comparisons: [Pair]
    }

    private func name(_ alias: String) -> String {
        names?[alias].map { "\(alias) · \($0)" } ?? alias
    }

    var details: [String] {
        guard let evidence else { return [] }
        var rows = evidence.cuts.map { "\(name($0.cut)) · Shots \($0.shots) · Exports \($0.exports)" }
        for change in evidence.changes {
            let index = (change.before ?? change.after ?? change.proposed)?.index
            let shot = index.flatMap { (0..<Int.max).contains($0) ? " · Shot \($0 + 1)" : nil } ?? ""
            let action = change.decision ?? change.origin ?? "change"
            let fields = (change.kinds + change.fields).joined(separator: ", ")
            rows.append("\(change.batch) · \(name(change.cut))\(shot) · \(action) · \(fields)")
        }
        for pair in evidence.comparisons {
            let counts = pair.counts.sorted { $0.key < $1.key }.map { "\($0.value) \($0.key)" }
            let differences = counts.isEmpty ? "No segment differences" : counts.joined(separator: ", ")
            rows.append("\(pair.left) ↔ \(pair.right) · \(differences)")
        }
        return rows
    }
}

private struct IdleReviewRow: View {
    let review: IdleReview
    @State private var expanded = false
    var body: some View {
        VStack(alignment: .leading, spacing: 7) {
            if review.state == "unavailable" {
                Text("Could not read the saved review.").foregroundStyle(.secondary)
            } else {
                HStack {
                    if let agent = review.agent { Text(agent == "codex" ? "Codex" : "Claude Code").bold() }
                    if let time = review.completed {
                        Text(Date(timeIntervalSince1970: time), format: .dateTime.year().month().day().hour().minute())
                    } else { Text("Review time unavailable") }
                    Spacer()
                    if let proposed = review.proposed {
                        Text(proposed ? "Suggested a preference" : "No new preference suggested")
                    }
                }.font(.callout).foregroundStyle(.secondary)
                if review.state == "older" {
                    Label("Earlier edit history. The evidence has changed since this review.", systemImage: "clock")
                        .foregroundStyle(.orange).font(.callout)
                }
                if !review.note.isEmpty {
                    Text(verbatim: review.note).textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
                } else {
                    Text("Review complete. No additional observations.").foregroundStyle(.secondary)
                }
                if let evidence = review.evidence {
                    Button { expanded.toggle() } label: {
                        Label("Review evidence · Cuts \(evidence.cuts.count) · Changes \(evidence.changes.count) · Comparisons \(evidence.comparisons.count)",
                              systemImage: expanded ? "chevron.down" : "chevron.right")
                    }.buttonStyle(.plain).foregroundStyle(Color.accentColor)
                    if expanded {
                        let rows = review.details
                        VStack(alignment: .leading, spacing: 5) {
                            ForEach(rows.indices, id: \.self) { i in Text(verbatim: rows[i]) }
                        }.frame(maxWidth: .infinity, alignment: .leading).font(.callout).textSelection(.enabled)
                    }
                } else if review.state == "current" {
                    Text("Evidence details unavailable for this earlier review.").font(.caption).foregroundStyle(.secondary)
                }
            }
        }.padding(.vertical, 6)
    }
}

private enum Page: String, CaseIterable {
    case observations = "Observations", stories = "Stories", preferences = "Preferences"

    var actionTitle: String {
        switch self {
        case .observations: return "Analyze Footage"
        case .stories: return "Create Story Outline"
        case .preferences: return "Review My Editing Style"
        }
    }

    var prompt: String {
        switch self {
        case .observations:
            return "Use localcut insights list and inspect to explore this project's footage. Check relevant source frames and sound where supported. Save grounded observations with localcut insights put, separating evidence from interpretation. Summarize coverage and uncertainty. Leave the cut unchanged."
        case .stories:
            return "Use localcut insights search and inspect the supporting footage as needed. Propose an event sequence grounded in current observations, saving it as a new localcut story outline with purpose and uncertainty. Explain the choices. Leave the cut unchanged."
        case .preferences:
            return "Review localcut feedback for the current cut and localcut taste list. Consider reversals, passive retention and counterexamples. If a pattern is supported, use localcut taste propose with real batch IDs, context and reasons. Leave approvals, preferences and the cut unchanged."
        }
    }
}

struct EditingNotebook: View {
    @EnvironmentObject private var store: Store
    @Environment(\.dismiss) private var dismiss
    @State private var page: Page = {
        guard ProcessInfo.processInfo.environment["LOCALCUT_SELFTEST"] != nil,
              let tab = ProcessInfo.processInfo.environment["LOCALCUT_SELFTEST_NOTEBOOK"] else { return .observations }
        return ["Review", "ReviewSettings"].contains(tab) ? .preferences : (Page(rawValue: tab) ?? .observations)
    }()
    @State private var notes: Observations?
    @State private var catalog: [StoryCatalog.Entry] = []
    @State private var outline: Outline?
    @State private var preferences: Preferences?
    @State private var showReviewSettings = ProcessInfo.processInfo.environment["LOCALCUT_SELFTEST_NOTEBOOK"] == "ReviewSettings"
    @State private var query = ""
    @State private var search = ""
    @State private var offset = 0
    @State private var selected = ""
    @State private var includeOtherCuts = false
    private var visibleStories: [StoryCatalog.Entry] {
        includeOtherCuts ? catalog : catalog.filter { $0.cut == nil || $0.cut == store.cut }
    }
    @State private var playing: Observation?
    @State private var editing: Preference?
    @State private var removing: Preference?
    @State private var busy = false
    @State private var error: String?
    @State private var generation = UUID()

    private var hasResults: Bool {
        switch page {
        case .observations: return !search.isEmpty || (notes?.total ?? 0) > 0
        case .stories: return !visibleStories.isEmpty
        case .preferences:
            guard let preferences else { return false }
            return !preferences.items.isEmpty || (preferences.recording && preferences.review != nil)
        }
    }

    private var draftBlocker: String? {
        if store.drawingActive { return "Finish drawing first." }
        if !store.askDraft.isEmpty { return "Finish your current draft first." }
        return nil
    }

    private func draft(_ action: Page) {
        guard draftBlocker == nil, !busy else { return }
        store.askDraft = action.prompt
        if action == .stories {
            store.askDraft += " For this version use localcut story put NAME --cut \(store.cut). Give the outline a concise title describing the story. Leave out the project name, film title and version label."
        }
        store.command = .showClaude
        dismiss()
    }

    private var actions: some View {
        Menu {
            Section(draftBlocker ?? "Draft for \(store.agentName)") {
                ForEach(Page.allCases, id: \.self) { action in
                    Button(action.actionTitle) { draft(action) }.disabled(draftBlocker != nil)
                }
            }
        } label: {
            Label("AI actions", systemImage: "sparkles").labelStyle(.iconOnly)
        }
        .menuIndicator(.hidden)
        .frame(width: 36)
        .help(draftBlocker ?? "AI actions · Prepare an editable draft for \(store.agentName)")
    }

    private func emptyState(_ action: Page, title: String, icon: String, detail: String) -> some View {
        ContentUnavailableView {
            Label(title, systemImage: icon)
        } description: {
            Text(draftBlocker ?? detail)
        } actions: {
            Button { draft(action) } label: {
                Label(action.actionTitle, systemImage: "sparkles")
            }
            .buttonStyle(.bordered)
            .disabled(busy || draftBlocker != nil)
            .help(draftBlocker ?? "Prepare an editable draft for \(store.agentName)")
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    var body: some View {
        VStack(spacing: 0) {
            HStack {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Editing Notebook").font(.callout).foregroundStyle(.secondary)
                    if let title = store.state?.project.title {
                        Text(verbatim: title).font(.title2.bold())
                            .lineLimit(1).truncationMode(.middle).help(title)
                            .accessibilityLabel("Project: \(title)")
                    }
                }
                Spacer()
                Picker("Section", selection: $page) {
                    ForEach(Page.allCases, id: \.self) { Text($0.rawValue).tag($0) }
                }.labelsHidden().pickerStyle(.segmented).fixedSize()
                Spacer()
                ZStack {
                    if busy { ProgressView().controlSize(.small) }
                    else if hasResults { actions }
                }.frame(width: 36)
                Button { Task { await load() } } label: { Image(systemName: "arrow.clockwise") }
                    .accessibilityLabel("Refresh notebook").help("Refresh notebook (⌘R)")
                    .keyboardShortcut("r").disabled(busy)
                Button("Done") { dismiss() }.keyboardShortcut(.cancelAction)
            }.padding(18)
            Divider()
            if let error { Text(error).foregroundStyle(.red).textSelection(.enabled).padding(10) }
            Group {
                switch page {
                case .observations: observations
                case .stories: stories
                case .preferences: taste
                }
            }.frame(maxWidth: .infinity, maxHeight: .infinity)
        }
        .frame(minWidth: 768, idealWidth: 830, maxWidth: 1080, minHeight: 450, idealHeight: 556, maxHeight: 820)
        .onChange(of: store.editDir) { _, _ in dismiss() }
        .task(id: page) { store.engine.pause(); await load() }
        .sheet(item: $playing) { ClipPlayer(note: $0) }
        .sheet(item: $editing) { item in
            ReviewPreference(item: item) { action, changes in
                try await update(item, action: action, changes: changes)
            }
        }
        .confirmationDialog("Remove this preference?", isPresented: Binding(
            get: { removing != nil }, set: { if !$0 { removing = nil } }
        ), presenting: removing) { item in
            Button(item.pending ? "Reject suggestion" : "Forget preference", role: .destructive) {
                Task { await change { try await update(item, action: item.pending ? "reject" : "forget") } }
            }
        } message: { item in
            Text(item.scope == "global" ? "This will remove the preference from all projects." : "Only this project will change.")
        }
    }

    private func load() async {
        let request = UUID()
        generation = request
        busy = true
        error = nil
        defer { if generation == request { busy = false } }
        do {
            switch page {
            case .observations:
                let args = store.baseArgs(body: .object(["query": .string(search), "offset": .number(Double(offset))]))
                let result = try await store.server.json(Observations.self, "insights", args)
                guard generation == request else { return }
                notes = result
                trace("Notebook observations \(result.total)")
                if ProcessInfo.processInfo.environment["LOCALCUT_SELFTEST_NOTEBOOK"] == "Playback" {
                    playing = result.items.first
                }
            case .stories:
                outline = nil
                let result = try await store.server.json(StoryCatalog.self, "stories", store.baseArgs())
                guard generation == request else { return }
                catalog = result.stories
                outline = nil
                if !visibleStories.contains(where: { $0.name == selected }) {
                    selected = visibleStories.first(where: { $0.cut == store.cut })?.name ?? visibleStories.first?.name ?? ""
                }
                guard !selected.isEmpty else { return }
                let args = store.baseArgs(body: .object(["name": .string(selected)]))
                let story = try await store.server.json(Outline.self, "stories", args)
                guard generation == request else { return }
                outline = story
                trace("Notebook events \(story.events.count)")
            case .preferences:
                let result = try await store.server.json(Preferences.self, "taste", store.baseArgs())
                guard generation == request else { return }
                preferences = result
                trace("Notebook preferences \(result.items.count) review=\(result.review?.state ?? "none")")
                if ProcessInfo.processInfo.environment["LOCALCUT_SELFTEST_NOTEBOOK"] == "Review" {
                    editing = result.items.first
                }
            }
        } catch { if generation == request { self.error = error.localizedDescription; trace("Notebook load failed: \(error)") } }
    }

    private func update(_ item: Preference? = nil, action: String, changes: [String: JSON] = [:]) async throws {
        var body = changes
        body["action"] = .string(action)
        if let item {
            body["id"] = .string(item.id)
            body["revision"] = .number(Double(item.revision))
        }
        preferences = try await store.server.json(Preferences.self, "taste", store.baseArgs(body: .object(body)))
    }

    private func change(_ operation: () async throws -> Void) async {
        busy = true
        defer { busy = false }
        error = nil
        do { try await operation() } catch { self.error = error.localizedDescription }
    }

    @ViewBuilder private var observations: some View {
        if notes?.total == 0 && search.isEmpty && query.isEmpty && !busy && error == nil {
            emptyState(.observations, title: "No observations yet", icon: "film.stack",
                       detail: "Find moments in your footage and save notes linked to the original clips.")
        } else {
            searchableNotes
        }
    }

    private var searchableNotes: some View {
        VStack(spacing: 0) {
            HStack {
                TextField("Search notes, evidence or sources", text: $query)
                    .textFieldStyle(.roundedBorder).onSubmit(runSearch)
                Button("Search", action: runSearch)
                if let notes {
                    Text(notes.total == 1 ? "1 note" : "\(notes.total) notes").foregroundStyle(.secondary)
                    if offset > 0 || notes.total > 40 {
                        Button { offset = max(0, offset - 40); Task { await load() } } label: { Image(systemName: "chevron.left") }
                            .disabled(offset == 0).accessibilityLabel("Previous page").help("Previous page")
                        Button { offset += 40; Task { await load() } } label: { Image(systemName: "chevron.right") }
                            .disabled(offset + 40 >= notes.total).accessibilityLabel("Next page").help("Next page")
                    }
                }
            }.padding().disabled(busy)
            if let notes, !notes.items.isEmpty {
                List(notes.items) { note in noteRow(note).padding(.vertical, 6) }.id("\(search)-\(notes.offset)")
            } else if !busy && error == nil {
                ContentUnavailableView("No matching observations", systemImage: "magnifyingglass",
                    description: Text("Try a shorter phrase or clear the search."))
            }
        }
    }

    private func runSearch() {
        offset = 0
        search = query
        Task { await load() }
    }

    private func noteRow(_ note: Observation) -> some View {
        HStack(alignment: .top, spacing: 14) {
            Button {
                Task {
                    await change {
                        let current = try await store.server.json(Observation.self, "insights",
                            store.baseArgs(body: .object(["id": .string(note.id)])))
                        playing = current
                    }
                }
            } label: { Image(systemName: "play.circle.fill").font(.title) }
                .buttonStyle(.borderless).disabled(busy || note.stale || note.path == nil).help("Play this source interval")
                .accessibilityLabel("Play excerpt from \(note.source)")
            VStack(alignment: .leading, spacing: 5) {
                HStack {
                    Text(note.source).font(.caption.weight(.medium)).lineLimit(1).truncationMode(.middle).help(note.source)
                    Text(String(format: "%.3f – %.3f s", note.start, note.end)).font(.caption.monospacedDigit())
                    if note.stale { Label("Source changed or missing", systemImage: "exclamationmark.triangle").foregroundStyle(.orange) }
                }
                Text(verbatim: note.observation).font(.headline)
                if !note.interpretation.isEmpty { Text(verbatim: "Interpretation · " + note.interpretation) }
                if !note.evidence.isEmpty {
                    EvidenceDisclosure(text: note.evidence)
                }
            }.textSelection(.enabled)
        }.frame(maxWidth: .infinity, alignment: .leading)
    }

    @ViewBuilder private var stories: some View {
        if catalog.isEmpty {
            if !busy && error == nil {
                emptyState(.stories, title: "No outlines yet", icon: "list.number",
                           detail: "Explore a sequence of events without changing your timeline.")
            }
        } else {
            VStack(alignment: .leading) {
                HStack {
                    if visibleStories.count == 1, let entry = visibleStories.first {
                        Text(verbatim: entry.title).font(.headline).lineLimit(2).help(entry.name)
                    } else if !visibleStories.isEmpty {
                        Picker("Outline", selection: Binding(get: { selected }, set: { selected = $0; Task { await load() } })) {
                            ForEach(visibleStories, id: \.name) { entry in
                                Text(verbatim: entry.title + " · " + (entry.cut ?? "Shared")).tag(entry.name)
                            }
                        }
                    }
                    Spacer()
                    if catalog.contains(where: { $0.cut != nil && $0.cut != store.cut }) {
                        Button(includeOtherCuts ? "Current & shared" : "All versions") {
                            includeOtherCuts.toggle()
                            Task { await load() }
                        }
                    }
                }.disabled(busy).padding(.horizontal).padding(.top)
                if visibleStories.isEmpty && !busy {
                    emptyState(.stories, title: "No stories for \(store.cut)", icon: "list.number",
                               detail: "Create an outline for this cut or choose All versions to browse others.")
                }
                if let entry = visibleStories.first(where: { $0.name == selected }), let outline {
                    Text(verbatim: "\(outline.events.count) \(outline.events.count == 1 ? "event" : "events")  ·  " + (entry.cut.map { "Related cut: " + $0 } ?? "Shared across versions"))
                        .font(.callout).foregroundStyle(.secondary).padding(.horizontal)
                }
                if let outline {
                    List {
                        if !outline.warnings.isEmpty {
                            Label("Some sources have changed or are missing. Review the linked notes before editing.", systemImage: "exclamationmark.triangle").foregroundStyle(.orange)
                        }
                        ForEach(outline.events.indices, id: \.self) { i in
                            let event = outline.events[i]
                            VStack(alignment: .leading, spacing: 8) {
                                Text("\(i + 1).  \(event.title)").font(.title3.bold())
                                Text(verbatim: event.purpose)
                                if let question = event.uncertainty, !question.isEmpty { Text(verbatim: question).foregroundStyle(.secondary).italic() }
                                ForEach(event.insights.indices, id: \.self) { j in
                                    if let note = outline.insights[event.insights[j]] { noteRow(note) }
                                    else { Text("Observation unavailable").foregroundStyle(.secondary) }
                                }
                            }.padding(.vertical, 8)
                        }
                    }.id(outline.name)
                }
            }
        }
    }

    private func reviewControls(_ preferences: Preferences) -> some View {
        let kind = store.agents.agent(for: store.editDir)
        let enabled = store.maintenance.enabled(store)
        return VStack(alignment: .leading, spacing: 12) {
            HStack {
                if preferences.recording {
                    Label("Edit feedback on", systemImage: "checkmark.circle")
                    Text("·")
                    Text(kind == nil ? "No agent selected" : enabled ? "Background review on" : "Background review off")
                } else {
                    Label("Edit feedback off · Reviews paused", systemImage: "pause.circle")
                }
                Spacer()
                Button { showReviewSettings.toggle() } label: {
                    Label("Review Settings", systemImage: showReviewSettings ? "chevron.up" : "slider.horizontal.3")
                }.accessibilityValue(showReviewSettings ? "Expanded" : "Collapsed")
            }.foregroundStyle(.secondary)
            if showReviewSettings {
                Toggle("Record edit feedback for this project", isOn: Binding(get: { preferences.recording }, set: { value in
                    Task { await change { try await update(action: "recording", changes: ["enabled": .bool(value)]) } }
                })).toggleStyle(.switch).disabled(busy)
                Text("Turning this off keeps past decisions and pauses background review.")
                    .font(.callout).foregroundStyle(.secondary)
                if let kind {
                    Divider()
                    Text("When idle, this project can send anonymized edit statistics to \(kind.name). Up to 3 attempts per 24 hours across projects may use paid quota. Footage and transcripts stay local. Suggestions require your approval.")
                        .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                    Toggle("Review edits with \(kind.name) while idle", isOn: Binding(
                        get: { store.maintenance.enabled(store) },
                        set: { store.maintenance.setEnabled($0, store: store) }
                    )).toggleStyle(.switch).disabled(busy || (!preferences.recording && !enabled))
                }
            }
            if preferences.recording, enabled, let status = store.reviewStatus {
                Text(status).font(.callout).foregroundStyle(.secondary)
            }
        }.padding(.vertical, 6)
    }

    @ViewBuilder private var taste: some View {
        if let preferences {
            let pending = preferences.items.filter { $0.pending }
            List {
                reviewControls(preferences)
                if !pending.isEmpty {
                    Section("Awaiting review · \(pending.count)") {
                        ForEach(pending) { item in preferenceRow(item) }
                    }
                }
                if preferences.recording, let review = preferences.review {
                    Section("Latest background review") {
                        IdleReviewRow(review: review)
                    }
                } else if preferences.recording && store.maintenance.enabled(store) {
                    Text("No background review has completed yet.").foregroundStyle(.secondary)
                }
                if !hasResults && !showReviewSettings {
                    emptyState(.preferences, title: "No preferences yet", icon: "slider.horizontal.3",
                               detail: "Look for patterns in your edits. You choose which suggestions to keep.")
                        .padding(.vertical, 18)
                }
                ForEach(["project", "global"], id: \.self) { group in
                    let items = preferences.items.filter { !$0.pending && $0.scope == group }
                    if !items.isEmpty {
                        Section(group == "project" ? "This project" : "All projects") {
                            ForEach(items) { item in preferenceRow(item) }
                        }
                    }
                }
            }.disabled(busy)
        }
    }

    private func preferenceRow(_ item: Preference) -> some View {
        HStack {
            VStack(alignment: .leading, spacing: 5) {
                Text(verbatim: item.text).font(.headline)
                Text(verbatim: item.context).foregroundStyle(.secondary).lineLimit(2)
                if item.pending && item.expired == true {
                    Label("Evidence expired", systemImage: "exclamationmark.triangle").foregroundStyle(.orange)
                }
                if !item.reason.isEmpty && (item.evidence_summary ?? []).isEmpty {
                    Text(verbatim: item.reason).font(.callout)
                }
            }
            Spacer()
            Button(item.pending ? "Review…" : "Edit…") { editing = item }.fixedSize()
                .accessibilityHint(item.text)
            Button(item.pending ? "Reject" : "Forget", role: .destructive) { removing = item }.fixedSize()
                .accessibilityHint(item.text)
        }.buttonStyle(.bordered).padding(.vertical, 6)
    }
}

private struct ReviewPreference: View {
    @Environment(\.dismiss) private var dismiss
    let item: Preference
    let submit: (String, [String: JSON]) async throws -> Void
    @State private var text = ""
    @State private var context = ""
    @State private var global = false
    @State private var saving = false
    @State private var error: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(item.pending ? "Review suggestion" : "Edit preference").font(.title2.bold())
            if let evidence = item.evidence_summary, !evidence.isEmpty {
                ScrollView {
                    VStack(alignment: .leading, spacing: 8) {
                        Text(verbatim: item.reason)
                        Text("Recorded changes · \(item.cut)").font(.headline)
                        Text(verbatim: evidence.joined(separator: "\n"))
                    }.frame(maxWidth: .infinity, alignment: .leading).textSelection(.enabled)
                }.frame(height: 126)
                if item.pending && item.expired == true {
                    Text("Evidence expired. Reject this suggestion or request a fresh review.").foregroundStyle(.orange)
                }
            }
            Text("Preference").font(.headline)
            TextField("What should the agent remember?", text: $text, axis: .vertical).lineLimit(2...4)
            Text("When it applies").font(.headline)
            TextField("Describe the context", text: $context, axis: .vertical).lineLimit(1...3)
            if item.pending {
                Toggle("Use across all projects", isOn: $global)
            }
            Text(global ? "Only the wording and context above will be shared across projects. Remove private details first." :
                "This preference applies only to this project.").foregroundStyle(.secondary)
            if let error { Text(error).foregroundStyle(.red) }
            HStack {
                Spacer()
                Button("Cancel") { dismiss() }.keyboardShortcut(.cancelAction)
                Button(item.pending ? (global ? "Confirm for All Projects" : "Confirm for Project") : "Save") {
                    saving = true
                    Task {
                        defer { saving = false }
                        do {
                            try await submit(item.pending ? "confirm" : "edit",
                                             ["text": .string(text), "context": .string(context),
                                              "scope": .string(global ? "global" : "project")])
                            dismiss()
                        } catch { self.error = error.localizedDescription }
                    }
                }.buttonStyle(.borderedProminent)
                .disabled((item.pending && item.expired == true) || [text, context].contains { $0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty })
            }
        }.frame(width: 500).padding(24).disabled(saving)
        .onAppear { text = item.text; context = item.context; global = item.scope == "global" }
    }
}

private struct ClipPlayer: View {
    @Environment(\.dismiss) private var dismiss
    let note: Observation
    @State private var player = AVPlayer()
    @State private var failed = false
    @State private var seeking = false

    var body: some View {
        VStack {
            HStack {
                Text(note.source).lineLimit(1).truncationMode(.middle)
                Spacer()
                Button("Replay") { Task { await replay() } }.disabled(seeking || player.currentItem == nil)
                Button("Done") { dismiss() }.keyboardShortcut(.cancelAction)
            }
            if failed { Text("Could not open this source interval. Refresh the notebook.").foregroundStyle(.red) }
            VideoPlayer(player: player).frame(width: 640, height: 360)
            Text(verbatim: note.observation).lineLimit(2)
        }.padding()
        .task {
            guard let path = note.path, FileManager.default.fileExists(atPath: path) else { failed = true; return }
            let item = AVPlayerItem(url: URL(fileURLWithPath: path))
            item.reversePlaybackEndTime = CMTime(seconds: note.start, preferredTimescale: 60000)
            item.forwardPlaybackEndTime = CMTime(seconds: note.end, preferredTimescale: 60000)
            player.replaceCurrentItem(with: item)
            await replay()
        }
        .onDisappear { player.pause(); player.replaceCurrentItem(with: nil) }
    }

    private func replay() async {
        guard !seeking else { return }
        seeking = true
        defer { seeking = false }
        failed = false
        let start = CMTime(seconds: note.start, preferredTimescale: 60000)
        let ok = await player.seek(to: start, toleranceBefore: .zero, toleranceAfter: .zero)
        guard !Task.isCancelled else { return }
        if ok && player.currentItem?.status != .failed {
            if ProcessInfo.processInfo.environment["LOCALCUT_SELFTEST_NOTEBOOK"] != nil {
                trace("Notebook seek at \(player.currentTime().seconds)")
            } else { player.play() }
        } else { failed = true }
    }
}

private struct EvidenceDisclosure: View {
    let text: String
    @State private var expanded = false

    var body: some View {
        VStack(alignment: .leading) {
            Button { expanded.toggle() } label: {
                Label("Evidence", systemImage: expanded ? "chevron.down" : "chevron.right")
            }
            .buttonStyle(.plain)
            .foregroundStyle(Color.accentColor)
            .accessibilityValue(expanded ? "Expanded" : "Collapsed")
            if expanded {
                Text(verbatim: text).frame(maxWidth: .infinity, alignment: .leading)
            }
        }.font(.callout)
    }
}
