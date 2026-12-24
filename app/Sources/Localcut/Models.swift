import Foundation
import LocalcutEngine

// Mirrors `localcut app state` (src/localcut/app_api.py). Times in `Plan` are on the output timeline.

struct AppState: Decodable {
    var review: Review?
    var project: ProjectInfo
    var cut: String
    var segments: [JSON]
    var plan: Plan?
    var problems: [String]
    var hints: [Hint]
    /// every file this film depends on (cut list, project.toml, styles, music, graphics frames): watched for changes
    var inputs: [String]?
}

/// Changes to the cut list made outside the app (e.g. by Claude) since the user last approved it.
struct Review: Decodable {
    var changes: [Change]
    var pending: Bool
    var base_segments: [JSON]?
}

struct Change: Decodable, Identifiable, Hashable {
    var id: String
    var kinds: [String]
    var new_index: Int?
    var before_new_index: Int?
    var label: String
    var detail: String
    var t: Double?
    var dur: Double?
    var kind: String { kinds.first ?? "edited" }
    var isRemoval: Bool { kinds.contains("removed") }
}

struct ProjectInfo: Decodable {
    var name: String
    var title: String
    var edit_dir: String
    var cuts: [String]
    struct Output: Decodable, Equatable {
        var resolution: Int
        var codec: String
        var bitrate_mbps: Int
    }
    var output: Output?
    var canvas: CanvasSize
    var exports: String
}

struct CanvasSize: Decodable {
    var width: Double
    var height: Double
    var fps: String
}

struct Plan: Decodable {
    var ranges: [PlanRange]
    var music: Music?
    var total: Double
    /// The film as LocalcutEngine renders it (film.py) — the preview plays exactly this; exports render exactly this.
    var film: FilmPlan?

    func shot(at time: Double) -> PlanRange? {
        if let match = ranges.first(where: { time >= $0.t && time < $0.t + $0.dur }) { return match }
        // The player stops at the exclusive end. Plan totals are rounded to milliseconds.
        guard let last = ranges.last, time >= last.t, abs(time - total) <= 0.001,
              abs(time - (last.t + last.dur)) <= 0.001 else { return nil }
        return last
    }
}

struct PlanRange: Decodable, Identifiable {
    var i: Int
    var source: String
    var path: String?
    var start: Double
    var end: Double
    var speed: Double
    var hold: Double
    var t: Double
    var dur: Double
    var fit: String?
    var mute: Bool
    var gain_db: Double
    var label: String
    var type: String
    var subs: [Sub]
    var thumb: String?
    var frames: [FrameRef]?
    var heard: String
    var id: Int { i }
}

struct Sub: Decodable, Hashable {
    var t0: Double
    var t1: Double
    var zh: String
    var en: String
}

struct Music: Decodable {
    var path: String
    var start: Double
    var gain_db: Double
    var duck_db: Double
    var fade_in: Double?
    var fade_out: Double?
    var end_at: Double?
}

struct Hint: Decodable, Hashable {
    var segment: Int
    var line: Int
    var kind: String
    var text: String
}

struct RenderItem: Decodable, Identifiable, Hashable {
    var name: String
    var path: String
    var cut: String
    var version: Int
    var mode: String
    var nomusic: Bool
    var exported: Bool
    var mtime: Double
    var id: String { name }
    var label: String { "\(mode == "final" ? "Final" : "Draft") \(version)\(nomusic ? " · no music" : "")" }
}

struct ExportedVideo: Decodable, Identifiable {
    let path: String
    let version: Int
    let nomusic: Bool
    let bytes: Int64
    let mtime: Double
    var id: String { path }
    var url: URL { URL(fileURLWithPath: path) }
}

struct RendersReply: Decodable {
    var videos: [ExportedVideo]
    var next_version: Int
    var renders: [RenderItem]
    var exports: String
}

struct ProjectEntry: Decodable, Identifiable, Hashable {
    var edit_dir: String
    var name: String
    var title: String?
    var poster: String?
    var length: Double?
    var cuts: Int?
    var exports: Int?
    var updated: String?
    var last_opened: String?
    var id: String { edit_dir }
    var subtitle: String {
        var parts: [String] = []
        if let length { parts.append(timecode(length)) }
        if let cuts, cuts > 1 { parts.append("\(cuts) versions") }
        if let exports, exports > 0 { parts.append("\(exports) exported") }
        if let d = (last_opened ?? updated)?.prefix(10) { parts.append(String(d)) }
        return parts.isEmpty ? "Not opened yet" : parts.joined(separator: " · ")
    }
}

