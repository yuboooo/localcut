import Foundation
import CoreMedia
import AVFoundation
import AppKit
import LocalcutEngine

/// localcut-engine — renders a film plan with the same engine the app previews with.
///
///   localcut-engine render --plan film.json --out film.mp4 [--codec h264|hevc] [--bitrate MBPS] [--draft]
///   localcut-engine frame  --plan film.json --at SECONDS --out frame.png      (one frame, as the preview shows it)
///
/// Progress is printed as JSON lines on stdout: {"stage": "sources", "done": 3, "total": 10} / {"progress": 0.42}.
/// `localcut render` writes the plan (localcut.film.film_plan) and calls this; so does the Mac app's Export.
setvbuf(stdout, nil, _IOLBF, 0)

func arg(_ name: String) -> String? {
    let a = CommandLine.arguments
    guard let i = a.firstIndex(of: name), i + 1 < a.count else { return nil }
    return a[i + 1]
}
func fail(_ msg: String) -> Never { FileHandle.standardError.write("localcut-engine: \(msg)\n".data(using: .utf8)!); exit(1) }
func emit(_ obj: [String: Any]) {
    if let d = try? JSONSerialization.data(withJSONObject: obj), let s = String(data: d, encoding: .utf8) { print(s) }
}

let cmd = CommandLine.arguments.dropFirst().first ?? ""
guard ["render", "frame"].contains(cmd) else {
    print("usage: localcut-engine render --plan film.json --out film.mp4 [--codec h264|hevc] [--bitrate MBPS] [--draft]\n"
          + "       localcut-engine frame --plan film.json --at SECONDS --out frame.png")
    exit(cmd == "--help" || cmd == "-h" ? 0 : 2)
}
guard let planPath = arg("--plan"), let out = arg("--out") else { fail("--plan and --out are required") }
guard let data = FileManager.default.contents(atPath: planPath) else { fail("can't read \(planPath)") }
let plan: FilmPlan
do { plan = try JSONDecoder().decode(FilmPlan.self, from: data) } catch { fail("bad plan: \(error)") }

let sem = DispatchSemaphore(value: 0)
Task {
    do {
        let composer = FilmComposer()
        let built = try await composer.build(plan) { done, total in emit(["stage": "sources", "done": done, "total": total]) }
        if cmd == "frame" {
            let t = Double(arg("--at") ?? "0") ?? 0
            let gen = AVAssetImageGenerator(asset: built.composition)
            gen.videoComposition = built.videoComposition
            gen.requestedTimeToleranceBefore = .zero; gen.requestedTimeToleranceAfter = .zero
            let img = try await gen.image(at: CMTime(seconds: t, preferredTimescale: 60000)).image
            let rep = NSBitmapImageRep(cgImage: img)
            try rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: out))
        } else {
            let codec = FilmExporter.Codec(rawValue: arg("--codec") ?? "h264") ?? .h264
            var s = FilmExporter.Settings.auto(codec: codec, size: plan.size, draft: CommandLine.arguments.contains("--draft"))
            if let b = arg("--bitrate").flatMap(Double.init), b > 0 { s.bitrate = Int(b * 1_000_000) }
            emit(["stage": "encode", "codec": codec.rawValue, "width": Int(plan.size.width), "height": Int(plan.size.height),
                  "mbps": Double(s.bitrate) / 1_000_000, "duration": built.duration])
            try await FilmExporter.export(built, size: plan.size, frameDuration: plan.frameDuration, settings: s,
                                          to: URL(fileURLWithPath: out),
                                          progress: { p in emit(["progress": (p * 1000).rounded() / 1000]) },
                                          stage: { st in emit(["stage": st]) })
        }
        emit(["done": out])
        sem.signal()
    } catch {
        fail("\(error)")
    }
}
sem.wait()
