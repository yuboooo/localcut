import SwiftUI
import AppKit

/// A simple magnetic timeline: subtitles, picture (thumbnails), sound (waveform), music. Shots sit end to end;
/// drag an edge to trim (everything after moves up), drag a shot to reorder, ⌘B splits at the playhead, ⌫ deletes.
/// Every edit goes through the Store, i.e. becomes a cut-list change that can be undone.
struct TimelineView: View {
    @EnvironmentObject var store: Store
    let engine: PreviewEngine
    @Binding var pps: Double                     // pixels per second (zoom)

    @State private var trim: (index: Int, left: Bool, dx: Double)?
    @State private var move: (index: Int, dx: Double)?
    @State private var editingSub: SubEdit?
    @State private var zoomStart: Double?
    @State private var fittedFor: String?
    @State private var fittedTotal = 0.0
    @State private var fittedZoom: Double?
    @State private var viewport: Double = 800

    static let ruler = 22.0, subH = 24.0, videoH = 54.0, audioH = 30.0, musicH = 18.0, gap = 4.0
    static let lead = 12.0                         // left padding before t = 0
    static func height(subtitles: Bool, music: Bool) -> Double {
        let base = ruler + videoH + audioH + gap * 2 + 8
        return base + (subtitles ? subH + gap : 0) + (music ? musicH + gap : 0)
    }

    @State private var scroll = ScrollPosition(edge: .leading)
    @State private var view = VisibleSpan()

    var body: some View {
        let ranges = store.plan?.ranges ?? []
        let total = max(1, store.plan?.total ?? 1)
        let width = Self.lead * 2 + total * pps
        let subtitles = ranges.contains { !$0.subs.isEmpty }
        let music = store.plan?.music != nil
        let height = Self.height(subtitles: subtitles, music: music)
        ScrollView(.horizontal) {
            ZStack(alignment: .topLeading) {
                VStack(alignment: .leading, spacing: Self.gap) {
                    Ruler(total: total, pps: pps) { x in scrub(x, contentWidth: width, total: total) }
                        .frame(width: width, height: Self.ruler)
                    if subtitles {
                        subtitleTrack(ranges).frame(width: width, height: Self.subH, alignment: .topLeading)
                    }
                    videoTrack(ranges).frame(width: width, height: Self.videoH, alignment: .topLeading)
                    audioTrack(ranges).frame(width: width, height: Self.audioH, alignment: .topLeading)
                    if music {
                        musicTrack(total).frame(width: width, height: Self.musicH, alignment: .topLeading)
                    }
                }
                .padding(.top, 4)
                TimelinePlayhead(engine: engine, pps: pps).frame(height: height, alignment: .topLeading)
                PlayheadFollower(engine: engine, pps: pps, contentWidth: width, span: view) { x in
                    withAnimation(.smooth(duration: 0.35)) { scroll.scrollTo(x: x) }
                }
            }
            .frame(width: width, alignment: .leading)
        }
        .scrollPosition($scroll)
        .scrollIndicators(.visible)
        .onScrollGeometryChange(for: CGRect.self) { $0.visibleRect } action: { _, r in view.minX = r.minX; view.width = r.width }
        .onScrollPhaseChange { _, phase in if phase == .interacting || phase == .tracking || phase == .decelerating { view.userScrolledAt = Date() } }
        .gesture(MagnifyGesture()
            .onChanged { v in
                if zoomStart == nil { zoomStart = pps }
                pps = min(200, max(2, (zoomStart ?? pps) * v.magnification))
            }
            .onEnded { _ in zoomStart = nil })
        .frame(height: height)
        .onGeometryChange(for: Double.self) { $0.size.width } action: { viewport = $0; if Debug.followTrace { trace("timeline width \(Int($0)) window \(Int(NSApp.windows.first?.frame.width ?? 0))") }; fitIfNew() }
        .onChange(of: store.plan?.total) { _, _ in fitIfNew() }
        .onChange(of: store.planVersion) { _, _ in trim = nil; move = nil }     // the new layout has landed
        .popover(item: $editingSub) { e in SubEditor(edit: e) { editingSub = nil } }
    }

