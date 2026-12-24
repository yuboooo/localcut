import Foundation
import CoreMedia
import CoreGraphics

/// The film as the engine renders it — produced by `localcut.film.film_plan` (Python) and used, unchanged, by the
/// app's preview and by every export. Times are seconds on the output timeline unless noted.
public struct FilmPlan: Decodable, Sendable, Equatable {
    public var canvas: [Int]
    public var fps: String
    public var total: Double
    public var ranges: [FilmRange]
    public var overlays: [FilmOverlay]
    public var captions: [FilmCaption]
    public var music: FilmMusic?
    public var speech: [[Double]]
    /// open the film on the cover: `lead` s of cover, then a `fade` s dissolve into the film (which starts at `lead`)
    public var intro: FilmIntro?
    /// seconds before the film's own first frame (0 without an intro)
    public var lead: Double { intro?.lead ?? 0 }

    public var size: CGSize { CGSize(width: canvas.count > 0 ? canvas[0] : 1920, height: canvas.count > 1 ? canvas[1] : 1080) }

    /// "30000/1001" → 1001/30000 s per frame.
    public var frameDuration: CMTime {
        let p = fps.split(separator: "/").compactMap { Double($0) }
        if p.count == 2, p[0] > 0, p[1] > 0, p[0] == p[0].rounded(), p[1] == p[1].rounded() {
            return CMTime(value: CMTimeValue(p[1]), timescale: CMTimeScale(p[0]))
        }
        let f = Double(fps) ?? 30
        return CMTime(value: 1000, timescale: CMTimeScale((f * 1000).rounded()))
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: K.self)
        canvas = try c.decode([Int].self, forKey: .canvas)
        fps = (try? c.decode(String.self, forKey: .fps)) ?? "30000/1001"
        total = (try? c.decode(Double.self, forKey: .total)) ?? 0
        ranges = try c.decode([FilmRange].self, forKey: .ranges)
        overlays = (try? c.decode([FilmOverlay].self, forKey: .overlays)) ?? []
        captions = (try? c.decode([FilmCaption].self, forKey: .captions)) ?? []
        music = try? c.decode(FilmMusic.self, forKey: .music)
        speech = (try? c.decode([[Double]].self, forKey: .speech)) ?? []
        intro = try? c.decodeIfPresent(FilmIntro.self, forKey: .intro)
    }
    enum K: String, CodingKey { case canvas, fps, total, ranges, overlays, captions, music, speech, intro }
}

public struct FilmRange: Decodable, Sendable, Equatable {
    /// Picture-only inserts. Each t is local to this shot, in output seconds.
    public var cutaways: [FilmRange]
    public var path: String?
    /// source seconds
    public var start: Double
    public var end: Double
    public var speed: Double
    /// freeze the last frame for this long (s)
    public var hold: Double
    /// where this range starts on the output timeline
    public var t: Double
    public var fit: String?
    public var zoom: [[Double]]?
    public var window: FilmWindow?
    public var mute: Bool
    public var gain_db: Double
    /// hold the music bed down (quiet_db) under this range
    public var quiet: Bool
    /// Hald CLUT PNG of the grade's per-pixel part
    public var lut: String?
    /// film grain strength (ffmpeg `noise` units, 0–100)
    public var grain: Double
    /// the grade's spatial filters, in order: ["denoise", strength] · ["sharpen", radius, amount] · ["blur", sigma] ·
    /// ["vignette", angle] (pixel sizes at 1920 wide)
    public var spatial: [FilmOp]

    enum K: String, CodingKey { case cutaways, path, start, end, speed, hold, t, fit, zoom, window, mute, gain_db, quiet, lut, grain, spatial }
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: K.self)
        cutaways = try c.decodeIfPresent([FilmRange].self, forKey: .cutaways) ?? []
        path = try c.decodeIfPresent(String.self, forKey: .path)
        start = try c.decode(Double.self, forKey: .start); end = try c.decode(Double.self, forKey: .end)
        speed = try c.decodeIfPresent(Double.self, forKey: .speed) ?? 1
        hold = try c.decodeIfPresent(Double.self, forKey: .hold) ?? 0
        t = try c.decode(Double.self, forKey: .t)
        fit = try c.decodeIfPresent(String.self, forKey: .fit)
        zoom = try c.decodeIfPresent([[Double]].self, forKey: .zoom)
        window = try c.decodeIfPresent(FilmWindow.self, forKey: .window)
        mute = try c.decodeIfPresent(Bool.self, forKey: .mute) ?? false
        gain_db = try c.decodeIfPresent(Double.self, forKey: .gain_db) ?? 0
        quiet = try c.decodeIfPresent(Bool.self, forKey: .quiet) ?? false
        lut = try c.decodeIfPresent(String.self, forKey: .lut)
        grain = try c.decodeIfPresent(Double.self, forKey: .grain) ?? 0
        spatial = (try? c.decodeIfPresent([FilmOp].self, forKey: .spatial)) ?? []
    }
}

/// ["sharpen", 2.5, 0.8] → op "sharpen", values [2.5, 0.8]
public struct FilmOp: Decodable, Sendable, Equatable {
    public var op: String
    public var values: [Double]
    public init(from decoder: Decoder) throws {
        var c = try decoder.unkeyedContainer()
        op = try c.decode(String.self)
        var v: [Double] = []
        while !c.isAtEnd { v.append((try? c.decode(Double.self)) ?? 0) }
        values = v
    }
    public subscript(_ i: Int, default d: Double) -> Double { i < values.count ? values[i] : d }
}

public struct FilmWindow: Decodable, Sendable, Equatable, Hashable {
    /// backdrop (1920×1080 design space) with a transparent hole
    public var frame: String
    /// the hole: x, y, w, h in 1920×1080 pixels, top-left origin
    public var rect: [Double]
}

public struct FilmOverlay: Decodable, Sendable, Equatable {
    public var frames: [String]
    public var start: Double
    public var duration: Double
    public var fps: Double
}

public struct FilmCaption: Decodable, Sendable, Equatable {
    public var start: Double
    public var end: Double
    public var keys: [FilmCaptionKey]
}

/// [seconds into the event, png]
public struct FilmCaptionKey: Decodable, Sendable, Equatable {
    public var t: Double
    public var path: String
    public init(from decoder: Decoder) throws {
        var c = try decoder.unkeyedContainer()
        t = try c.decode(Double.self)
        path = try c.decode(String.self)
    }
}

public struct FilmMusic: Decodable, Sendable, Equatable {
    public var path: String
    /// seconds into the song that land on the film's start
    public var start: Double
    public var gain_db: Double
    public var duck_db: Double
    public var quiet_db: Double
    public var fade_in: Double
    public var fade_out: Double
    public var end_at: Double?
    /// [t0, t1] or [t0, t1, dB]: hold the bed down over these output times
    public var quiet: [[Double]]?
}

public struct FilmIntro: Decodable, Sendable, Equatable {
    public var cover: String
    public var lead: Double
    public var fade: Double
}
