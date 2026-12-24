import AVFoundation
import CoreImage
import CoreImage.CIFilterBuiltins
import AppKit
import Observation
import LocalcutEngine

/// Instant preview: plays the film exactly as it will be exported. LocalcutEngine's FilmComposer builds the
/// composition, the Core Image frames (picture, colour LUT, grain, zoom / window, graphics, subtitles) and the
/// sound mix from the backend's film plan; `localcut render` / Export write the same composer's output to a file.
///
/// @Observable so views depend only on what they read: the playhead (`time`) changes 30×/s and is read only by
/// small leaf views; the script list reads `currentSegment`, which changes once per shot.
@Observable @MainActor
final class PreviewEngine {
    @ObservationIgnored let player = AVPlayer()
    var time: Double = 0
    var duration: Double = 0
    var isPlaying = false
    /// playing at 2× while Space is held (shown as a badge on the picture)
    var fast = false
    var building = false
    private(set) var loadError: String?
    @ObservationIgnored private var itemObservation: NSKeyValueObservation?
    /// While a project opens: source files prepared so far / in total.
    var loadDone = 0
    var loadTotal = 0
    private(set) var currentSegment: Int?

    @ObservationIgnored private let composer = FilmComposer()
    /// Length of each source file (s) — trimming can't go past the end of the footage.
    var sourceDurations: [String: Double] { composer.sourceDurations }
    @ObservationIgnored private var generation = 0
    @ObservationIgnored private var timeTask: Task<Void, Never>?
    @ObservationIgnored private var statusObservation: NSKeyValueObservation?
    @ObservationIgnored private var segmentStarts: [(t: Double, end: Double, i: Int)] = []
    /// a cover intro plays before the film's 0:00 (the player's time = film time + lead)
    @ObservationIgnored private var lead: Double = 0

    init() {
        player.actionAtItemEnd = .pause
        statusObservation = player.observe(\.timeControlStatus, options: [.initial, .new]) { [weak self] p, _ in
            let playing = p.timeControlStatus != .paused
            Task { @MainActor [weak self] in self?.isPlaying = playing }
        }
    }

    private func setTime(_ playerTime: Double) {
        let t = max(0, playerTime - lead)
        time = t
        let seg = segmentStarts.first(where: { t >= $0.t && t < $0.end })?.i
        let active = seg ?? segmentStarts.last.flatMap { abs(t - $0.end) < 0.001 ? $0.i : nil }
        if active != currentSegment { currentSegment = active }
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

    /// Never leave a previous revision playable under a new script. Keep the edit
    /// position on failure so a successful retry can return to the same place.
    private func clearItem(error: String?, position: Double) {
        timeTask?.cancel()
        timeTask = nil
        itemObservation = nil
        player.pause()
        player.replaceCurrentItem(with: nil)
        isPlaying = false
        fast = false
        building = false
        loadDone = 0
        loadTotal = 0
        segmentStarts = []
        currentSegment = nil
        duration = 0
        lead = 0
        time = position
        loadError = error
    }

    /// Rebuild for a plan; keeps the playhead where it was (or at `seekTo`).
    func load(plan: Plan?, seekTo: Double? = nil, autoplay: Bool = false) async {
        generation += 1
        let gen = generation
        let keep = seekTo ?? time
        guard let plan, let film = plan.film, !film.ranges.isEmpty else {
            let missing = plan?.ranges.isEmpty == false
            clearItem(error: missing ? "Could not prepare this edit." : nil, position: missing ? keep : 0)
            return
        }
        loadError = nil
        building = true
        let tLoad = Date()
        defer { if gen == generation { building = false } }
        let wasPlaying = autoplay || player.rate != 0
        let built: FilmComposer.Built
        do {
            built = try await composer.build(film) { [weak self] done, total in
                Task { @MainActor [weak self] in
                    guard let self, gen == self.generation else { return }
                    self.loadTotal = done >= total ? 0 : total
                    self.loadDone = done
                }
            }
        } catch {
            guard gen == generation else { return }
            trace("engine: \(error)")
            clearItem(error: String(describing: error), position: keep)
            return
        }
        guard gen == generation else { return }
        let item = AVPlayerItem(asset: built.composition)
        item.videoComposition = built.videoComposition
        item.audioMix = built.audioMix
        item.audioTimePitchAlgorithm = .spectral
        itemObservation = item.observe(\.status, options: [.initial, .new]) { [weak self] item, _ in
            guard item.status == .failed else { return }
            Task { @MainActor [weak self] in
                guard let self, gen == self.generation, self.player.currentItem === item else { return }
                self.clearItem(error: item.error?.localizedDescription ?? "Playback failed.", position: self.time)
            }
        }
        player.replaceCurrentItem(with: item)
        // film ranges are the plan's ranges in the same order
        lead = built.lead
        segmentStarts = built.segments.map { (t: $0.start - lead, end: $0.end - lead,
                                              i: $0.index < plan.ranges.count ? plan.ranges[$0.index].i : $0.index) }
        followTime(of: item)
        duration = built.duration - lead
        loadTotal = 0
        await player.seek(to: CMTime(seconds: playerTime(min(keep, max(0, duration - 0.05))), preferredTimescale: 600),
                          toleranceBefore: .zero, toleranceAfter: .zero)
        guard gen == generation, player.currentItem === item else { return }
        setTime(player.currentTime().seconds)
        trace("engine: loaded \(film.ranges.count) shots in \(Int(Date().timeIntervalSince(tLoad) * 1000)) ms")
        if wasPlaying { player.play() }
    }

    // MARK: transport
    func toggle() {
        guard player.currentItem != nil else { return }
        player.rate == 0 ? player.play() : player.pause()
    }
    /// Hold Space: 2× (starting playback if paused); release: back to 1×, still playing.
    func setFast(_ on: Bool) {
        guard player.currentItem != nil else { return }
        fast = on
        if on { player.rate = 2 } else if player.rate != 0 { player.rate = 1 }
    }
    /// Film time → player time. 0:00 means the very start, so the cover intro (if any) plays from there.
    private func playerTime(_ t: Double) -> Double { t <= 0.0005 ? 0 : t + lead }

    func seek(_ t: Double, play: Bool = false) {
        guard player.currentItem != nil else { return }
        player.seek(to: CMTime(seconds: playerTime(max(0, t)), preferredTimescale: 600), toleranceBefore: .zero, toleranceAfter: .zero)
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
        return try? await gen.image(at: CMTime(seconds: playerTime(t), preferredTimescale: 600)).image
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
