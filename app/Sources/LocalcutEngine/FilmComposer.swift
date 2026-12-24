import AVFoundation
import CoreImage
import CoreImage.CIFilterBuiltins
import ImageIO
import Foundation

/// Builds the film from a FilmPlan: one AVComposition (every range in order — speed, freeze, mute), a Core Image
/// video composition that draws each frame exactly once for both preview and export (orientation, fit / zoom /
/// window, colour LUT, grain, graphics overlays, subtitles & captions), and the audio mix (gain, edge fades, music
/// bed with ducking, quiet spans, fades). The app plays it; FilmExporter writes it to a file. Same object, same frames.
public final class FilmComposer: @unchecked Sendable {
    public struct Built {
        public let composition: AVMutableComposition
        public let videoComposition: AVVideoComposition
        public let audioMix: AVAudioMix
        /// output start / end of each range (index into plan.ranges)
        public let segments: [(start: Double, end: Double, index: Int)]
        public let duration: Double
        /// the film's own time 0 is at `lead` (a cover intro comes first)
        public let lead: Double
    }

    public static let colorSpace = CGColorSpace(name: CGColorSpace.itur_709)!
    /// BT.709 exactly as CoreVideo decodes / encodes video (its transfer differs from CGColorSpace.itur_709 in the
    /// shadows). The colour LUT works in this space, so a grade's code values match ffmpeg's on the same footage.
    public static let videoColorSpace: CGColorSpace = {
        let att: [String: Any] = [kCVImageBufferColorPrimariesKey as String: kCVImageBufferColorPrimaries_ITU_R_709_2,
                                  kCVImageBufferTransferFunctionKey as String: kCVImageBufferTransferFunction_ITU_R_709_2,
                                  kCVImageBufferYCbCrMatrixKey as String: kCVImageBufferYCbCrMatrix_ITU_R_709_2]
        return CVImageBufferCreateColorSpaceFromAttachments(att as CFDictionary)?.takeRetainedValue() ?? colorSpace
    }()

    private let lock = NSLock()
    private var assets: [String: AVURLAsset] = [:]
    private var tracks: [String: (video: AVAssetTrack?, audio: AVAssetTrack?, transform: CGAffineTransform, size: CGSize)] = [:]
    private var mtimes: [String: Date?] = [:]
    public private(set) var sourceDurations: [String: Double] = [:]
    let images = ImageCache()

    public init() {}

    private func asset(_ path: String) -> AVURLAsset {
        lock.withLock {
            if let a = assets[path] { return a }
            let a = AVURLAsset(url: URL(fileURLWithPath: path), options: [AVURLAssetPreferPreciseDurationAndTimingKey: true])
            assets[path] = a
            return a
        }
    }

    /// Prepare every source (tracks, orientation, duration) in parallel; reopen files rewritten since last time.
    public func prepare(_ paths: [String], progress: (@Sendable (Int, Int) -> Void)? = nil) async {
        let todo: [String] = lock.withLock {
            var todo: [String] = []
            for p in Set(paths) {
                let m = (try? FileManager.default.attributesOfItem(atPath: p))?[.modificationDate] as? Date
                if let old = mtimes[p], old != m { assets[p] = nil; tracks[p] = nil }
                mtimes[p] = m
                if tracks[p] == nil { todo.append(p) }
            }
            return todo
        }
        guard !todo.isEmpty else { return }
        let total = todo.count
        var done = 0
        progress?(0, total)
        await withTaskGroup(of: (String, AVAssetTrack?, AVAssetTrack?, CGAffineTransform, CGSize, Double?).self) { group in
            var it = todo.makeIterator()
            func add() -> Bool {
                guard let path = it.next() else { return false }
                let a = asset(path)
                group.addTask {
                    let v = try? await a.loadTracks(withMediaType: .video).first
                    let au = try? await a.loadTracks(withMediaType: .audio).first
                    let (tf, size) = (try? await v?.load(.preferredTransform, .naturalSize)) ?? (.identity, CGSize(width: 1920, height: 1080))
                    let d = (try? await a.load(.duration))?.seconds
                    return (path, v, au, tf, size, d)
                }
                return true
            }
            for _ in 0..<8 { if !add() { break } }
            for await (path, v, au, tf, size, d) in group {
                lock.withLock {
                    tracks[path] = (v, au, tf, size)
                    if let d, d.isFinite { sourceDurations[path] = d }
                }
                done += 1
                progress?(done, total)
                _ = add()
            }
        }
    }