    /// Fit the whole film to the visible width the first time a project / version is shown.
    // MARK: scrubbing — the playhead follows the pointer; near an edge the timeline scrolls on its own,
    // faster the further out the pointer is (and keeps going while it's held there), like a pro editor.

    func scrub(_ contentX: Double?, contentWidth: Double, total: Double) {
        guard let cx = contentX else {
            view.scrubX = nil
            view.edgeTimer?.invalidate(); view.edgeTimer = nil
            return
        }
        view.scrubX = cx - view.minX
        engine.seek(max(0, min(total, (cx - Self.lead) / pps)))
        guard view.edgeTimer == nil else { return }
        let span = view, engine = engine, pps = pps
        let scroll = $scroll
        view.edgeTimer = Timer.scheduledTimer(withTimeInterval: 1.0 / 60, repeats: true) { _ in
            MainActor.assumeIsolated {
                guard let vx = span.scrubX, span.width > 40 else { return }
                let w = span.width, zone = min(90, w * 0.15)
                let depth = vx > w - zone ? (vx - (w - zone)) / zone : (vx < zone ? -(zone - vx) / zone : 0)
                guard depth != 0 else { return }
                let speed = 22.0 * max(-2, min(2, depth))                     // points per frame
                let maxX = max(0, contentWidth - w)
                let nx = max(0, min(maxX, span.minX + speed))
                guard abs(nx - span.minX) > 0.1 else { return }
                span.minX = nx
                scroll.wrappedValue.scrollTo(x: nx)
                let px = nx + max(0, min(w, vx))                              // the pointer, pinned to the edge
                engine.seek(max(0, min(total, (px - Self.lead) / pps)))
            }
        }
    }

    func fitIfNew() {
        let key = "\(store.editDir ?? "")|\(store.cut)"
        guard let total = store.plan?.total, total > 0, viewport > 100 else { return }
        // refit for a new project / cut, or when the film's length changed a lot (e.g. 5 min → 45 s)
        let fits = (total * pps) / max(1, viewport - Self.lead * 2)
        guard key != fittedFor || fittedZoom == pps || (fittedTotal > 0 && abs(total - fittedTotal) / fittedTotal > 0.25 && (fits < 0.5 || fits > 4)) else { return }
        fittedFor = key
        fittedTotal = total
        let fit = min(80, max(2, (viewport - Self.lead * 2 - 20) / total))
        fittedZoom = fit
        pps = fit
    }

    // MARK: tracks

    func x(_ t: Double) -> Double { Self.lead + t * pps }

    @ViewBuilder func subtitleTrack(_ ranges: [PlanRange]) -> some View {
        ZStack(alignment: .topLeading) {
            ForEach(ranges) { r in
                ForEach(Array(r.subs.enumerated()), id: \.offset) { k, s in
                    let w = max(3, (s.t1 - s.t0) * pps)
                    Text(w < 30 ? "" : (s.zh.isEmpty ? s.en : s.zh))
                        .font(.caption2).lineLimit(1).truncationMode(.tail)
                        .padding(.horizontal, 5)
                        .frame(width: w, height: w < 30 ? 12 : Self.subH, alignment: .leading)
                        .background(Color.orange.opacity(w < 30 ? 0.4 : 0.18), in: .rect(cornerRadius: 3))
                        .frame(height: Self.subH)
                        .contentShape(Rectangle())
                        .accessibilityLabel(s.zh.isEmpty ? s.en : s.zh)
                        .help("\(s.zh)\n\(s.en)\nDouble-click to edit")
                        .onTapGesture(count: 2) { editingSub = SubEdit(segment: r.i, line: k, zh: s.zh, en: s.en) }
                        .onTapGesture { engine.seek(s.t0 + 0.01) }
                        .padding(.leading, x(s.t0))
                }
            }
        }
    }

