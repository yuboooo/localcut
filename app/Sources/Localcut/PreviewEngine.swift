import AVFoundation
import CoreImage
import CoreImage.CIFilterBuiltins
import AppKit

/// Instant preview: plays the planned cut straight from the original footage — no rendering.
/// One video track and one audio track hold every segment in order (speed, freeze, mute applied); a Core Image
/// handler orients and fits each frame into the canvas (black, blurred or cropped fill); music is laid under it
/// with dialogue ducking. Subtitles, captions and graphics are drawn on top by SwiftUI (see PlayerView).
@MainActor
final class PreviewEngine: ObservableObject {
    let player = AVPlayer()
    @Published var time: Double = 0
    @Published var duration: Double = 0
    @Published var isPlaying = false
    @Published var building = false

    private var assets: [String: AVURLAsset] = [:]
    private var trackInfo: [String: (CGAffineTransform, CGSize)] = [:]
    private var observer: Any?
    private var generation = 0

    init() {
        player.actionAtItemEnd = .pause
        observer = player.addPeriodicTimeObserver(forInterval: CMTime(value: 1, timescale: 30), queue: .main) { [weak self] t in
            Task { @MainActor [weak self] in
                guard let self else { return }
                self.time = t.seconds
                self.isPlaying = self.player.rate != 0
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
    func load(plan: Plan?, canvas: Canvas, seekTo: Double? = nil, autoplay: Bool = false) async {
        generation += 1
        let gen = generation
        guard let plan, !plan.ranges.isEmpty else {
            player.replaceCurrentItem(with: nil); duration = 0; return
        }
        building = true
        trace("engine: building \(plan.ranges.count)")
        defer { if gen == generation { building = false } }
        let keep = seekTo ?? time
        let wasPlaying = autoplay || player.rate != 0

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
            let v = try? await a.loadTracks(withMediaType: .video).first
            let au = r.mute ? nil : (try? await a.loadTracks(withMediaType: .audio).first)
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
        trace("engine: tracks inserted, \(segs.count) segs, \(cursor.seconds)s")
        guard gen == generation else { return }

        // music bed, ducked under speech
        var mixParams: [AVMutableAudioMixInputParameters] = []
        let srcParams = AVMutableAudioMixInputParameters(track: aTrack)
        for (range, vol) in audioVolumes { srcParams.setVolume(min(vol, 4), at: range.start) }
        mixParams.append(srcParams)
        trace("engine: source mix ready; music=\(plan.music?.path ?? "none")")
        if let m = plan.music, FileManager.default.fileExists(atPath: m.path) {
            let ma = asset(m.path)
            trace("engine: loading music tracks")
            if let mt = try? await ma.loadTracks(withMediaType: .audio).first,
               let mTrack = comp.addMutableTrack(withMediaType: .audio, preferredTrackID: kCMPersistentTrackID_Invalid) {
                trace("engine: music track loaded")
                let songLen = ((try? await mt.load(.timeRange))?.duration.seconds).flatMap { $0.isFinite ? $0 : nil } ?? 0
                let total = cursor.seconds
                let s0 = max(0, m.start)
                trace("engine: song length \(songLen)")
                var at = 0.0, loops = 0
                while at < total - 0.01, songLen - s0 > 0.5, loops < 50 {   // loop the song if the film is longer
                    let len = min(songLen - s0, total - at)
                    try? mTrack.insertTimeRange(CMTimeRange(start: CMTime(seconds: s0, preferredTimescale: ts),
                                                            duration: CMTime(seconds: len, preferredTimescale: ts)),
                                                of: mt, at: CMTime(seconds: at, preferredTimescale: ts))
                    at += len; loops += 1
                }
                trace("engine: music inserted x\(loops)")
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
                for (a, b) in merged where b + 0.4 < fadeStart {
                    ramp(bed, duck, a, 0.2)
                    ramp(duck, bed, max(b, a + 0.2), 0.4)
                }
                ramp(bed, 0, fadeStart, endAt - fadeStart)
                mixParams.append(p)
            }
        }

        trace("engine: music done")
        // frame fitting: orientation + canvas fill
        let size = CGSize(width: canvas.width, height: canvas.height)
        let info = trackInfo
        let lookup = segs.map { (start: $0.0.start.seconds, end: $0.0.end.seconds, path: $0.1, fit: $0.2.fit) }
        let handler: @Sendable (AVAsynchronousCIImageFilteringRequest) -> Void = { request in
            let t = request.compositionTime.seconds
            let seg = lookup.first(where: { t >= $0.start - 0.001 && t < $0.end + 0.001 }) ?? lookup.last
            var img = request.sourceImage
            if let seg, let (tf, _) = info[seg.path] {
                img = img.transformed(by: tf)
                img = img.transformed(by: CGAffineTransform(translationX: -img.extent.minX, y: -img.extent.minY))
                img = PreviewEngine.fit(img, into: size, mode: seg.fit)
            }
            request.finish(with: img.cropped(to: CGRect(origin: .zero, size: size)), context: nil)
        }
        guard let made = try? await AVMutableVideoComposition.videoComposition(with: comp, applyingCIFiltersWithHandler: handler) else { return }
        let vc = made.mutableCopy() as! AVMutableVideoComposition
        trace("engine: video composition made")
        vc.renderSize = size
        vc.frameDuration = CMTime(value: 1, timescale: 30)

        let item = AVPlayerItem(asset: comp)
        item.videoComposition = vc
        let mix = AVMutableAudioMix()
        mix.inputParameters = mixParams
        item.audioMix = mix
        item.audioTimePitchAlgorithm = .spectral
        guard gen == generation else { return }
        player.replaceCurrentItem(with: item)
        trace("engine: item set")
        duration = cursor.seconds
        await player.seek(to: CMTime(seconds: min(keep, max(0, duration - 0.05)), preferredTimescale: 600),
                          toleranceBefore: .zero, toleranceAfter: .zero)
        trace("engine: seeked")
        if wasPlaying { player.play() }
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
            let bg = scaled(cover).clampedToExtent()
                .applyingGaussianBlur(sigma: 40)
                .applyingFilter("CIColorControls", parameters: [kCIInputBrightnessKey: -0.15, kCIInputSaturationKey: 0.9])
                .cropped(to: canvas)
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