    public func build(_ plan: FilmPlan, progress: (@Sendable (Int, Int) -> Void)? = nil) async throws -> Built {
        let pictures = plan.ranges.flatMap { [$0] + $0.cutaways }
        await prepare(pictures.compactMap { $0.path }, progress: progress)
        if let m = plan.music?.path { await prepare([m]) }          // a replaced music file is opened again
        let comp = AVMutableComposition()
        guard let vTrack = comp.addMutableTrack(withMediaType: .video, preferredTrackID: kCMPersistentTrackID_Invalid),
              let aTrack = comp.addMutableTrack(withMediaType: .audio, preferredTrackID: kCMPersistentTrackID_Invalid)
        else { throw EngineError.composition("could not create tracks") }
        let ts: CMTimeScale = 60000
        let frame = plan.frameDuration
        let lead = CMTime(seconds: plan.lead, preferredTimescale: ts)
        var cursor = CMTime.zero
        if plan.lead > 0.001 {                                   // the cover intro: nothing from the film yet
            vTrack.insertEmptyTimeRange(CMTimeRange(start: .zero, duration: lead))
            aTrack.insertEmptyTimeRange(CMTimeRange(start: .zero, duration: lead))
            cursor = lead
        }
        var segs: [(range: CMTimeRange, index: Int)] = []
        var inserts: [(time: CMTimeRange, clip: FilmRange)] = []
        var gains: [(CMTimeRange, Float)] = []

        for (i, r) in plan.ranges.enumerated() {
            guard let path = r.path else { continue }
            let info = lock.withLock { tracks[path] }
            guard let v = info?.video else {
                if !r.cutaways.isEmpty { throw EngineError.composition("Missing source in shot \(i + 1)") }
                continue
            }
            // Quantize the span once. Rounding both endpoints separately can leave a tick
            // that every subsequent insert pushes to the end of both tracks.
            let src = CMTimeRange(start: CMTime(seconds: r.start, preferredTimescale: ts),
                                  duration: CMTime(seconds: r.end - r.start, preferredTimescale: ts))
            // the output length the planner decided (whole frames): pin each range to its planned start
            let at = CMTime(seconds: r.t + plan.lead, preferredTimescale: ts)
            if at > cursor { vTrack.insertEmptyTimeRange(CMTimeRange(start: cursor, end: at)); aTrack.insertEmptyTimeRange(CMTimeRange(start: cursor, end: at)) }
            let start = max(at, cursor)
            let outDur = CMTime(seconds: (r.end - r.start) / max(r.speed, 0.01), preferredTimescale: ts)
            do {
                try vTrack.insertTimeRange(src, of: v, at: start)
                if !r.mute, let au = info?.audio { try aTrack.insertTimeRange(src, of: au, at: start) }
                else { aTrack.insertEmptyTimeRange(CMTimeRange(start: start, duration: src.duration)) }
            } catch {
                if !r.cutaways.isEmpty { throw error }
                continue
            }
            if src.duration != outDur {
                comp.scaleTimeRange(CMTimeRange(start: start, duration: src.duration), toDuration: outDur)
            }
            var end = start + outDur
            if r.hold > 0.001 {                                  // freeze the last frame
                let last = CMTimeRange(start: src.end - frame, duration: frame)
                if (try? vTrack.insertTimeRange(last, of: v, at: end)) != nil {
                    let hold = CMTime(seconds: r.hold, preferredTimescale: ts)
                    vTrack.scaleTimeRange(CMTimeRange(start: end, duration: frame), toDuration: hold)
                    aTrack.insertEmptyTimeRange(CMTimeRange(start: end, duration: hold))
                    end = end + hold
                }
            }
            // Replace only the picture after retiming the parent. Equal-length edits leave
            // the audio, its edge ramps, the playhead and all following shots untouched.
            var previous = start
            for clip in r.cutaways {
                guard let path = clip.path, let video = lock.withLock({ tracks[path]?.video }) else {
                    throw EngineError.composition("Missing cutaway video in shot \(i + 1)")
                }
                let at = start + CMTime(seconds: clip.t, preferredTimescale: ts)
                // The parent uses rounded EDL seconds, the insert uses exact frame boundaries.
                // Clip a single conversion tick at the right edge before deriving BOTH ranges.
                let requestedEnd = start + CMTime(seconds: clip.t + (clip.end - clip.start), preferredTimescale: ts)
                let tick = CMTime(value: 1, timescale: ts)
                let until = requestedEnd > end && requestedEnd - end <= tick ? end : requestedEnd
                let duration = until - at
                let target = CMTimeRange(start: at, duration: duration)
                let source = CMTimeRange(start: CMTime(seconds: clip.start, preferredTimescale: ts), duration: duration)
                let available = try await video.load(.timeRange)
                guard at >= previous, duration > .zero, target.end <= end,
                      source.start >= available.start, source.end <= available.end else {
                    throw EngineError.composition("Invalid cutaway in shot \(i + 1): \(path)")
                }
                vTrack.removeTimeRange(target)
                try vTrack.insertTimeRange(source, of: video, at: at)
                inserts.append((target, clip))
                previous = target.end
            }
            segs.append((CMTimeRange(start: start, end: end), i))
            gains.append((CMTimeRange(start: start, end: end), r.mute ? 0 : Float(pow(10, r.gain_db / 20))))
            cursor = end
        }
        guard !segs.isEmpty else { throw EngineError.composition("no playable ranges (missing footage?)") }

        let audioMix = AVMutableAudioMix()
        audioMix.inputParameters = mixParameters(plan, comp: comp, source: aTrack, gains: gains, total: cursor.seconds)
            + (await musicParameters(plan, comp: comp, total: cursor.seconds - plan.lead))

        let vc = try await videoComposition(plan, comp: comp, segs: segs, inserts: inserts)
        return Built(composition: comp, videoComposition: vc, audioMix: audioMix,
                     segments: segs.map { ($0.range.start.seconds, $0.range.end.seconds, $0.index) },
                     duration: cursor.seconds, lead: plan.lead)
    }