    @ViewBuilder func videoTrack(_ ranges: [PlanRange]) -> some View {
        ZStack(alignment: .topLeading) {
            ForEach(ranges) { r in
                let (bx, bw) = geometry(r)
                let change = store.reviewing ? store.change(forShot: r.i) : nil
                ClipBlock(r: r, width: bw, selected: store.selection == r.i, change: change,
                          rejected: change.map { store.rejected.contains($0.id) } ?? false)
                    .frame(width: bw, height: Self.videoH)
                    // trim handles live inside the clip's own frame, so they are always exactly on its edges
                    .overlay(alignment: .leading) { if editable { TrimHandle(left: true, selected: store.selection == r.i, active: trim?.index == r.i && trim?.left == true).highPriorityGesture(trimGesture(r, left: true)) } }
                    .overlay(alignment: .trailing) { if editable { TrimHandle(left: false, selected: store.selection == r.i, active: trim?.index == r.i && trim?.left == false).highPriorityGesture(trimGesture(r, left: false)) } }
                    .overlay(alignment: .top) {
                        if let t = trim, t.index == r.i { TrimReadout(r: r, deltaSeconds: trimSeconds(r, left: t.left, dx: t.dx), left: t.left).offset(y: -26) }
                    }
                    .contentShape(Rectangle())
                    .onTapGesture {
                        store.selection = r.i
                        if engine.time < r.t || engine.time >= r.t + r.dur { engine.seek(r.t + 0.01) }
                    }
                    .gesture(moveGesture(r), including: editable ? .all : .none)
                    .contextMenu { clipMenu(r) }
                    .zIndex(move?.index == r.i || trim?.index == r.i ? 2 : (store.selection == r.i ? 1 : 0))
                    .opacity(move?.index == r.i ? 0.85 : 1)
                    .padding(.leading, bx)                       // real layout position (hit-testing matches)
            }
            if let m = move, let r = ranges.first(where: { $0.i == m.index }) {
                let target = dropIndex(r, dx: m.dx, ranges)
                let tx = target < ranges.count ? x(ranges[target].t) : x(store.plan?.total ?? 0)
                Capsule().fill(Color.accentColor).frame(width: 3, height: Self.videoH + 8).padding(.leading, max(0, tx - 1.5)).offset(y: -4)
            }
        }
    }

    @ViewBuilder func audioTrack(_ ranges: [PlanRange]) -> some View {
        ZStack(alignment: .topLeading) {
            ForEach(ranges) { r in
                let (bx, bw) = geometry(r)
                WaveformBlock(r: r, width: bw)
                    .frame(width: bw, height: Self.audioH)
                    .background(Color.teal.opacity(r.mute ? 0.05 : 0.14), in: .rect(cornerRadius: 5))
                    .overlay(alignment: .topLeading) {
                        if r.mute { Image(systemName: "speaker.slash.fill").font(.caption2).foregroundStyle(.secondary).padding(3) }
                    }
                    .padding(.leading, bx)
            }
        }
    }

    @ViewBuilder func musicTrack(_ total: Double) -> some View {
        if let m = store.plan?.music {
            let end = min(total, m.end_at ?? total)
            HStack(spacing: 4) {
                Image(systemName: "music.note")
                Text(URL(fileURLWithPath: m.path).deletingPathExtension().lastPathComponent).lineLimit(1)
            }
            .font(.caption2).foregroundStyle(.secondary)
            .padding(.horizontal, 6)
            .frame(width: max(10, end * pps), height: Self.musicH, alignment: .leading)
            .background(Color.purple.opacity(0.14), in: .rect(cornerRadius: 5))
            .offset(x: Self.lead)
            .frame(maxWidth: .infinity, alignment: .leading)
        } else {
            Color.clear
        }
    }

    var editable: Bool { !store.reviewing && !store.showBefore }

    /// Position and width of a shot, including a live trim preview.
    func geometry(_ r: PlanRange) -> (Double, Double) {
        var bx = x(r.t), bw = max(4, r.dur * pps)
        if let t = trim {
            let d = trimSeconds(byIndex: t.index, left: t.left, dx: t.dx) / max(0.01, speedOf(t.index)) * pps   // clamped, in px
            if t.index == r.i {
                bw = max(4, t.left ? bw - d : bw + d)
            } else if t.index < r.i {
                bx += t.left ? -d : d                          // ripple: later shots follow
            }
        }
        if let m = move, m.index == r.i { bx += m.dx }
        return (bx, bw)
    }

    func speedOf(_ i: Int) -> Double { store.plan?.ranges.first(where: { $0.i == i })?.speed ?? 1 }

