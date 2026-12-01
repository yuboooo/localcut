import SwiftUI
import AppKit

/// The film as a script: one block per shot, in order. Drag to reorder, ⌫ to remove, click a line to edit the
/// subtitle (Enter saves), right-click for more.
struct ScriptView: View {
    @EnvironmentObject var store: Store
    let engine: PreviewEngine

    var body: some View {
        let ranges = store.plan?.ranges ?? []
        let current = engine.currentSegment                     // changes once per shot, not every frame
        let hints = store.showingProposal ? [:] : Dictionary(grouping: store.state?.hints ?? [], by: \.segment)
        ScrollViewReader { proxy in
            List(selection: Binding(get: { store.selection }, set: { i in
                store.selection = i
                guard let i, let r = store.plan?.ranges.first(where: { $0.i == i }) else { return }
                if let c = store.change(forShot: i) { store.jump(to: c) } else { store.engine.seek(r.t + 0.01) }
            })) {
                if let problems = store.state?.problems, !problems.isEmpty, !store.showingProposal {
                    DisclosureGroup {
                        ForEach(problems, id: \.self) { p in
                            Text(p).font(.caption).foregroundStyle(.secondary).lineLimit(3)
                        }
                    } label: {
                        Label("\(problems.count) thing\(problems.count == 1 ? "" : "s") to check", systemImage: "exclamationmark.circle")
                            .font(.caption).foregroundStyle(.secondary)
                    }
                }
                Section {
                    ForEach(ranges) { r in
                        // shots Claude removed appear as greyed rows where they used to be
                        ForEach(removed(before: r.i)) { c in RemovedRow(change: c).listRowSeparator(.hidden) }
                        ShotRow(r: r, isCurrent: r.i == current,
                                hints: hints[r.i] ?? [],
                                editable: !store.showingProposal && !store.reviewing,
                                change: store.showBefore ? nil : store.change(forShot: r.i))
                            .id(r.i)
                            .tag(r.i)
                            .listRowSeparator(.hidden)
                    }
                    .onMove { from, to in
                        guard !store.showingProposal, !store.reviewing else { return }
                        Task { await store.move(from: from, to: to) }
                    }
                    ForEach(removed(before: Int.max)) { c in RemovedRow(change: c).listRowSeparator(.hidden) }
                } header: {
                    HStack {
                        Text("Script")
                        Spacer()
                        if let total = store.plan?.total { Text(timecode(total)).monospacedDigit() }
                    }
                }
            }
            .listStyle(.sidebar)
            .onChange(of: store.review?.changes.first?.new_index) { _, i in
                if let i { withAnimation { proxy.scrollTo(i, anchor: .center) } }
            }
            .onChange(of: current) { _, c in
                if let c, engine.isPlaying { withAnimation(.easeInOut(duration: 0.25)) { proxy.scrollTo(c, anchor: .center) } }
            }
        }
    }
}

extension ScriptView {
    /// Removed shots to show just before shot `i` (in the "after" view of a review).
    func removed(before i: Int) -> [Change] {
        guard store.reviewing, !store.showBefore, let changes = store.review?.changes else { return [] }
        return changes.filter { $0.isRemoval && ($0.before_new_index ?? Int.max) == i }
    }
}

struct RemovedRow: View {
    @EnvironmentObject var store: Store
    let change: Change
    var body: some View {
        HStack(spacing: 10) {
            Image(systemName: ChangeStyle.icon("removed")).foregroundStyle(.red)
            VStack(alignment: .leading, spacing: 1) {
                Text(change.label).strikethrough().font(.callout)
                Text(change.detail).font(.caption).foregroundStyle(.secondary)
            }
            Spacer()
            Decision(change: change)
        }
        .padding(.vertical, 4).padding(.leading, 6)
        .overlay(alignment: .leading) { ChangeBar(kind: "removed", dim: !store.rejected.contains(change.id)) }
        .opacity(store.rejected.contains(change.id) ? 1 : 0.6)
        .contentShape(Rectangle())
        .onTapGesture { store.jump(to: change) }
    }
}

/// ✓ keep / ✕ undo for one change.
struct Decision: View {
    @EnvironmentObject var store: Store
    let change: Change
    var body: some View {
        let rejected = store.rejected.contains(change.id), kept = store.kept.contains(change.id)
        HStack(spacing: 6) {
            Button { store.decide(change, keep: true, advance: false) } label: {
                Image(systemName: kept ? "checkmark.circle.fill" : "checkmark.circle")
            }
            .foregroundStyle(kept ? AnyShapeStyle(.green) : AnyShapeStyle(.secondary))
            .help("Keep this change").accessibilityLabel("Keep")
            Button { store.decide(change, keep: false, advance: false) } label: {
                Image(systemName: rejected ? "xmark.circle.fill" : "xmark.circle")
            }
            .foregroundStyle(rejected ? AnyShapeStyle(.red) : AnyShapeStyle(.secondary))
            .help("Undo this change").accessibilityLabel("Undo")
        }
        .buttonStyle(.borderless)
        .font(.title3)
    }
}