    // MARK: sound

    /// Source sound: each range at its gain with 30 ms fades at both edges (no pops at cuts).
    private func mixParameters(_ plan: FilmPlan, comp: AVMutableComposition, source: AVMutableCompositionTrack,
                               gains: [(CMTimeRange, Float)], total: Double) -> [AVMutableAudioMixInputParameters] {
        let p = AVMutableAudioMixInputParameters(track: source)
        let fade = CMTime(seconds: 0.03, preferredTimescale: 60000)
        p.setVolume(0, at: .zero)
        for (range, g) in gains {
            let g = min(g, 16)                       // +24 dB at most (what a cut list may ask for)
            if range.duration > fade + fade {
                p.setVolumeRamp(fromStartVolume: 0, toEndVolume: g, timeRange: CMTimeRange(start: range.start, duration: fade))
                p.setVolume(g, at: range.start + fade)
                p.setVolumeRamp(fromStartVolume: g, toEndVolume: 0, timeRange: CMTimeRange(start: range.end - fade, duration: fade))
            } else {
                p.setVolume(g, at: range.start)
            }
        }
        return [p]
    }

    /// Music bed: from `start` into the song (looped if the film is longer), ducked under speech, held down under
    /// quiet ranges, faded in and out. Ramps never overlap (AVFoundation raises if they do).
    private func musicParameters(_ plan: FilmPlan, comp: AVMutableComposition, total: Double) async -> [AVMutableAudioMixInputParameters] {
        guard let m = plan.music, FileManager.default.fileExists(atPath: m.path) else { return [] }
        let ma = asset(m.path)
        guard let mt = try? await ma.loadTracks(withMediaType: .audio).first,
              let track = comp.addMutableTrack(withMediaType: .audio, preferredTrackID: kCMPersistentTrackID_Invalid)
        else { return [] }
        let ts: CMTimeScale = 60000
        let songLen = ((try? await mt.load(.timeRange))?.duration.seconds).flatMap { $0.isFinite ? $0 : nil } ?? 0
        let s0 = max(0, m.start)
        let lead = plan.lead                       // the music starts with the film, after a cover intro
        if lead > 0.001 { track.insertEmptyTimeRange(CMTimeRange(start: .zero, duration: CMTime(seconds: lead, preferredTimescale: ts))) }
        var at = lead, loops = 0
        while at < lead + total - 0.01, songLen - s0 > 0.5, loops < 50 {
            let len = min(songLen - s0, lead + total - at)
            try? track.insertTimeRange(CMTimeRange(start: CMTime(seconds: s0, preferredTimescale: ts),
                                                   duration: CMTime(seconds: len, preferredTimescale: ts)),
                                       of: mt, at: CMTime(seconds: at, preferredTimescale: ts))
            at += len; loops += 1
        }
        let p = AVMutableAudioMixInputParameters(track: track)
        func lin(_ db: Double) -> Float { Float(pow(10, db / 20)) }
        let bed = lin(m.gain_db), duck = lin(m.duck_db), quiet = lin(m.quiet_db)
        // the level the bed should have at any moment, as merged windows of (start, end, level)
        var windows: [(Double, Double, Float)] = []
        var speech = plan.speech.compactMap { $0.count == 2 ? (max(0, $0[0] - 0.25), $0[1] + 0.35) : nil }.sorted { $0.0 < $1.0 }
        var merged: [(Double, Double)] = []
        for s in speech { if let l = merged.last, s.0 <= l.1 + 0.8 { merged[merged.count - 1].1 = max(l.1, s.1) } else { merged.append(s) } }
        speech = merged
        for s in speech { windows.append((s.0 + lead, s.1 + lead, duck)) }
        for r in plan.ranges where r.quiet {
            let d = (r.end - r.start) / max(r.speed, 0.01) + r.hold
            windows.append((r.t + lead, r.t + d + lead, quiet))
        }
        // [t0, t1] or [t0, t1, dB] (the planner writes the level of each span)
        for q in m.quiet ?? [] where q.count >= 2 { windows.append((q[0] + lead, q[1] + lead, q.count > 2 ? lin(q[2]) : quiet)) }
        windows.sort { $0.0 < $1.0 }
        let endAt = min(m.end_at ?? total, total) + lead
        let fadeOut = max(0.05, m.fade_out), fadeStart = max(0, endAt - fadeOut)
        var cursorT = lead
        var cursorCM = CMTime(seconds: lead, preferredTimescale: ts)              // where the last ramp ended, in whole ticks
        var level: Float = m.fade_in > 0.01 ? 0 : bed
        p.setVolume(level, at: .zero)
        if lead > 0.001 { p.setVolume(level, at: CMTime(seconds: lead, preferredTimescale: ts)) }
        func ramp(to v: Float, at t: Double, over d: Double) {
            guard d > 0.001, t >= cursorT - 0.0001 else { return }
            // in ticks, never before the previous ramp's end: AVPlayer drops the whole track's mix when two ramps
            // overlap even by one tick (rounding seconds separately did that), and the music then plays flat out
            let start = max(CMTime(seconds: t, preferredTimescale: ts), cursorCM)
            let end = max(CMTime(seconds: t + d, preferredTimescale: ts), start + CMTime(value: 1, timescale: ts))
            p.setVolumeRamp(fromStartVolume: level, toEndVolume: v, timeRange: CMTimeRange(start: start, end: end))
            level = v
            cursorT = t + d
            cursorCM = end
        }
        if m.fade_in > 0.01 { ramp(to: bed, at: lead, over: min(m.fade_in, max(0.05, fadeStart - lead))) }
        for (a, b, v) in windows where a + 0.2 < fadeStart {
            let s = max(a, cursorT)
            if s + 0.2 >= fadeStart { break }
            ramp(to: v, at: s, over: 0.2)
            let e = max(b, cursorT)
            if e + 0.4 < fadeStart { ramp(to: bed, at: e, over: 0.4) } else { break }
        }
        ramp(to: 0, at: max(fadeStart, cursorT), over: endAt - max(fadeStart, cursorT))
        return [p]
    }