    /// Source seconds a trim drag means, clamped: a shot can't shrink below 0.1 s or grow past its footage.
    func trimSeconds(_ r: PlanRange, left: Bool, dx: Double) -> Double {
        let raw = dx / pps * r.speed
        let dur = r.end - r.start
        if left {                                         // drag right = later start (shorter)
            return min(dur - 0.1, max(-r.start, raw))
        }
        let room = engine.sourceDurations[r.path ?? ""].map { max(0, $0 - r.end) } ?? 600
        return min(room, max(-(dur - 0.1), raw))
    }

    func trimSeconds(byIndex i: Int, left: Bool, dx: Double) -> Double {
        guard let r = store.plan?.ranges.first(where: { $0.i == i }) else { return 0 }
        return trimSeconds(r, left: left, dx: dx)
    }

    /// The two frames meeting at the edit point while trimming (like a two-up trim view in an NLE).
    func preview(_ r: PlanRange, left: Bool, delta: Double) -> TrimPreview {
        let ranges = store.plan?.ranges ?? []
        let k = ranges.firstIndex(where: { $0.i == r.i }) ?? 0
        let frame = 1.0 / 30
        let name = { (x: PlanRange) in x.label.isEmpty ? x.source : x.label }
        if left {                                        // new first frame of this shot; last frame of the one before
            let prev = k > 0 ? ranges[k - 1] : nil
            return TrimPreview(leftPath: prev?.path, leftTime: (prev?.end ?? 0) - frame, leftLabel: prev.map { "End of \(name($0))" } ?? "Start of film",
                               rightPath: r.path, rightTime: r.start + delta, rightLabel: "Start of \(name(r))", draggingLeft: false)
        }
        let next = k + 1 < ranges.count ? ranges[k + 1] : nil
        return TrimPreview(leftPath: r.path, leftTime: r.end + delta - frame, leftLabel: "End of \(name(r))",
                           rightPath: next?.path, rightTime: next?.start ?? 0, rightLabel: next.map { "Start of \(name($0))" } ?? "End of film",
                           draggingLeft: true)
    }

    func trimGesture(_ r: PlanRange, left: Bool) -> some Gesture {
        DragGesture(minimumDistance: 0, coordinateSpace: .global)
            .onChanged { v in
                if trim == nil { store.selection = r.i; engine.pause() }
                trim = (r.i, left, v.translation.width)
                store.trimPreview = preview(r, left: left, delta: trimSeconds(r, left: left, dx: v.translation.width))
            }
            .onEnded { v in
                store.trimPreview = nil
                let d = trimSeconds(r, left: left, dx: v.translation.width)
                guard abs(d) >= 0.001 else { trim = nil; return }           // a click on the edge, not a trim
                Task { await store.trim(segment: r.i, edge: left ? "in" : "out", delta: d); trim = nil }
            }
    }

    func moveGesture(_ r: PlanRange) -> some Gesture {
        DragGesture(minimumDistance: 6)
            .onChanged { v in move = (r.i, v.translation.width) }
            .onEnded { v in
                let ranges = store.plan?.ranges ?? []
                let target = dropIndex(r, dx: v.translation.width, ranges)
                let j = target > r.i ? target - 1 : target
                if j == r.i { withAnimation(.smooth(duration: 0.15)) { move = nil }; return }   // dropped in place
                Task { await store.moveShot(r.i, to: j); move = nil }
            }
    }

    /// Where a dragged shot would land: before the first shot whose middle is right of the dragged shot's middle.
    func dropIndex(_ r: PlanRange, dx: Double, _ ranges: [PlanRange]) -> Int {
        let mid = x(r.t) + dx + r.dur * pps / 2
        return ranges.firstIndex(where: { $0.i != r.i && x($0.t) + $0.dur * pps / 2 > mid }) ?? ranges.count
    }

    @ViewBuilder func clipMenu(_ r: PlanRange) -> some View {
        if store.reviewing, let c = store.change(forShot: r.i) {
            Button(store.rejected.contains(c.id) ? "Keep This Change" : "Undo This Change") { store.toggleReject(c) }
            Divider()
        }
        Button("Play From Here") { engine.seek(r.t + 0.01, play: true) }
        if editable {
            Button("Split at Playhead") { Task { await store.splitAtPlayhead() } }.keyboardShortcut("b")
            Divider()
            ClipProperties(r: r)
            Divider()
            Button("Delete", role: .destructive) { Task { await store.delete(r.i) } }
        }
    }
}

