import AVFoundation
import CoreImage
import CoreImage.CIFilterBuiltins
import AppKit
import Observation

/// Instant preview: plays the planned cut straight from the original footage — no rendering.
/// One video track and one audio track hold every segment in order (speed, freeze, mute applied); a Core Image
/// handler orients and fits each frame into the canvas (black, blurred or cropped fill); music is laid under it
/// with dialogue ducking. Subtitles, captions and graphics are drawn on top by SwiftUI (see PlayerView).
///
/// @Observable so views depend only on what they read: the playhead (`time`) changes 30×/s and is read only by
/// small leaf views; the script list reads `currentSegment`, which changes once per shot.
@Observable @MainActor
final class PreviewEngine {
    @ObservationIgnored let player = AVPlayer()
    var time: Double = 0
    var duration: Double = 0
    var isPlaying = false
    var building = false
    /// While a project opens: source files prepared so far / in total.
    var loadDone = 0
    var loadTotal = 0
    private(set) var currentSegment: Int?

    @ObservationIgnored private var assets: [String: AVURLAsset] = [:]
    @ObservationIgnored private var trackInfo: [String: (CGAffineTransform, CGSize)] = [:]
    @ObservationIgnored private var tracks: [String: (video: AVAssetTrack?, audio: AVAssetTrack?)] = [:]
    /// Modification date of each source when it was loaded — a changed file is reopened.
    @ObservationIgnored private var sourceMTimes: [String: Date?] = [:]
    /// Length of each source file (s) — trimming can't go past the end of the footage.
    @ObservationIgnored private(set) var sourceDurations: [String: Double] = [:]
    @ObservationIgnored private var generation = 0
    @ObservationIgnored private var timeTask: Task<Void, Never>?
    @ObservationIgnored private var statusObservation: NSKeyValueObservation?
    @ObservationIgnored private var segmentStarts: [(t: Double, end: Double, i: Int)] = []
    /// One reused Core Image context for every preview frame (Rec. 709 output).
    @ObservationIgnored nonisolated static let ciContext = CIContext(options: [
        .workingColorSpace: CGColorSpace(name: CGColorSpace.itur_709) as Any,
        .outputColorSpace: CGColorSpace(name: CGColorSpace.itur_709) as Any,
    ])

    init() {
        player.actionAtItemEnd = .pause
        statusObservation = player.observe(\.timeControlStatus, options: [.initial, .new]) { [weak self] p, _ in
            let playing = p.timeControlStatus != .paused
            Task { @MainActor [weak self] in self?.isPlaying = playing }
        }
    }

    private func setTime(_ t: Double) {
        time = t
        let seg = segmentStarts.first(where: { t >= $0.t && t < $0.end })?.i
        if seg != currentSegment { currentSegment = seg }
    }

    /// Playhead updates for the current item (restarted whenever the item changes).
    private func followTime(of item: AVPlayerItem) {
        timeTask?.cancel()
        timeTask = Task { @MainActor [weak self] in
            for await t in item.integratedTimeline.periodicTimes(forInterval: CMTime(value: 1, timescale: 30)) {
                guard let self, !Task.isCancelled else { return }
                self.setTime(t.seconds)
            }
        }
    }

    private func asset(_ path: String) -> AVURLAsset {
        if let a = assets[path] { return a }
        let a = AVURLAsset(url: URL(fileURLWithPath: path), options: [AVURLAssetPreferPreciseDurationAndTimingKey: true])
        assets[path] = a
        return a
    }