    // MARK: picture

    private func videoComposition(_ plan: FilmPlan, comp: AVMutableComposition,
                                  segs: [(range: CMTimeRange, index: Int)],
                                  inserts: [(time: CMTimeRange, clip: FilmRange)]) async throws -> AVVideoComposition {
        let size = plan.size
        let info = lock.withLock { tracks }
        struct Seg: Sendable {
            let start: Double, end: Double, rel0: Double
            let transform: CGAffineTransform
            let range: FilmRange
        }
        // Prefer a visible insert over the underlying shot. Keep the original shot's
        // zoom clock running while hidden, and give each insert its own local clock.
        let lookup: [Seg] = inserts.map { s in
            Seg(start: s.time.start.seconds, end: s.time.end.seconds, rel0: s.time.start.seconds,
                transform: s.clip.path.flatMap { info[$0]?.transform } ?? .identity, range: s.clip)
        } + segs.map { s in
            let r = plan.ranges[s.index]
            return Seg(start: s.range.start.seconds, end: s.range.end.seconds, rel0: s.range.start.seconds,
                       transform: r.path.flatMap { info[$0]?.transform } ?? .identity, range: r)
        }
        // decode once: window backdrops and colour LUTs
        var backdrops: [String: CIImage] = [:]
        for w in Set(plan.ranges.compactMap { $0.window?.frame }) { backdrops[w] = images.canvasImage(w, size: size) }
        var luts: [String: CIFilter] = [:]
        for l in Set(lookup.compactMap { $0.range.lut }) { if let f = LUT.filter(path: l) { luts[l] = f } }
        let overlays = plan.overlays, captions = plan.captions, images = self.images
        let lead = plan.lead, intro = plan.intro
        // the cover, whole, on black at the canvas size (fitted like any picture of another shape)
        let coverImage: CIImage? = intro.flatMap { i in
            images.canvasImage(i.cover, size: size, fit: true)
        }
        let bds = backdrops, lutFilters = luts
        let canvas = CGRect(origin: .zero, size: size)

        let handler: @Sendable (AVAsynchronousCIImageFilteringRequest) -> Void = { request in
            let t = request.compositionTime.seconds
            var img = request.sourceImage
            if let seg = lookup.first(where: { t >= $0.start - 0.0005 && t < $0.end - 0.0005 }) ?? lookup.last,
               !img.extent.isEmpty, !img.extent.isInfinite {
                let r = seg.range
                // Track matrices use a downward Y axis. Conjugate by a Y reflection
                // for Core Image. The extent normalization below handles translation.
                let m = seg.transform
                img = img.transformed(by: CGAffineTransform(a: m.a, b: -m.b, c: -m.c, d: m.d, tx: 0, ty: 0))
                img = img.transformed(by: CGAffineTransform(translationX: -img.extent.minX, y: -img.extent.minY))
                if let z = r.zoom, !z.isEmpty {
                    img = Frame.fit(img, into: size, mode: "crop")
                    img = Frame.zoom(img, canvas: size, keys: z, at: t - seg.rel0)
                } else {
                    img = Frame.fit(img, into: size, mode: r.window != nil ? (r.fit ?? "crop") : r.fit)
                }
                img = img.cropped(to: canvas)
                img = Spatial.apply(r.spatial.filter { $0.op != "vignette" }, to: img, canvas: canvas)
                if let l = r.lut, let f = lutFilters[l] { img = LUT.apply(f, to: img) }   // colour: the picture, not the backdrop
                img = Spatial.apply(r.spatial.filter { $0.op == "vignette" }, to: img, canvas: canvas)
                if r.grain > 0.05 { img = Grain.apply(img, strength: r.grain, time: t, canvas: canvas) }
                if let w = r.window, w.rect.count == 4, let bd = bds[w.frame] {
                    let k = size.width / 1920
                    let hole = CGRect(x: w.rect[0] * k, y: size.height - (w.rect[1] + w.rect[3]) * k,
                                      width: w.rect[2] * k, height: w.rect[3] * k)
                    let pic = img.transformed(by: CGAffineTransform(scaleX: hole.width / size.width, y: hole.height / size.height))
                        .transformed(by: CGAffineTransform(translationX: hole.minX, y: hole.minY))
                    img = bd.composited(over: pic.composited(over: CIImage(color: .black).cropped(to: canvas)))
                }
            }
            let ft = t - lead                                     // the film's own time (overlays, captions)
            // graphics overlays — the frame for this exact output frame (no rounding gaps between shots)
            for o in overlays where !o.frames.isEmpty && ft >= o.start - 0.0005 && ft < o.start + o.duration - 0.0005 {
                let k = o.frames.count == 1 ? 0 : min(o.frames.count - 1, max(0, Int(((ft - o.start) * o.fps) + 0.001)))
                if let ov = images.canvasImage(o.frames[k], size: size) { img = ov.composited(over: img) }
            }
            // subtitles and captions LAST (libass images of the same .ass)
            for c in captions where ft >= c.start - 0.0005 && ft < c.end - 0.0005 {
                let rel = ft - c.start
                if let key = c.keys.last(where: { $0.t <= rel + 0.001 }) ?? c.keys.first,
                   let cap = images.canvasImage(key.path, size: size) { img = cap.composited(over: img) }
            }
            // the cover intro on top: fully until `lead`, then dissolving into the film over `fade`
            if let intro, let cv = coverImage, t < lead + intro.fade - 0.0005 {
                if t < lead - 0.0005 {
                    img = cv
                } else {
                    let a = CGFloat(max(0, min(1, 1 - (t - lead) / max(0.01, intro.fade))))
                    let faded = cv.applyingFilter("CIColorMatrix", parameters: ["inputAVector": CIVector(x: 0, y: 0, z: 0, w: a)])
                    img = faded.composited(over: img)
                }
            }
            var out = img.cropped(to: canvas)
            // AVFoundation raises (and the app dies) if the result is empty / infinite — always hand back a frame
            if out.extent.isEmpty || out.extent.isInfinite || out.extent.width < 1 {
                out = CIImage(color: .black).cropped(to: canvas)
            }
            request.finish(with: out, context: nil)
        }
        // (deprecated in the 26 SDK; the replacement can't set a custom render size without a custom compositor)
        let vc = try await AVMutableVideoComposition.videoComposition(with: comp, applyingCIFiltersWithHandler: handler)
        vc.renderSize = size
        vc.sourceTrackIDForFrameTiming = kCMPersistentTrackID_Invalid     // otherwise frameDuration is ignored
        vc.frameDuration = plan.frameDuration
        vc.colorPrimaries = AVVideoColorPrimaries_ITU_R_709_2
        vc.colorTransferFunction = AVVideoTransferFunction_ITU_R_709_2
        vc.colorYCbCrMatrix = AVVideoYCbCrMatrix_ITU_R_709_2
        return vc
    }
}

