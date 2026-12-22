import Foundation

/// The settings file is shared with the Python CLI — `serato2rekordbox.py --save`
/// writes the same three keys, and both sides must keep agreeing about it. That is
/// why this stays at the old path rather than being renamed to match the app.
/// Which way a conversion runs. The two paths keep their meaning either way — the
/// Serato folder and the rekordbox XML just swap which one is the source.
enum Direction: String, CaseIterable, Identifiable {
    case seratoToRekordbox = "s2r"
    case rekordboxToSerato = "r2s"

    var id: String { rawValue }
    var label: String {
        self == .seratoToRekordbox ? "Serato to rekordbox" : "rekordbox to Serato"
    }
    /// True when the conversion rewrites the user's audio files.
    var writesAudioFiles: Bool { self == .rekordboxToSerato }
}

struct Prefs: Codable, Equatable {
    var mode: String    // "default" | "custom"
    var serato: String
    var output: String
    /// Optional on purpose: a config written before this key existed must still
    /// decode, or Codable fails outright and silently discards the user's paths.
    var direction: String?

    var dir: Direction {
        get { Direction(rawValue: direction ?? "") ?? .seratoToRekordbox }
        set { direction = newValue.rawValue }
    }

    static let file = URL(fileURLWithPath: NSHomeDirectory())
        .appendingPathComponent(".config/serato2rekordbox.json")

    static let defaultSerato = NSHomeDirectory() + "/Music/_Serato_"
    static let defaultOutput = NSHomeDirectory() + "/Music/rekordbox.xml"

    static let fallback = Prefs(mode: "default", serato: defaultSerato,
                                output: defaultOutput, direction: "s2r")

    /// Mirrors `s2r.load_settings()`: anything unreadable or unrecognised is just defaults.
    static func load() -> Prefs {
        guard let data = try? Data(contentsOf: file),
              var p = try? JSONDecoder().decode(Prefs.self, from: data)
        else { return fallback }
        if p.mode != "default" && p.mode != "custom" { p.mode = "default" }
        return p
    }

    func save() throws {
        try FileManager.default.createDirectory(at: Prefs.file.deletingLastPathComponent(),
                                                withIntermediateDirectories: true)
        try JSONEncoder().encode(self).write(to: Prefs.file)
    }

    /// Mirrors `s2r.paths()` — "default" ignores the stored paths but does not forget them.
    var paths: (serato: String, output: String) {
        mode == "default" ? (Prefs.defaultSerato, Prefs.defaultOutput)
                          : ((serato as NSString).expandingTildeInPath,
                             (output as NSString).expandingTildeInPath)
    }
}

extension String {
    /// `/Users/me/Music/_Serato_` → `~/Music/_Serato_`, for display only.
    var tildeAbbreviated: String { (self as NSString).abbreviatingWithTildeInPath }
}