    /// Rebuild the composition for a plan; keeps the playhead where it was (or at `seekTo`).
    func load(plan: Plan?, canvas: CanvasSize, seekTo: Double? = nil, autoplay: Bool = false) async {
        generation += 1
        let gen = generation
        guard let plan, !plan.ranges.isEmpty else {
            player.replaceCurrentItem(with: nil); duration = 0; return
        }
        building = true
        let tLoad = Date()
        defer { if gen == generation { building = false }; trace("engine: load \(plan.ranges.count) shots in \(Int(Date().timeIntervalSince(tLoad) * 1000)) ms") }
        let keep = seekTo ?? time
        let wasPlaying = autoplay || player.rate != 0

        // a source file rewritten since it was loaded (e.g. still being copied when the project opened) must be
        // reopened, or the preview keeps reading the old, incomplete file and shows black from that shot on
        for path in Set(plan.ranges.compactMap { $0.path }) {
            let m = (try? FileManager.default.attributesOfItem(atPath: path))?[.modificationDate] as? Date
            if let old = sourceMTimes[path], old != m {
                assets[path] = nil; tracks[path] = nil; trackInfo[path] = nil
            }
            sourceMTimes[path] = m
        }

        // prepare every new source in parallel first (tracks, transform, duration) — the slow part on big projects
        let missing = Array(Set(plan.ranges.compactMap { $0.path })).filter { tracks[$0] == nil }
        if !missing.isEmpty {
            loadTotal = missing.count
            loadDone = 0
            let assetsByPath = Dictionary(uniqueKeysWithValues: missing.map { ($0, asset($0)) })
            await withTaskGroup(of: (String, AVAssetTrack?, AVAssetTrack?, CGAffineTransform, CGSize, Double?).self) { group in
                var it = missing.makeIterator()
                func add() -> Bool {
                    guard let path = it.next(), let a = assetsByPath[path] else { return false }
                    group.addTask {
                        let v = try? await a.loadTracks(withMediaType: .video).first
                        let au = try? await a.loadTracks(withMediaType: .audio).first
                        let (tf, size) = (try? await v?.load(.preferredTransform, .naturalSize)) ?? (.identity, CGSize(width: 1920, height: 1080))
                        let d = (try? await a.load(.duration))?.seconds
                        return (path, v, au, tf ?? .identity, size ?? CGSize(width: 1920, height: 1080), d)
                    }
                    return true
                }
                for _ in 0..<8 { if !add() { break } }
                for await (path, v, au, tf, size, d) in group {
                    tracks[path] = (v, au)
                    trackInfo[path] = (tf, size)
                    if let d, d.isFinite { sourceDurations[path] = d }
                    loadDone += 1
                    _ = add()
                }
            }
            loadTotal = 0
        }
        guard gen == generation else { return }

        let comp = AVMutableComposition()
        guard let vTrack = comp.addMutableTrack(withMediaType: .video, preferredTrackID: kCMPersistentTrackID_Invalid),
              let aTrack = comp.addMutableTrack(withMediaType: .audio, preferredTrackID: kCMPersistentTrackID_Invalid)
        else { return }
        let ts: CMTimeScale = 6000
        var cursor = CMTime.zero
        var segs: [(CMTimeRange, String, PlanRange)] = []     // output range, source path, plan entry
        var audioVolumes: [(CMTimeRange, Float)] = []

        for r in plan.ranges {
            guard let path = r.path else { continue }
            let a = asset(path)
            let src = CMTimeRange(start: CMTime(seconds: r.start, preferredTimescale: ts),
                                  end: CMTime(seconds: r.end, preferredTimescale: ts))
            let outDur = CMTime(seconds: (r.end - r.start) / max(r.speed, 0.01), preferredTimescale: ts)
            if tracks[path] == nil {
                tracks[path] = (try? await a.loadTracks(withMediaType: .video).first,
                                try? await a.loadTracks(withMediaType: .audio).first)
                if let d = try? await a.load(.duration), d.seconds.isFinite { sourceDurations[path] = d.seconds }
            }
            let v = tracks[path]?.video
            let au = r.mute ? nil : tracks[path]?.audio
            guard let v else { continue }
            if trackInfo[path] == nil {
                let (tf, size) = (try? await v.load(.preferredTransform, .naturalSize)) ?? (.identity, CGSize(width: 1920, height: 1080))
                trackInfo[path] = (tf, size)
            }
            let at = cursor
            do {
                try vTrack.insertTimeRange(src, of: v, at: at)
                if let au { try aTrack.insertTimeRange(src, of: au, at: at) }
                else { aTrack.insertEmptyTimeRange(CMTimeRange(start: at, duration: src.duration)) }
            } catch { continue }
            if abs(r.speed - 1) > 0.001 {
                comp.scaleTimeRange(CMTimeRange(start: at, duration: src.duration), toDuration: outDur)
            }
            var end = at + outDur
            if r.hold > 0.01 {                                   // freeze the last frame
                let frame = CMTime(value: 1, timescale: 30)
                let last = CMTimeRange(start: src.end - frame, duration: frame)
                if (try? vTrack.insertTimeRange(last, of: v, at: end)) != nil {
                    let hold = CMTime(seconds: r.hold, preferredTimescale: ts)
                    vTrack.scaleTimeRange(CMTimeRange(start: end, duration: frame), toDuration: hold)
                    aTrack.insertEmptyTimeRange(CMTimeRange(start: end, duration: hold))
                    end = end + hold
                }
            }
            let outRange = CMTimeRange(start: at, end: end)
            segs.append((outRange, path, r))
            audioVolumes.append((outRange, Float(pow(10, r.gain_db / 20))))
            cursor = end
        }
        guard gen == generation else { return }

        // music bed, ducked under speech
        var mixParams: [AVMutableAudioMixInputParameters] = []
        let srcParams = AVMutableAudioMixInputParameters(track: aTrack)
        for (range, vol) in audioVolumes { srcParams.setVolume(min(vol, 4), at: range.start) }
        mixParams.append(srcParams)
        if let m = plan.music, FileManager.default.fileExists(atPath: m.path) {
            let ma = asset(m.path)
            if let mt = try? await ma.loadTracks(withMediaType: .audio).first,
               let mTrack = comp.addMutableTrack(withMediaType: .audio, preferredTrackID: kCMPersistentTrackID_Invalid) {
                let songLen = ((try? await mt.load(.timeRange))?.duration.seconds).flatMap { $0.isFinite ? $0 : nil } ?? 0
                let total = cursor.seconds
                let s0 = max(0, m.start)
                var at = 0.0, loops = 0
                while at < total - 0.01, songLen - s0 > 0.5, loops < 50 {   // loop the song if the film is longer
                    let len = min(songLen - s0, total - at)
                    try? mTrack.insertTimeRange(CMTimeRange(start: CMTime(seconds: s0, preferredTimescale: ts),
                                                            duration: CMTime(seconds: len, preferredTimescale: ts)),
                                                of: mt, at: CMTime(seconds: at, preferredTimescale: ts))
                    at += len; loops += 1
                }
                let p = AVMutableAudioMixInputParameters(track: mTrack)
                let bed = Float(pow(10, m.gain_db / 20)), duck = Float(pow(10, m.duck_db / 20))
                p.setVolume(bed, at: .zero)
                // speech spans → merged duck windows → non-overlapping ramps in time order
                // (AVFoundation raises an exception for overlapping ramps)
                var spans: [(Double, Double)] = []
                for (_, _, r) in segs { for sub in r.subs { spans.append((max(0, sub.t0 - 0.25), sub.t1 + 0.35)) } }
                spans.sort { $0.0 < $1.0 }
                var merged: [(Double, Double)] = []
                for sp in spans {
                    if let last = merged.last, sp.0 <= last.1 + 0.8 { merged[merged.count - 1].1 = max(last.1, sp.1) }
                    else { merged.append(sp) }
                }
                let endAt = min(m.end_at ?? total, total)
                let fade = max(0.1, m.fade_out ?? 3)
                let fadeStart = max(0, endAt - fade)
                var cursorT = 0.0
                func ramp(_ a: Float, _ b: Float, _ t: Double, _ d: Double) {
                    guard t >= cursorT, d > 0 else { return }
                    p.setVolumeRamp(fromStartVolume: a, toEndVolume: b,
                                    timeRange: CMTimeRange(start: CMTime(seconds: t, preferredTimescale: ts),
                                                           duration: CMTime(seconds: d, preferredTimescale: ts)))
                    cursorT = t + d
                }
                var ducked = false
                for (a, b) in merged where a + 0.2 < fadeStart {
                    ramp(bed, duck, a, 0.2)
                    if b + 0.4 < fadeStart { ramp(duck, bed, max(b, a + 0.2), 0.4) } else { ducked = true; break }
                }
                ramp(ducked ? duck : bed, 0, max(fadeStart, cursorT), endAt - max(fadeStart, cursorT))
                mixParams.append(p)
            }
        }

        // frame fitting: orientation + canvas fill
        let size = CGSize(width: canvas.width, height: canvas.height)
        let info = trackInfo
        let lookup = segs.map { (start: $0.0.start.seconds, end: $0.0.end.seconds, path: $0.1, fit: $0.2.fit, zoom: $0.2.zoom,
                                 window: $0.2.window) }
        // window frames (backdrop with a hole), decoded once and scaled to the canvas
        var frameImages: [String: CIImage] = [:]
        for w in Set(segs.compactMap { $0.2.window?.frame }) {
            if let i = CIImage(contentsOf: URL(fileURLWithPath: w)), i.extent.width > 0 {
                frameImages[w] = i.transformed(by: CGAffineTransform(scaleX: size.width / i.extent.width,
                                                                     y: size.height / i.extent.height))
            }
        }
        let frames = frameImages
        let handler: @Sendable (AVAsynchronousCIImageFilteringRequest) -> Void = { request in
            let t = request.compositionTime.seconds
            let seg = lookup.first(where: { t >= $0.start - 0.001 && t < $0.end + 0.001 }) ?? lookup.last
            let canvasRect = CGRect(origin: .zero, size: size)
            var img = request.sourceImage
            if let seg, let (tf, _) = info[seg.path], !img.extent.isEmpty, !img.extent.isInfinite {
                img = img.transformed(by: tf)
                img = img.transformed(by: CGAffineTransform(translationX: -img.extent.minX, y: -img.extent.minY))
                if let z = seg.zoom, !z.isEmpty {
                    img = PreviewEngine.fit(img, into: size, mode: "crop")
                    img = PreviewEngine.zoom(img, canvas: size, keys: z, at: t - seg.start)
                } else {
                    img = PreviewEngine.fit(img, into: size, mode: seg.window != nil ? (seg.fit ?? "crop") : seg.fit)
                }
                if let w = seg.window, w.rect.count == 4, let fr = frames[w.frame] {
                    // shrink the picture into the window and lay the backdrop (with its hole) on top
                    let k = size.width / 1920
                    let r = CGRect(x: w.rect[0] * k, y: size.height - (w.rect[1] + w.rect[3]) * k,
                                   width: w.rect[2] * k, height: w.rect[3] * k)
                    let pic = img.cropped(to: canvasRect)
                        .transformed(by: CGAffineTransform(scaleX: r.width / size.width, y: r.height / size.height))
                        .transformed(by: CGAffineTransform(translationX: r.minX, y: r.minY))
                    img = fr.composited(over: pic.composited(over: CIImage(color: .black).cropped(to: canvasRect)))
                }
            }
            var out = img.cropped(to: canvasRect)
            // AVFoundation raises (and the app dies) if the result is empty / infinite — always hand back a frame
            if out.extent.isEmpty || out.extent.isInfinite || out.extent.width < 1 {
                out = CIImage(color: .black).cropped(to: canvasRect)
            }
            request.finish(with: out, context: nil)
        }
        // (deprecated in the 26 SDK; the replacement can't set a custom render size without a custom compositor)
        guard let vc = try? await AVMutableVideoComposition.videoComposition(with: comp, applyingCIFiltersWithHandler: handler) else { return }
        vc.renderSize = size
        vc.sourceTrackIDForFrameTiming = kCMPersistentTrackID_Invalid      // otherwise frameDuration is ignored
        vc.frameDuration = CMTime(value: 1, timescale: 30)
        vc.colorPrimaries = AVVideoColorPrimaries_ITU_R_709_2
        vc.colorTransferFunction = AVVideoTransferFunction_ITU_R_709_2
        vc.colorYCbCrMatrix = AVVideoYCbCrMatrix_ITU_R_709_2

        let item = AVPlayerItem(asset: comp)
        item.videoComposition = vc
        let mix = AVMutableAudioMix()
        mix.inputParameters = mixParams
        item.audioMix = mix
        item.audioTimePitchAlgorithm = .spectral
        guard gen == generation else { return }
        player.replaceCurrentItem(with: item)
        segmentStarts = segs.map { (t: $0.0.start.seconds, end: $0.0.end.seconds, i: $0.2.i) }
        followTime(of: item)
        duration = cursor.seconds
        await player.seek(to: CMTime(seconds: min(keep, max(0, duration - 0.05)), preferredTimescale: 600),
                          toleranceBefore: .zero, toleranceAfter: .zero)
        setTime(player.currentTime().seconds)
        if wasPlaying { player.play() }
    }