public enum EngineError: Error, CustomStringConvertible {
    case composition(String), export(String)
    public var description: String {
        switch self { case .composition(let s): return "composition: \(s)"; case .export(let s): return "export: \(s)" }
    }
}

// MARK: frame geometry (shared by preview and export)

public enum Frame {
    /// The cut list's `zoom` at time `t` into the shot: keyframes [t, cx, cy, scale], smoothstep between them,
    /// held before the first and after the last.
    public static func zoomValue(_ keys: [[Double]], at t: Double) -> (cx: Double, cy: Double, s: Double) {
        let k = keys.filter { $0.count >= 4 }.sorted { $0[0] < $1[0] }
        guard let first = k.first, let last = k.last else { return (0.5, 0.5, 1) }
        func v(_ a: [Double]) -> (Double, Double, Double) { (min(1, max(0, a[1])), min(1, max(0, a[2])), max(1, a[3])) }
        if t <= first[0] { return v(first) }
        for (a, b) in zip(k, k.dropFirst()) where t < b[0] {
            let u = (t - a[0]) / max(1e-3, b[0] - a[0]), e = u * u * (3 - 2 * u)
            let (x0, y0, s0) = v(a), (x1, y1, s1) = v(b)
            return (x0 + (x1 - x0) * e, y0 + (y1 - y0) * e, s0 + (s1 - s0) * e)
        }
        return v(last)
    }

