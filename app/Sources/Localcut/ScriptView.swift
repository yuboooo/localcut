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
            List {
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
                        ShotRow(r: r, isCurrent: r.i == current,
                                hints: hints[r.i] ?? [],
                                editable: !store.showingProposal)
                            .id(r.i)
                            .listRowSeparator(.hidden)
                            .listRowInsets(EdgeInsets(top: 4, leading: 8, bottom: 4, trailing: 8))
                    }
                    .onMove { from, to in
                        guard !store.showingProposal else { return }
                        Task { await store.move(from: from, to: to) }
                    }
                } header: {
                    HStack {
                        Text("Script").font(.headline)
                        Spacer()
                        if let total = store.plan?.total { Text(timecode(total)).monospacedDigit().foregroundStyle(.secondary) }
                    }
                }
            }
            .listStyle(.sidebar)
            .onChange(of: current) { _, c in
                if let c, engine.isPlaying { withAnimation(.easeInOut(duration: 0.25)) { proxy.scrollTo(c, anchor: .center) } }
            }
        }
    }
}

struct ShotRow: View {
    @EnvironmentObject var store: Store
    let r: PlanRange
    let isCurrent: Bool
    let hints: [Hint]
    let editable: Bool

    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            Thumb(path: r.thumb)
                .frame(width: 88, height: 50)
                .clipShape(RoundedRectangle(cornerRadius: 6, style: .continuous))
                .overlay(alignment: .bottomTrailing) {
                    Text(String(format: r.dur < 10 ? "%.1fs" : "%.0fs", r.dur))
                        .font(.caption2.weight(.semibold)).monospacedDigit()
                        .padding(.horizontal, 4).padding(.vertical, 1)
                        .background(.black.opacity(0.6), in: Capsule()).foregroundStyle(.white).padding(3)
                }
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 6) {
                    Text(r.label.isEmpty ? r.source : r.label).font(.callout.weight(.medium)).lineLimit(1)
                    if abs(r.speed - 1) > 0.01 { Tag(text: "\(r.speed.formatted())×") }
                    Spacer(minLength: 0)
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
            }
        }
        .padding(8)
        .background(RoundedRectangle(cornerRadius: 10, style: .continuous)
            .fill(isCurrent ? Color.accentColor.opacity(0.16) : Color.clear))
        .contentShape(Rectangle())
        .onTapGesture { store.engine.seek(r.t + 0.01) }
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
                    store.ask("I changed the first-language subtitle of segment #\(segment + 1), line \(line + 1) to “\(zh)”. "
                              + "Update its second-language (English) subtitle to match. Change nothing else.", at: sub.t0)
                } label: { Label("Update English", systemImage: "sparkles").font(.caption) }
                .buttonStyle(.borderless)
                .help("Let localcut rewrite the translation to match")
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