    /// The cut list's `zoom` at time `t` into the shot, same easing as the renderer (render.zoom_filter):
    /// keyframes [t, cx, cy, scale], smoothstep between them, held before the first and after the last.
    nonisolated static func zoomValue(_ keys: [[Double]], at t: Double) -> (cx: Double, cy: Double, s: Double) {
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

    nonisolated static func zoom(_ img: CIImage, canvas size: CGSize, keys: [[Double]], at t: Double) -> CIImage {
        let z = zoomValue(keys, at: t)
        guard z.s > 1.0001 else { return img }
        let w = size.width / z.s, h = size.height / z.s
        let x0 = min(max(0, z.cx * size.width - w / 2), size.width - w)
        let yTop = min(max(0, z.cy * size.height - h / 2), size.height - h)
        let y0 = size.height - yTop - h                          // Core Image's origin is bottom-left
        return img.transformed(by: CGAffineTransform(translationX: -x0, y: -y0))
                  .transformed(by: CGAffineTransform(scaleX: z.s, y: z.s))
    }

    nonisolated static func fit(_ img: CIImage, into size: CGSize, mode: String?) -> CIImage {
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
            // blur a 1/8-size copy (cheap), then scale it back up behind the frame
            let small = img.transformed(by: CGAffineTransform(scaleX: cover / 8, y: cover / 8))
            let bg = small.clampedToExtent()
                .applyingGaussianBlur(sigma: 5)
                .applyingFilter("CIColorControls", parameters: [kCIInputBrightnessKey: -0.15, kCIInputSaturationKey: 0.9])
                .cropped(to: small.extent)
                .transformed(by: CGAffineTransform(scaleX: 8, y: 8))
            let placed = bg.transformed(by: CGAffineTransform(translationX: (size.width - bg.extent.width) / 2 - bg.extent.minX,
                                                              y: (size.height - bg.extent.height) / 2 - bg.extent.minY))
                .clampedToExtent().cropped(to: canvas)
            return scaled(contain).composited(over: placed)
            return scaled(contain).composited(over: bg)
        }
    }