/// Speed / sound / framing for a shot — used in the clip's context menu and the selection bar.
struct ClipProperties: View {
    @EnvironmentObject var store: Store
    let r: PlanRange
    var body: some View {
        Menu("Speed") {
            ForEach([0.5, 1.0, 1.5, 2.0, 4.0, 8.0], id: \.self) { v in
                Button { Task { await store.setProperty(segment: r.i, "speed", v == 1 ? nil : .number(v)) } } label: {
                    Text(verbatim: "\(v.formatted())×" + (abs(r.speed - v) < 0.01 ? "  ✓" : ""))
                }
            }
        }
        Menu("Sound") {
            Button(r.mute ? "Unmute" : "Mute") { Task { await store.setProperty(segment: r.i, "mute", r.mute ? nil : .bool(true)) } }
            Divider()
            ForEach([-12.0, -6.0, 0.0, 6.0, 12.0], id: \.self) { db in
                Button { Task { await store.setProperty(segment: r.i, "gain_db", db == 0 ? nil : .number(db)) } } label: {
                    Text(verbatim: (db == 0 ? "Original volume" : "\(db > 0 ? "+" : "")\(Int(db)) dB") + (abs(r.gain_db - db) < 0.1 ? "  ✓" : ""))
                }
            }
        }
        Menu("Framing") {
            ForEach([("Fill", "crop"), ("Blurred background", "blur"), ("Black bars", "black")], id: \.1) { name, key in
                Button { Task { await store.setProperty(segment: r.i, "fit", .string(key)) } } label: {
                    Text(verbatim: name + (r.fit == key ? "  ✓" : ""))
                }
            }
            Button("Automatic") { Task { await store.setProperty(segment: r.i, "fit", nil) } }
        }
    }
}

struct ClipBlock: View {
    let r: PlanRange
    let width: Double
    let selected: Bool
    let change: Change?
    let rejected: Bool

    var body: some View {
        ZStack(alignment: .topLeading) {
            Filmstrip(r: r, width: width)
            if width >= 54 || change != nil {
                LinearGradient(colors: [.black.opacity(0.55), .clear], startPoint: .top, endPoint: .center)
                HStack(spacing: 4) {
                    if let change { Image(systemName: ChangeStyle.icon(change.kind)) }
                    Text(r.label.isEmpty ? r.source : r.label).lineLimit(1)
                    if abs(r.speed - 1) > 0.01 { Text("\(r.speed.formatted())×").fontWeight(.bold) }
                }
                .font(.caption2.weight(.medium)).foregroundStyle(.white)
                .padding(.horizontal, 5).padding(.top, 3)
                .frame(width: width, alignment: .leading)
                .clipped()
            }
        }
        .frame(width: width, height: TimelineView.videoH, alignment: .leading)
        .clipShape(.rect(cornerRadius: min(5, width / 5)))
        .overlay(RoundedRectangle(cornerRadius: min(5, width / 5))
            .strokeBorder(borderColor, style: StrokeStyle(lineWidth: selected || change != nil ? 2 : 1, dash: rejected ? [4, 3] : [])))
        .contentShape(Rectangle())
        .help(r.label.isEmpty ? r.source : r.label)
        .accessibilityLabel(r.label.isEmpty ? r.source : r.label)
    }

    var borderColor: Color {
        if let change { return ChangeStyle.color(change.kind).opacity(rejected ? 0.5 : 1) }
        return selected ? .accentColor : .black.opacity(0.25)
    }
}

/// Frames at a fixed aspect ratio, one per tile, each from its own moment of the shot — a longer shot shows more
/// frames instead of a stretched picture. Frames come from shot detection (already on disk).
struct Filmstrip: View {
    let r: PlanRange
    let width: Double
    var body: some View {
        let tileW = TimelineView.videoH * 16 / 9
        let n = max(1, min(60, Int((width / tileW).rounded(.up))))
        HStack(spacing: 0) {
            ForEach(0..<n, id: \.self) { k in
                let t = r.start + (Double(k) + 0.5) * tileW / max(1, width) * (r.end - r.start)
                Thumb(path: nearest(min(r.end, t)))
                    .frame(width: tileW, height: TimelineView.videoH)
                    .clipped()
            }
        }
        .frame(width: width, alignment: .leading)
        .clipped()
    }