    /// Sub-pixel camera move (Core Image transforms are continuous — no stepping).
    public static func zoom(_ img: CIImage, canvas size: CGSize, keys: [[Double]], at t: Double) -> CIImage {
        let z = zoomValue(keys, at: t)
        guard z.s > 1.0001 else { return img }
        let w = size.width / z.s, h = size.height / z.s
        let x0 = min(max(0, z.cx * size.width - w / 2), size.width - w)
        let yTop = min(max(0, z.cy * size.height - h / 2), size.height - h)
        let y0 = size.height - yTop - h                          // Core Image's origin is bottom-left
        return img.transformed(by: CGAffineTransform(translationX: -x0, y: -y0))
                  .transformed(by: CGAffineTransform(scaleX: z.s, y: z.s))
    }

    public static func fit(_ img: CIImage, into size: CGSize, mode: String?) -> CIImage {
        let e = img.extent
        guard e.width > 0, e.height > 0 else { return img }
        let canvas = CGRect(origin: .zero, size: size)
        let sameShape = (e.width >= e.height) == (size.width >= size.height)
        let mode = mode ?? (sameShape ? "fill" : "blur")
        func scaled(_ s: CGFloat) -> CIImage {
            let i = img.transformed(by: CGAffineTransform(scaleX: s, y: s))
            return i.transformed(by: CGAffineTransform(translationX: (size.width - i.extent.width) / 2 - i.extent.minX,
                                                       y: (size.height - i.extent.height) / 2 - i.extent.minY))
        }
        let contain = min(size.width / e.width, size.height / e.height)
        let cover = max(size.width / e.width, size.height / e.height)
        switch mode {
        case "crop", "fill":
            return scaled(cover).cropped(to: canvas)
        case "black":
            return scaled(contain).composited(over: CIImage(color: .black).cropped(to: canvas))
        default:                                                   // blur: blurred, darkened copy behind
            let small = img.transformed(by: CGAffineTransform(scaleX: cover / 8, y: cover / 8))
            let bg = small.clampedToExtent()
                .applyingGaussianBlur(sigma: 5)
                .applyingFilter("CIColorControls", parameters: [kCIInputBrightnessKey: -0.08, kCIInputSaturationKey: 0.8])
                .cropped(to: small.extent)
                .transformed(by: CGAffineTransform(scaleX: 8, y: 8))
            let placed = bg.transformed(by: CGAffineTransform(translationX: (size.width - bg.extent.width) / 2 - bg.extent.minX,
                                                              y: (size.height - bg.extent.height) / 2 - bg.extent.minY))
                .clampedToExtent().cropped(to: canvas)
            return scaled(contain).composited(over: placed)
        }
    }
}