/// Thin colored bar at a row's leading edge marking what kind of change it is.
struct ChangeBar: View {
    let kind: String
    var dim = false
    var body: some View {
        Capsule().fill(ChangeStyle.color(kind).opacity(dim ? 0.35 : 1)).frame(width: 3).padding(.vertical, 2)
            .offset(x: -6)
    }
}

/// Fine-tuning a shot's start and end, frame by frame (⇧ = 10 frames).
struct TrimControls: View {
    @EnvironmentObject var store: Store
    let r: PlanRange
    var body: some View {
        HStack(spacing: 10) {
            edge("Start", "in", r.start)
            edge("End", "out", r.end)
        }
        .font(.caption)
    }
    func edge(_ title: String, _ key: String, _ value: Double) -> some View {
        HStack(spacing: 3) {
            Text(title).foregroundStyle(.secondary)
            Button { step(key, -1) } label: { Image(systemName: "chevron.left") }.help("1 frame earlier (⇧: 10)")
            Text(String(format: "%.2f", value)).monospacedDigit().frame(minWidth: 44)
            Button { step(key, 1) } label: { Image(systemName: "chevron.right") }.help("1 frame later (⇧: 10)")
        }
        .buttonStyle(.borderless)
    }
    func step(_ key: String, _ dir: Int) {
        let n = NSEvent.modifierFlags.contains(.shift) ? 10 : 1
        Task { await store.nudge(segment: r.i, edge: key, frames: dir * n) }
    }
}

struct ShotRow: View {
    @EnvironmentObject var store: Store
    let r: PlanRange
    let isCurrent: Bool
    let hints: [Hint]
    let editable: Bool
    var change: Change? = nil

    var body: some View {
        HStack(alignment: .top, spacing: 10) {

            Thumb(path: r.thumb)
                .frame(width: 80, height: 45)
                .clipShape(.rect(cornerRadius: 6))
                .overlay(alignment: .bottomTrailing) {
                    Text(String(format: r.dur < 10 ? "%.1fs" : "%.0fs", r.dur))
                        .font(.caption2.weight(.semibold)).monospacedDigit()
                        .padding(.horizontal, 4).padding(.vertical, 1)
                        .background(.black.opacity(0.6), in: Capsule()).foregroundStyle(.white).padding(3)
                }
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 6) {
                    if isCurrent { Image(systemName: "play.fill").font(.caption2).foregroundStyle(.tint) }
                    Text(r.label.isEmpty ? r.source : r.label).font(.callout.weight(.medium)).lineLimit(1)
                    if abs(r.speed - 1) > 0.01 { Tag(text: "\(r.speed.formatted())×") }
                    Spacer(minLength: 0)
                    if let change { Decision(change: change) }
                }
                if let change {
                    Label(change.detail, systemImage: ChangeStyle.icon(change.kind))
                        .font(.caption.weight(.medium)).foregroundStyle(ChangeStyle.color(change.kind))
                        .opacity(store.rejected.contains(change.id) ? 0.5 : 1)
                }
                if r.subs.isEmpty {
                    Text(r.heard.isEmpty ? "No talking" : "“\(r.heard)”")
                        .font(.caption).foregroundStyle(.secondary).lineLimit(2)
                } else {
                    ForEach(Array(r.subs.enumerated()), id: \.offset) { k, s in
                        SubLine(segment: r.i, line: k, sub: s, editable: editable)
                    }
                }
                ForEach(hints, id: \.self) { h in
                    Label(h.text, systemImage: "ear").font(.caption).foregroundStyle(.orange).lineLimit(3)
                }
                if editable && store.selection == r.i { TrimControls(r: r).padding(.top, 2) }
            }
        }
        .padding(.vertical, 4).padding(.leading, 6)
        .overlay(alignment: .leading) {
            if let change { ChangeBar(kind: change.kind, dim: store.rejected.contains(change.id)) }
        }
        .contentShape(Rectangle())
        .contextMenu {
            Button("Play from here") { store.engine.seek(r.t + 0.01, play: true) }
            if editable {
                Divider()
                Button("Remove this shot", role: .destructive) { Task { await store.delete(r.i) } }
            }
        }
    }
}

struct SubLine: View {
    @EnvironmentObject var store: Store
    let segment: Int
    let line: Int
    let sub: Sub
    let editable: Bool
    @State private var zh = ""
    @State private var en = ""
    @FocusState private var focus: Int?