    func nearest(_ t: Double) -> String? {
        guard let fs = r.frames, !fs.isEmpty else { return r.thumb }
        return fs.min(by: { abs($0.t - t) < abs($1.t - t) })?.path
    }
}

struct Ruler: View {
    let total: Double
    let pps: Double
    /// The pointer's x in timeline content coordinates while scrubbing; nil when the drag ends.
    let seek: (Double?) -> Void
    var body: some View {
        let step = [1.0, 2, 5, 10, 15, 30, 60, 120].first(where: { $0 * pps >= 70 }) ?? 300
        Canvas { ctx, size in
            var t = 0.0
            while t <= total + 0.01 {
                let x = TimelineView.lead + t * pps
                ctx.fill(Path(CGRect(x: x, y: size.height - 7, width: 1, height: 7)), with: .color(.secondary.opacity(0.6)))
                let atEnd = x + 40 > size.width
                ctx.draw(Text(timecode(t)).font(.caption2).foregroundStyle(.secondary),
                         at: CGPoint(x: x + (atEnd ? -3 : 3), y: 7), anchor: atEnd ? .trailing : .leading)
                let minor = step / 5
                for k in 1..<5 {
                    let mx = x + Double(k) * minor * pps
                    ctx.fill(Path(CGRect(x: mx, y: size.height - 3, width: 1, height: 3)), with: .color(.secondary.opacity(0.35)))
                }
                t += step
            }
        }
        .contentShape(Rectangle())
        .gesture(DragGesture(minimumDistance: 0)
            .onChanged { v in seek(v.location.x) }
            .onEnded { _ in seek(nil) })
    }
}

/// The playhead line — a leaf view so the timeline itself doesn't redraw 30×/s.
struct TimelinePlayhead: View {
    let engine: PreviewEngine
    let pps: Double
    var body: some View {
        VStack(spacing: 0) {
            Image(systemName: "arrowtriangle.down.fill").font(.system(size: 9)).foregroundStyle(.red)
            Rectangle().fill(.red).frame(width: 1.5)
        }
        .offset(x: TimelineView.lead + engine.time * pps - 4.5)
        .allowsHitTesting(false)
    }
}

/// What part of the timeline is on screen. A plain reference (not observed): scrolling must not redraw the timeline.
final class VisibleSpan {
    var minX = 0.0, width = 0.0
    var userScrolledAt = Date.distantPast
    var scrubX: Double?            // pointer x within the visible part, while scrubbing
    var edgeTimer: Timer?
}

/// Keeps the playhead on screen — while scrubbing past an edge, after a jump, and while playing (paging ahead) —
/// except for 3 s after the user scrolls the timeline themselves. A leaf view: only it sees the 30×/s time.
struct PlayheadFollower: View {
    let engine: PreviewEngine
    let pps: Double
    let contentWidth: Double
    let span: VisibleSpan
    let scrollTo: (Double) -> Void

    var body: some View {
        Color.clear.frame(width: 0, height: 0)
            .allowsHitTesting(false)
            .onChange(of: engine.time) { _, t in follow(t) }
    }

    func follow(_ t: Double) {
        let w = span.width
        guard w > 40 else { return }
        let x = TimelineView.lead + t * pps
        let left = span.minX, right = span.minX + w
        let margin = min(60, w * 0.1)
        let maxX = max(0, contentWidth - w)
        if Debug.followTrace { trace("follow t=\(String(format: "%.1f", t)) x=\(Int(x)) view=\(Int(left))..\(Int(right)) content=\(Int(contentWidth))") }
        if engine.isPlaying {
            guard Date().timeIntervalSince(span.userScrolledAt) > 3, x > right - margin || x < left else { return }
            scrollTo(min(maxX, max(0, x - w * 0.2)))                       // page: playhead near the left again
        } else if span.scrubX == nil, x > right || x < left {
            scrollTo(min(maxX, max(0, x - w / 3)))                         // a jump off screen (script, keys): glide there
        }
    }
}