// MARK: colour

enum LUT {
    /// A Hald CLUT PNG (level L: L³×L³ pixels, cube side L²) → CIColorCubeWithColorSpace in video BT.709 (videoColorSpace).
    static func filter(path: String) -> CIFilter? {
        guard let src = CGImageSourceCreateWithURL(URL(fileURLWithPath: path) as CFURL, nil),
              let cg = CGImageSourceCreateImageAtIndex(src, 0, nil) else { return nil }
        let w = cg.width, h = cg.height
        let n = Int(round(pow(Double(w * h), 1.0 / 3.0)))          // cube side
        guard n * n * n == w * h, n >= 2 else { return nil }
        // the PNG's own code values, untouched by colour management (drawing into a context would convert them
        // from the file's assumed profile to the context's)
        guard cg.bitsPerComponent == 8, let data = cg.dataProvider?.data, let base = CFDataGetBytePtr(data) else { return nil }
        let bpp = cg.bitsPerPixel / 8, row = cg.bytesPerRow
        guard bpp >= 3 else { return nil }
        var px = [UInt8](repeating: 0, count: w * h * 4)
        for y in 0..<h { for x in 0..<w {
            let s = y * row + x * bpp, d = (y * w + x) * 4
            px[d] = base[s]; px[d + 1] = base[s + 1]; px[d + 2] = base[s + 2]
        } }
        // raster order of a Hald image = red fastest, then green, then blue — the order CIColorCube wants
        var cube = [Float](repeating: 1, count: n * n * n * 4)
        for i in 0..<(n * n * n) {
            cube[i * 4] = Float(px[i * 4]) / 255
            cube[i * 4 + 1] = Float(px[i * 4 + 1]) / 255
            cube[i * 4 + 2] = Float(px[i * 4 + 2]) / 255
        }
        let f = CIFilter.colorCubeWithColorSpace()
        f.cubeDimension = Float(n)
        f.cubeData = cube.withUnsafeBufferPointer { Data(buffer: $0) }
        f.colorSpace = FilmComposer.videoColorSpace
        return f
    }

    static func apply(_ f: CIFilter, to img: CIImage) -> CIImage {
        guard let f = f.copy() as? CIFilter else { return img }
        f.setValue(img, forKey: kCIInputImageKey)
        return f.outputImage ?? img
    }
}