    // MARK: transport
    func toggle() { player.rate == 0 ? player.play() : player.pause() }
    func seek(_ t: Double, play: Bool = false) {
        player.seek(to: CMTime(seconds: max(0, t), preferredTimescale: 600), toleranceBefore: .zero, toleranceAfter: .zero)
        if play { player.play() }
    }
    func step(_ d: Double) { seek(time + d) }
    func pause() { player.pause() }

    /// The current frame as the viewer sees it (for drawing on).
    func snapshot(at t: Double) async -> CGImage? {
        guard let item = player.currentItem else { return nil }
        let gen = AVAssetImageGenerator(asset: item.asset)
        gen.videoComposition = item.videoComposition
        gen.requestedTimeToleranceBefore = .zero
        gen.requestedTimeToleranceAfter = .zero
        gen.appliesPreferredTrackTransform = false
        return try? await gen.image(at: CMTime(seconds: t, preferredTimescale: 600)).image
    }
}


/// Exact frames straight from a source file (for the trim view). Latest request wins: a new request for the
/// same file cancels the one in flight, so dragging never queues up stale frames.
actor FrameFetcher {
    static let shared = FrameFetcher()
    private var generators: [String: AVAssetImageGenerator] = [:]
    private var cache: [String: CGImage] = [:]
    private var order: [String] = []

    private func generator(_ path: String) -> AVAssetImageGenerator {
        if let g = generators[path] { return g }
        let g = AVAssetImageGenerator(asset: AVURLAsset(url: URL(fileURLWithPath: path)))
        g.appliesPreferredTrackTransform = true
        g.maximumSize = CGSize(width: 960, height: 960)
        let tol = CMTime(value: 1, timescale: 60)
        g.requestedTimeToleranceBefore = tol
        g.requestedTimeToleranceAfter = tol
        generators[path] = g
        return g
    }

    func frame(_ path: String, at t: Double) async -> CGImage? {
        let key = "\(path)|\(Int((t * 30).rounded()))"
        if let c = cache[key] { return c }
        let g = generator(path)
        g.cancelAllCGImageGeneration()
        guard let img = try? await g.image(at: CMTime(seconds: max(0, t), preferredTimescale: 600)).image else { return nil }
        cache[key] = img
        order.append(key)
        if order.count > 120 { cache.removeValue(forKey: order.removeFirst()) }
        return img
    }
}