struct WaveformBlock: View {
    @EnvironmentObject var store: Store
    let r: PlanRange
    let width: Double
    @State private var peaks: Waveform?

    var body: some View {
        Canvas { ctx, size in
            guard let w = peaks, !w.peaks.isEmpty, size.width > 2 else { return }
            let mid = size.height / 2
            let cols = Int(size.width / 2)
            var path = Path()
            for c in 0..<max(1, cols) {
                let srcT = r.start + (Double(c) / Double(max(1, cols))) * (r.end - r.start)
                let k = min(w.peaks.count - 1, max(0, Int(srcT * w.rate)))
                let h = Double(w.peaks[k]) / 255 * (size.height / 2 - 2) * (r.mute ? 0.25 : 1)
                path.addRect(CGRect(x: Double(c) * 2, y: mid - h, width: 1.2, height: max(0.5, h * 2)))
            }
            ctx.fill(path, with: .color(.teal.opacity(0.8)))
        }
        .task(id: r.path) {
            guard let p = r.path else { return }
            peaks = await WaveformStore.shared.waveform(for: p, editDir: store.editDir)
        }
    }
}

struct Waveform: Decodable { let rate: Double; let peaks: [UInt8] }

/// Loads (and asks the back end to compute, once) the audio peaks of each source.
actor WaveformStore {
    static let shared = WaveformStore()
    private var cache: [String: Waveform] = [:]
    private var inFlight: [String: Task<Waveform?, Never>] = [:]

    func waveform(for source: String, editDir: String?) async -> Waveform? {
        if let w = cache[source] { return w }
        if let t = inFlight[source] { return await t.value }
        let t = Task<Waveform?, Never> {
            guard let data = try? await BackendServer.shared.call("waveform", ["edit_dir": .string(editDir ?? ""), "source": .string(source)]),
                  let reply = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
                  let path = reply["path"] as? String,
                  let json = FileManager.default.contents(atPath: path) else { return nil }
            return try? JSONDecoder().decode(Waveform.self, from: json)
        }
        inFlight[source] = t
        let w = await t.value
        inFlight[source] = nil
        if let w { cache[source] = w }
        return w
    }
}

struct SubEdit: Identifiable { let segment: Int; let line: Int; var zh: String; var en: String; var id: String { "\(segment)-\(line)" } }

struct SubEditor: View {
    @EnvironmentObject var store: Store
    @State var edit: SubEdit
    let done: () -> Void
    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Subtitle").font(.headline)
            TextField("Subtitle", text: $edit.zh).textFieldStyle(.roundedBorder)
            TextField("Translation", text: $edit.en).textFieldStyle(.roundedBorder)
            HStack {
                Spacer()
                Button("Cancel", action: done)
                Button("Save") {
                    let e = edit
                    Task {
                        await store.editSubtitle(segment: e.segment, line: e.line, lang: 2, text: e.zh)
                        await store.editSubtitle(segment: e.segment, line: e.line, lang: 3, text: e.en)
                    }
                    done()
                }
                .keyboardShortcut(.defaultAction)
            }
        }
        .padding(14)
        .frame(width: 360)
    }
}

/// Transport + zoom + the selected shot's quick settings, one quiet row above the timeline.
struct TransportBar: View {
    @EnvironmentObject var store: Store
    let engine: PreviewEngine
    @Binding var pps: Double

    @State private var compact = false
    @State private var showZoom = false

    var zoom: some View {
        HStack(spacing: 6) {
            Image(systemName: "minus.magnifyingglass")
            Slider(value: Binding(get: { log(pps) }, set: { pps = exp($0) }), in: log(2)...log(200))
                .frame(width: 100).accessibilityLabel("Timeline zoom")
            Image(systemName: "plus.magnifyingglass")
        }.font(.caption).foregroundStyle(.secondary).help("Zoom (⌘+ / ⌘−, or pinch)")
    }

