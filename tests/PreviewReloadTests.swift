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