enum Spatial {
    /// The grade's spatial filters (film.spatial_ops) in Core Image. Sizes are given at 1920 wide.
    static func apply(_ ops: [FilmOp], to input: CIImage, canvas: CGRect) -> CIImage {
        guard !ops.isEmpty else { return input }
        let k = canvas.width / 1920
        var img = input
        for o in ops {
            switch o.op {
            case "denoise":                     // hqdn3d luma_spatial 4 ≈ Core Image's default 0.02
                img = img.clampedToExtent().applyingFilter("CINoiseReduction", parameters: [
                    "inputNoiseLevel": min(0.1, 0.02 * o[0, default: 4] / 4), "inputSharpness": 0.4]).cropped(to: canvas)
            case "sharpen":
                let amount = o[1, default: 1]
                if amount > 0 {
                    img = img.clampedToExtent().applyingFilter("CIUnsharpMask", parameters: [
                        kCIInputRadiusKey: max(0.5, o[0, default: 2.5]) * k, kCIInputIntensityKey: amount]).cropped(to: canvas)
                } else if amount < 0 {
                    img = img.clampedToExtent().applyingGaussianBlur(sigma: Double(max(0.5, o[0, default: 2.5] * k) * -amount / 2)).cropped(to: canvas)
                }
            case "blur":
                img = img.clampedToExtent().applyingGaussianBlur(sigma: o[0, default: 0.5] * k).cropped(to: canvas)
            case "vignette":                    // ffmpeg angle π/5 (default) ≈ a soft corner darkening
                let s = o[0, default: .pi / 5] / (.pi / 5)
                img = img.applyingFilter("CIVignetteEffect", parameters: [
                    kCIInputCenterKey: CIVector(x: canvas.midX, y: canvas.midY),
                    kCIInputRadiusKey: hypot(canvas.width, canvas.height) * 0.5 / max(0.6, s),
                    kCIInputIntensityKey: min(1.5, 0.6 * s),
                    "inputFalloff": 0.6]).cropped(to: canvas)
            default: break
            }
        }
        return img
    }
}

enum Grain {
    /// Film grain like ffmpeg `noise=alls=N:allf=t`: monochrome, changes every frame, ±N/255.
    static func apply(_ img: CIImage, strength: Double, time: Double, canvas: CGRect) -> CIImage {
        let a = CGFloat(strength / 255)
        let shift = CGFloat((time * 997).truncatingRemainder(dividingBy: 4096))
        let noise = CIFilter.randomGenerator().outputImage!
            .transformed(by: CGAffineTransform(translationX: shift, y: shift * 1.37))
            .cropped(to: canvas)
        let mono = noise.applyingFilter("CIColorMatrix", parameters: [
            "inputRVector": CIVector(x: 2 * a, y: 0, z: 0, w: 0),
            "inputGVector": CIVector(x: 2 * a, y: 0, z: 0, w: 0),
            "inputBVector": CIVector(x: 2 * a, y: 0, z: 0, w: 0),
            "inputAVector": CIVector(x: 0, y: 0, z: 0, w: 0),
            "inputBiasVector": CIVector(x: -a, y: -a, z: -a, w: 0)])
        return mono.applyingFilter("CIAdditionCompositing", parameters: [kCIInputBackgroundImageKey: img]).cropped(to: canvas)
    }
}

// MARK: images (overlay frames, captions, backdrops)

final class ImageCache: @unchecked Sendable {
    private let cache = NSCache<NSString, CIImage>()
    init() { cache.totalCostLimit = 1_200_000_000 }

    /// Decoded now (not lazily on every render) and scaled to the canvas.
    /// fit: keep the picture's shape, centred on black (a cover); otherwise stretched to the canvas (overlays,
    /// captions and backdrops are made at the canvas size).
    func canvasImage(_ path: String, size: CGSize, fit: Bool = false) -> CIImage? {
        // the file's date is part of the key: a regenerated frame with the same name is decoded again
        let m = ((try? FileManager.default.attributesOfItem(atPath: path))?[.modificationDate] as? Date)?.timeIntervalSince1970 ?? 0
        let key = "\(path)|\(Int(size.width))|\(m)|\(fit)" as NSString
        if let c = cache.object(forKey: key) { return c }
        guard let src = CGImageSourceCreateWithURL(URL(fileURLWithPath: path) as CFURL, nil),
              let cg = CGImageSourceCreateImageAtIndex(src, 0, [kCGImageSourceShouldCacheImmediately: true] as CFDictionary)
        else { return nil }
        var img = CIImage(cgImage: cg)
        if fit, img.extent.width > 0, img.extent.height > 0 {
            let k = min(size.width / img.extent.width, size.height / img.extent.height)
            let scaled = img.transformed(by: CGAffineTransform(scaleX: k, y: k))
            img = scaled.transformed(by: CGAffineTransform(translationX: (size.width - scaled.extent.width) / 2,
                                                           y: (size.height - scaled.extent.height) / 2))
                .composited(over: CIImage(color: .black).cropped(to: CGRect(origin: .zero, size: size)))
        } else if img.extent.width > 0, abs(img.extent.width - size.width) > 0.5 || abs(img.extent.height - size.height) > 0.5 {
            img = img.transformed(by: CGAffineTransform(scaleX: size.width / img.extent.width, y: size.height / img.extent.height))
        }
        cache.setObject(img, forKey: key, cost: cg.bytesPerRow * cg.height)
        return img
    }
}
