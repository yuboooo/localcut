import AVFoundation
import Foundation
import LocalcutEngine

func trace(_ message: String) {}

@main
enum PreviewReloadTests {
    @MainActor static func main() async throws {
        // A 52-frame insert at 59.94 fps. EDL endpoints have six decimal places.
        let path = CommandLine.arguments[1]
        let duration = 52.0 * 1001 / 60000
        func plan(_ length: Double) throws -> Plan {
            let insert: [String: Any] = ["path": path, "t": 0, "start": 1, "end": 1 + length]
            let shot: [String: Any] = ["path": path, "t": 0, "start": 0, "end": 0.867533,
                                       "cutaways": [insert]]
            let json: [String: Any] = ["canvas": [320, 180], "fps": "60000/1001", "ranges": [shot]]
            let data = try JSONSerialization.data(withJSONObject: json)
            let film = try JSONDecoder().decode(FilmPlan.self, from: data)
            return Plan(ranges: [], music: nil, total: duration, film: film)
        }
        // Each separately rounded pair of endpoints spans an extra tick. A later
        // insertion used to push that tick past the final shot.
        let phone = CommandLine.arguments[2]
        var shots: [[String: Any]] = (0..<14).map { index in
            ["path": path, "t": Double(index) * duration, "start": 0.10001, "end": 0.967543]
        }
        shots.append(["path": phone, "t": 14 * duration, "start": 0, "end": 1])
        let json: [String: Any] = ["canvas": [180, 320], "fps": "60000/1001", "ranges": shots]
        let film = try JSONDecoder().decode(FilmPlan.self, from: JSONSerialization.data(withJSONObject: json))
        let built = try await FilmComposer().build(film)
        let tracks = try await built.composition.loadTracks(withMediaType: .video)
        let segments = try await tracks[0].load(.segments)
        precondition((segments.last as? AVCompositionTrackSegment)?.sourceURL?.path == phone)
        precondition(segments.last?.timeMapping.target.end.seconds == built.duration)

        // The dark left half becomes the top half after clockwise rotation.
        let generator = AVAssetImageGenerator(asset: built.composition)
        generator.videoComposition = built.videoComposition
        let output = try await generator.image(at: CMTime(seconds: built.duration - 0.5, preferredTimescale: 600)).image
        let context = CGContext(data: nil, width: 16, height: 32, bitsPerComponent: 8, bytesPerRow: 16,
                                space: CGColorSpaceCreateDeviceGray(), bitmapInfo: 0)!
        context.draw(output, in: CGRect(x: 0, y: 0, width: 16, height: 32))
        let pixels = context.data!.assumingMemoryBound(to: UInt8.self)
        precondition(pixels[8 * 16 + 8] < 40 && pixels[24 * 16 + 8] > 210)

        let last = PlanRange(i: 1, source: "last", start: 0, end: 1, speed: 1, hold: 0, t: 1,
                             dur: 1, mute: false, gain_db: 0, label: "", type: "", subs: [], heard: "")
        let timeline = Plan(ranges: [last], total: 2)
        precondition(timeline.shot(at: 2.0004)?.i == 1)
        precondition(timeline.shot(at: 0.5) == nil && timeline.shot(at: 2.01) == nil)

        let engine = PreviewEngine()
        await engine.load(plan: try plan(duration))
        precondition(engine.loadError == nil && engine.player.currentItem != nil)
        let originalDuration = engine.duration
        precondition(abs(originalDuration - duration) <= 1.0 / 60000 + 1e-10)

        // Two extra ticks cannot be explained by conversion. Discard the old item.
        await engine.load(plan: try plan(duration + 2.0 / 60000))
        precondition(engine.loadError?.contains("Invalid cutaway") == true)
        precondition(engine.player.currentItem == nil && engine.duration == 0 && !engine.building)
        engine.toggle()
        precondition(engine.player.rate == 0)

        await engine.load(plan: try plan(duration))
        precondition(engine.player.currentItem != nil && engine.loadError == nil)
        precondition(engine.duration == originalDuration)
        await engine.load(plan: nil)
        precondition(engine.player.currentItem == nil && engine.loadError == nil)
    }
}