    var body: some View {
        VStack(alignment: .leading, spacing: 1) {
            if editable {
                TextField("", text: $zh, prompt: Text("Subtitle")).textFieldStyle(.plain).font(.callout)
                    .focused($focus, equals: 2).onSubmit { save(2) }
                TextField("", text: $en, prompt: Text("Translation")).textFieldStyle(.plain).font(.caption).foregroundStyle(.secondary)
                    .focused($focus, equals: 3).onSubmit { save(3) }
            } else {
                Text(sub.zh).font(.callout)
                Text(sub.en).font(.caption).foregroundStyle(.secondary)
            }
        }
        .padding(.leading, 6)
        .overlay(alignment: .leading) { Rectangle().fill(.tertiary).frame(width: 2) }
        .overlay(alignment: .topTrailing) {
            if store.staleTranslation == SubRef(segment: segment, line: line) {
                Button {
                    store.staleTranslation = nil
                    store.engine.seek(sub.t0)
                    store.tellClaude("I changed the first-language subtitle of segment #\(segment + 1), line \(line + 1) to “\(zh)”. "
                                     + "Update its second-language (English) subtitle to match. Change nothing else.")
                } label: { Label("Update English", systemImage: "sparkles").font(.caption) }
                .buttonStyle(.borderless)
                .help("Ask \(store.agentName) to rewrite the translation to match")
            }
        }
        .onAppear { zh = sub.zh; en = sub.en }
        .onChange(of: sub) { _, s in zh = s.zh; en = s.en }
        .onChange(of: focus) { old, new in if let old, old != new { save(old) } }
        .contextMenu {
            Button("Jump here") { store.engine.seek(sub.t0 + 0.01) }
            if editable {
                Button("Remove this sentence", role: .destructive) { Task { await store.removeSentence(segment: segment, line: line) } }
            }
        }
    }

    func save(_ lang: Int) {
        let text = lang == 2 ? zh : en
        let old = lang == 2 ? sub.zh : sub.en
        guard text != old else { return }
        if lang == 2 && !sub.en.isEmpty { store.staleTranslation = SubRef(segment: segment, line: line) }
        Task { await store.editSubtitle(segment: segment, line: line, lang: lang, text: text) }
    }
}

struct Tag: View {
    let text: String
    var body: some View {
        Text(text).font(.caption2.weight(.semibold)).padding(.horizontal, 5).padding(.vertical, 1)
            .background(.quaternary, in: Capsule())
    }
}

struct Thumb: View {
    let path: String?
    @State private var image: CGImage?
    var body: some View {
        Group {
            if let image { Image(decorative: image, scale: 1).resizable().aspectRatio(contentMode: .fill) }
            else { Rectangle().fill(.quaternary) }
        }
        .task(id: path) {
            guard let path else { image = nil; return }
            image = await ImageStore.shared.image(path, maxPixel: 240)
        }
    }
}

/// Decodes images off the main thread (ImageIO thumbnails) and caches them. Views only look results up.
final class ImageStore: @unchecked Sendable {
    static let shared = ImageStore()
    private let cache = NSCache<NSString, CGImage>()
    private let queue = DispatchQueue(label: "localcut.images", qos: .userInitiated, attributes: .concurrent)

    init() { cache.totalCostLimit = 400 * 1024 * 1024 }

    private func key(_ path: String, _ maxPixel: Int) -> NSString { "\(maxPixel)|\(path)" as NSString }

    /// Already decoded? (never decodes — safe to call from a view body)
    func cached(_ path: String, maxPixel: Int) -> CGImage? { cache.object(forKey: key(path, maxPixel)) }

    /// Cached, or decoded right now (overlay frames: long PNG sequences don't all fit in the cache, and a
    /// missing frame would make the graphic flicker or vanish).
    func cachedOrDecode(_ path: String, maxPixel: Int) -> CGImage? {
        if let c = cached(path, maxPixel: maxPixel) { return c }
        guard let img = Self.decode(path, maxPixel: maxPixel) else { return nil }
        cache.setObject(img, forKey: key(path, maxPixel), cost: img.bytesPerRow * img.height)
        return img
    }

    func image(_ path: String, maxPixel: Int) async -> CGImage? {
        if let c = cached(path, maxPixel: maxPixel) { return c }
        return await withCheckedContinuation { cont in
            queue.async {
                let img = Self.decode(path, maxPixel: maxPixel)
                if let img { self.cache.setObject(img, forKey: self.key(path, maxPixel), cost: img.bytesPerRow * img.height) }
                cont.resume(returning: img)
            }
        }
    }

    /// Decode a list ahead of time (e.g. the frames of a graphics overlay).
    func preload(_ paths: [String], maxPixel: Int) {
        for p in paths where cached(p, maxPixel: maxPixel) == nil {
            queue.async {
                if let img = Self.decode(p, maxPixel: maxPixel) {
                    self.cache.setObject(img, forKey: self.key(p, maxPixel), cost: img.bytesPerRow * img.height)
                }
            }
        }
    }

    static func decode(_ path: String, maxPixel: Int) -> CGImage? {
        guard let src = CGImageSourceCreateWithURL(URL(fileURLWithPath: path) as CFURL, nil) else { return nil }
        let opts: [CFString: Any] = [kCGImageSourceCreateThumbnailFromImageAlways: true,
                                     kCGImageSourceThumbnailMaxPixelSize: maxPixel,
                                     kCGImageSourceCreateThumbnailWithTransform: true,
                                     kCGImageSourceShouldCacheImmediately: true]
        return CGImageSourceCreateThumbnailAtIndex(src, 0, opts as CFDictionary)
    }
}