    var body: some View {
        HStack(spacing: compact ? 9 : 14) {
            Button { engine.step(-2) } label: { Image(systemName: "gobackward") }
                .help("Back 2 seconds (J / ⌘←)").accessibilityLabel("Back 2 seconds")
            Button { engine.toggle() } label: { PlayPauseIcon(engine: engine) }
                .help("Play / Pause (Space · hold Space for 2×)").accessibilityLabel("Play or pause")
            Button { engine.step(2) } label: { Image(systemName: "goforward") }
                .help("Forward 2 seconds (L / ⌘→)").accessibilityLabel("Forward 2 seconds")
            TimecodeLabel(engine: engine, total: store.plan?.total ?? 0).fixedSize()
            Spacer(minLength: 0)
            if let i = store.selection, let r = store.plan?.ranges.first(where: { $0.i == i }), !store.reviewing {
                Menu {
                    Text(r.label.isEmpty ? r.source : r.label)
                    ClipProperties(r: r)
                    Divider()
                    Button("Delete Shot", role: .destructive) { Task { await store.delete(r.i) } }
                } label: {
                    Label("Shot \(i + 1)", systemImage: "slider.horizontal.3")
                        .labelStyle(.titleAndIcon).font(.callout)
                }.menuStyle(.borderlessButton).fixedSize().help("Speed, sound, framing and delete")
            }
            Button { Task { await store.splitAtPlayhead() } } label: { Image(systemName: "scissors") }
                .help("Split at playhead (⌘B)").accessibilityLabel("Split at playhead").disabled(store.reviewing)
            if compact {
                Button { showZoom.toggle() } label: { Image(systemName: "magnifyingglass") }
                    .help("Timeline zoom").accessibilityLabel("Timeline zoom")
                    .popover(isPresented: $showZoom) { zoom.padding() }
            } else { zoom }
        }
        .font(.title3).buttonStyle(.borderless).padding(.horizontal, 4)
        .onGeometryChange(for: Bool.self) { $0.size.width < 550 } action: { compact = $0 }
    }
}

struct PlayPauseIcon: View {
    let engine: PreviewEngine
    var body: some View { Image(systemName: engine.isPlaying ? "pause.fill" : "play.fill").frame(width: 20) }
}

struct TimecodeLabel: View {
    let engine: PreviewEngine
    let total: Double
    var body: some View {
        let t = engine.time
        Text(String(format: "%d:%04.1f", Int(t) / 60, t.truncatingRemainder(dividingBy: 60)) + "  /  " + timecode(total))
            .font(.callout.monospacedDigit()).foregroundStyle(.secondary)
    }
}

/// The grab area on a clip edge: a yellow bracket when hovered, selected or dragging; resize cursor.
struct TrimHandle: View {
    let left: Bool
    let selected: Bool
    let active: Bool
    @State private var hover = false
    var body: some View {
        let shown = hover || selected || active
        ZStack(alignment: left ? .leading : .trailing) {
            Color.clear.frame(width: 12)                                     // generous hit area
            UnevenRoundedRectangle(topLeadingRadius: left ? 6 : 0, bottomLeadingRadius: left ? 6 : 0,
                                   bottomTrailingRadius: left ? 0 : 6, topTrailingRadius: left ? 0 : 6)
                .fill(Color.yellow)
                .frame(width: active || hover ? 6 : 4)
                .overlay(Capsule().fill(.black.opacity(0.55)).frame(width: 1.5, height: 14))
                .opacity(shown ? 1 : 0)
        }
        .frame(maxHeight: .infinity)
        .contentShape(Rectangle())
        .onHover { hover = $0 }
        .pointerStyle(.frameResize(position: left ? .leading : .trailing))
        .help(left ? "Drag to change where this shot starts" : "Drag to change where this shot ends")
        .animation(.easeOut(duration: 0.12), value: shown)
    }
}

/// Shown above a clip while trimming: its new length and how much changed.
struct TrimReadout: View {
    let r: PlanRange
    let deltaSeconds: Double            // source seconds (+ = later in the source)
    let left: Bool
    var body: some View {
        let outDelta = (left ? -deltaSeconds : deltaSeconds) / max(0.01, r.speed)
        let newDur = max(0.1, r.dur + outDelta)
        Text(String(format: "%.1f s  (%@%.1f)", newDur, outDelta >= 0 ? "+" : "−", abs(outDelta)))
            .font(.caption.monospacedDigit().weight(.semibold))
            .padding(.horizontal, 8).padding(.vertical, 3)
            .background(.yellow, in: Capsule())
            .foregroundStyle(.black)
            .fixedSize()
    }
}