struct ProjectsReply: Decodable { var projects: [ProjectEntry] }

struct ErrorReply: Decodable { var error: String }

func timecode(_ t: Double) -> String {
    guard t.isFinite else { return "–" }
    let m = Int(t) / 60, s = Int(t) % 60
    return String(format: "%d:%02d", m, s)
}

struct SavedVersion: Decodable, Identifiable, Hashable {
    var id: String
    var saved: String
    var shots: Int
    var length: Double
    /// "Today 18:20" / "Nov 29 21:04"
    var when: String {
        let f = DateFormatter(); f.dateFormat = "yyyy-MM-dd'T'HH:mm:ss"
        guard let d = f.date(from: saved) else { return saved }
        let out = DateFormatter()
        out.dateFormat = Calendar.current.isDateInToday(d) ? "'Today' HH:mm:ss" : "MMM d HH:mm"
        return out.string(from: d)
    }
}

struct HistoryReply: Decodable { var versions: [SavedVersion] }

/// A frame from shot detection: [source time, image path].
struct FrameRef: Decodable, Hashable {
    var t: Double
    var path: String
    init(from decoder: Decoder) throws {
        var c = try decoder.unkeyedContainer()
        t = try c.decode(Double.self)
        path = try c.decode(String.self)
    }
}

/// What the viewer shows while an edge is being dragged: the two frames that meet at the edit point.
struct TrimPreview: Equatable {
    var leftPath: String?
    var leftTime: Double
    var leftLabel: String
    var rightPath: String?
    var rightTime: Double
    var rightLabel: String
    var draggingLeft: Bool          // which side is the one being changed
}

struct FolderInfo: Decodable, Identifiable {
    var folder: String
    var is_project: Bool
    var edit_dir: String?
    var videos: Int?
    var duration: Double?
    var orientation: String?
    var name: String?
    var title: String?
    var styles: [String]?
    var subfolders_with_videos: [String]?
    var id: String { folder }
}

struct EditDirReply: Decodable { var edit_dir: String }

/// Footage preparation (speech, shots and sound levels), as reported by `localcut app ingest`.
struct PrepProgress: Decodable, Equatable {
    var stage: String
    var file: String?
    var done: Int
    var total: Int
    var fraction: Double
    var eta_s: Double
    var note: String?
    var updated: Double?
    var run: String?
    var state: String?
    var warnings: [String]?
    var pid: Int32?

    var alive: Bool {
        guard let pid, pid > 1 else { return false }
        return kill(pid, 0) == 0
    }
}

func duration(_ s: Double) -> String {
    let m = Int(s / 60)
    if m >= 60 { return "\(m / 60) h \(m % 60) min" }
    if m >= 1 { return "\(m) min" }
    return "\(Int(s)) s"
}

struct ProjectSettings: Decodable, Equatable {
    struct MusicSettings: Decodable, Equatable { var file: String?; var bed_db: Double; var duck_db: Double }
    var name: String
    var display_name: String
    var style: String
    var orientation: String
    var output: ProjectInfo.Output
    var music: MusicSettings
    var music_files: [String]
    var styles: [String]
}

struct SettingsReply: Decodable { var settings: ProjectSettings; var state: AppState }

struct StyleItem: Decodable, Identifiable, Hashable {
    struct Row: Decodable, Hashable { var label: String; var value: String }
    struct UsedBy: Decodable, Hashable { var title: String; var edit_dir: String }
    struct Levels: Decodable, Hashable { var bed_db: Double?; var duck_db: Double? }
    var name: String
    var `where`: String
    var path: String
    var card: String
    var card_path: String
    var summary: [Row]
    var used_by: [UsedBy]
    var music: Levels
    var editable: Bool
    var updated: Double
    var id: String { name }
}

struct CoverItem: Decodable, Hashable, Identifiable {
    var path: String
    var name: String
    var mtime: Double
    var id: String { path }
}

struct CoversReply: Decodable, Equatable {
    var covers: [CoverItem]
    var chosen: String
    var intro: Bool
    var dir: String
}

struct StylesReply: Decodable { var styles: [StyleItem]; var user_dir: String; var builtin_dir: String?; var created: String? }

struct StylePreviewReply: Decodable { var before: String?; var after: String?; var grade: String; var source: String; var source_time: Double }
