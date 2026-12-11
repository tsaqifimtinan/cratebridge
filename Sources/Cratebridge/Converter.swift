import Foundation

struct Crate: Identifiable, Equatable {
    let id: Int          // index into the helper's crate list — the two calls agree by order
    let name: String
    let tracks: Int
    var isOn: Bool
}

/// Both directions report through this; the fields the other one doesn't set stay nil.
struct Counts: Decodable {
    let tracks, cued, gridded, playlists, missing, unreadable: Int
    var merged: Bool?
    var total_tracks, total_playlists: Int?
    // rekordbox → Serato only
    var skipped, backed_up, memory_promoted, memory_dropped: Int?
    var dry_run: Bool?
}

/// What a text export reports back.
struct ExportInfo: Decodable {
    let playlists, tracks, missing: Int
    let files: [String]
}

/// UserDefaults key for the "include BPM, key and length" setting. A plain global so
/// the Settings toggle (@AppStorage) and the Converter read the same value.
let textDetailsKey = "textExportDetails"

/// Every line the helper emits decodes into this; only the relevant fields are set.
private struct Reply: Decodable {
    struct CrateInfo: Decodable { let parts: [String]; let tracks: Int }
    struct Progress: Decodable { let done: Int; let total: Int }
    var ok: Bool?
    var error: String?
    var detail: String?
    var crates: [CrateInfo]?
    var counts: Counts?
    var exported: ExportInfo?
    var progress: Progress?
}

/// A problem worth interrupting the user for. `detail` is the raw exception and
/// lives behind a disclosure triangle — never in the headline.
struct Failure: Identifiable, Error {
    let id = UUID()
    let message: String
    let detail: String?
    var title = "Conversion failed"
}

enum Phase: Equatable {
    case idle
    case listing
    case reading(done: Int, total: Int)
    case writing                       // convert() reports no progress during the XML merge

    var busy: Bool { self != .idle }
}

enum Banner: Equatable {
    case success(String)
    case warning(String)
}

@MainActor
final class Converter: ObservableObject {
    @Published var prefs = Prefs.load()
    @Published var crates: [Crate] = []
    @Published var phase: Phase = .idle
    @Published var banner: Banner?
    @Published var failure: Failure?
    @Published var query = ""
    @Published var focusSearchToken = 0
    /// Pre-flight result awaiting the user's confirmation; non-nil shows the sheet.
    @Published var pending: Counts?

    /// Search narrows what is drawn, never `crates` itself — `convert()` sends the
    /// helper the ids of everything picked, filtered in or out.
    var visible: [Crate] {
        query.isEmpty ? crates : crates.filter { $0.name.localizedStandardContains(query) }
    }

    var picked: [Crate] { crates.filter(\.isOn) }
    var entryCount: Int { picked.reduce(0) { $0 + $1.tracks } }
    var canConvert: Bool { !picked.isEmpty && !phase.busy }

    // MARK: - locating the bundled Python

    /// The PyInstaller bundle inside the .app, or the plain script when running
    /// from `swift run` during development.
    private static func command() -> (URL, [String]) {
        if let u = Bundle.main.url(forResource: "s2r", withExtension: nil, subdirectory: "s2r") {
            return (u, [])
        }
        let repo = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()   // Cratebridge/
            .deletingLastPathComponent()   // Sources/
            .deletingLastPathComponent()   // repo root
        return (URL(fileURLWithPath: "/usr/bin/env"),
                ["python3", repo.appendingPathComponent("bridge.py").path])
    }

    /// Runs the helper, feeding every `progress` line to `onProgress`, and returns
    /// the final reply. Throws a Failure the UI can show as-is.
    private func run(_ args: [String], onProgress: @escaping (Int, Int) -> Void) async throws -> Reply {
        let (exe, prefix) = Self.command()
        let task = Process()
        task.executableURL = exe
        task.arguments = prefix + args
        let out = Pipe(), err = Pipe()
        task.standardOutput = out
        task.standardError = err

        do { try task.run() } catch {
            throw Failure(message: "Couldn’t start the converter. The app bundle may be damaged — "
                                 + "try downloading Cratebridge again.",
                          detail: "\(exe.path): \(error.localizedDescription)")
        }

        // Drained concurrently: a full stderr pipe (64K) would deadlock the child.
        let stderrTask = Task.detached { try? err.fileHandleForReading.readToEnd() }

        var last: Reply?
        for try await line in out.fileHandleForReading.bytes.lines {
            guard let reply = try? JSONDecoder().decode(Reply.self, from: Data(line.utf8))
            else { continue }  // PyInstaller occasionally prints non-JSON noise; skip it
            if let p = reply.progress {
                onProgress(p.done, p.total)
            } else {
                last = reply
            }
        }
        task.waitUntilExit()
        let stderr = String(data: (await stderrTask.value) ?? Data(), encoding: .utf8) ?? ""

        if let reply = last, reply.ok == false {
            throw Failure(message: reply.error ?? "The conversion failed.", detail: reply.detail)
        }
        guard let reply = last, reply.ok == true else {
            throw Failure(message: "The converter stopped without finishing. Your files were not changed.",
                          detail: "exit \(task.terminationStatus)"
                                + (stderr.isEmpty ? "" : "\n\(stderr)"))
        }
        return reply
    }

    // MARK: - actions

    /// Where the crates are read from, and where they are written to, for `dir`.
    var source: String {
        prefs.dir == .seratoToRekordbox ? prefs.paths.serato : prefs.paths.output
    }
    var destination: String {
        prefs.dir == .seratoToRekordbox ? prefs.paths.output : prefs.paths.serato
    }

    func reload() async {
        phase = .listing
        banner = nil
        query = ""      // a stale filter over a fresh library reads as "it only found 3 crates"
        defer { phase = .idle }
        do {
            let verb = prefs.dir == .seratoToRekordbox ? "list" : "rblist"
            let reply = try await run([verb, source], onProgress: { _, _ in })
            crates = (reply.crates ?? []).enumerated().map { i, c in
                Crate(id: i, name: c.parts.joined(separator: " / "), tracks: c.tracks, isOn: false)
            }
            if crates.isEmpty {
                banner = .warning(prefs.dir == .seratoToRekordbox
                    ? "That Serato library has no crates in it yet."
                    : "That rekordbox XML has no playlists in it.")
            }
        } catch let f as Failure {
            crates = []
            banner = .warning(f.message)   // a bad folder is inline, not a modal
        } catch {
            crates = []
            banner = .warning("Couldn’t read that folder.")
        }
    }

    /// Writing to Serato edits the user's audio files in place, so it is always
    /// confirmed first. `rbpreflight` is the same code path as the real run with the
    /// writes turned off, so what this shows can't drift from what will happen.
    func preflight() async {
        guard prefs.dir.writesAudioFiles else { await convert(); return }
        phase = .reading(done: 0, total: 0)
        banner = nil
        defer { phase = .idle }
        do {
            let reply = try await run(["rbpreflight", source, destination, selectionArg]) {
                [weak self] done, total in
                Task { @MainActor in self?.phase = .reading(done: done, total: total) }
            }
            pending = reply.counts
        } catch let f as Failure {
            failure = f
        } catch {
            failure = Failure(message: "Couldn’t check those crates.", detail: "\(error)")
        }
    }

    func convert() async {
        phase = .reading(done: 0, total: 0)
        banner = nil
        pending = nil
        defer { phase = .idle }
        let toSerato = prefs.dir.writesAudioFiles
        let args = toSerato ? ["rbconvert", source, destination, selectionArg]
                            : ["convert", source, destination, selectionArg]
        do {
            let reply = try await run(args) { [weak self] done, total in
                Task { @MainActor in
                    self?.phase = done >= total ? .writing : .reading(done: done, total: total)
                }
            }
            phase = .writing
            banner = .success(Self.summary(reply.counts, to: destination, toSerato: toSerato))
        } catch let f as Failure {
            failure = f
        } catch {
            failure = Failure(message: "The conversion failed.", detail: "\(error)")
        }
    }

    private var selectionArg: String { picked.map { String($0.id) }.joined(separator: ",") }

    // MARK: - text export

    /// Writes the picked crates as plain-text tracklists a DJ or client can read
    /// without Serato or rekordbox. One crate → a file the user names; several → a
    /// folder with one .txt each. Never touches the library, in either direction.
    func exportText() async {
        let chosen = picked
        guard !chosen.isEmpty, !phase.busy else { return }
        let single = chosen.count == 1
        guard let dest = single
            ? Panels.chooseTextFile(suggested: Panels.textFileName(for: chosen[0].name))
            : Panels.chooseTextFolder(count: chosen.count)
        else { return }

        phase = .reading(done: 0, total: 0)
        banner = nil
        defer { phase = .idle }
        // Unset means on — the toggle defaults to including BPM, key and length.
        let detailed = UserDefaults.standard.object(forKey: textDetailsKey) as? Bool ?? true
        let args = ["export", prefs.dir == .seratoToRekordbox ? "serato" : "rekordbox",
                    source, dest, selectionArg, single ? "single" : "files",
                    detailed ? "full" : "simple"]
        do {
            let reply = try await run(args) { [weak self] done, total in
                Task { @MainActor in self?.phase = .reading(done: done, total: total) }
            }
            banner = .success(Self.exportSummary(reply.exported, to: dest))
        } catch let f as Failure {
            failure = Failure(message: f.message, detail: f.detail, title: "Export failed")
        } catch {
            failure = Failure(message: "The export failed.", detail: "\(error)",
                              title: "Export failed")
        }
    }

    private static func exportSummary(_ e: ExportInfo?, to dest: String) -> String {
        guard let e else { return "Done." }
        let lists = "\(e.playlists) tracklist\(e.playlists == 1 ? "" : "s")"
        var s = "Exported \(lists) (\(e.tracks) tracks) to \((dest as NSString).lastPathComponent)"
        if e.missing > 0 {
            s += ". \(e.missing) track\(e.missing == 1 ? "" : "s") couldn’t be read, "
               + "so \(e.missing == 1 ? "it is" : "they are") listed by file name only."
        }
        return s
    }

    private static func summary(_ c: Counts?, to out: String, toSerato: Bool) -> String {
        guard let c else { return "Done." }
        let where_ = (out as NSString).lastPathComponent
        var s: String
        if toSerato {
            s = "\(c.tracks) tracks tagged and \(c.playlists) crates written to \(where_)"
            if let n = c.backed_up, n > 0 { s += " — \(n) original\(n == 1 ? "" : "s") backed up" }
        } else {
            s = "\(c.tracks) tracks and \(c.playlists) playlists "
              + ((c.merged ?? false) ? "merged into \(where_)" : "written to \(where_)")
            if c.merged ?? false, let t = c.total_tracks { s += " — \(t) tracks in total" }
        }
        let lost = c.missing + c.unreadable + (c.skipped ?? 0)
        if lost > 0 { s += ". \(lost) file\(lost == 1 ? "" : "s") skipped." }
        return s
    }

    // MARK: - selection & folders

    func toggle(_ id: Crate.ID) {
        guard let i = crates.firstIndex(where: { $0.id == id }) else { return }
        crates[i].isOn.toggle()
    }

    /// Scoped to the search results: selecting all while filtered shouldn't quietly
    /// tick crates the user can't see.
    func setAll(_ on: Bool) {
        let ids = Set(visible.map(\.id))
        for i in crates.indices where ids.contains(crates[i].id) { crates[i].isOn = on }
    }

    /// Switching to a hand-picked folder implies custom mode — otherwise `paths`
    /// would keep handing back the defaults and the pick would look ignored.
    func setSerato(_ path: String) async {
        prefs.mode = "custom"
        prefs.serato = path
        if prefs.output == Prefs.fallback.output { prefs.output = Prefs.defaultOutput }
        savePrefs()
        await reload()
    }

    func setOutput(_ path: String) {
        prefs.mode = "custom"
        prefs.output = path
        savePrefs()
    }

    /// The rekordbox XML is the *source* in the reverse direction, so picking one
    /// there has to refetch the crate list the way setSerato does.
    func setOutputAndReload(_ path: String) async {
        setOutput(path)
        if prefs.dir == .rekordboxToSerato { await reload() }
    }

    func setMode(_ mode: String) async {
        prefs.mode = mode
        savePrefs()
        await reload()
    }

    /// The crate list belongs to the source, so flipping direction has to refetch it.
    func setDirection(_ d: Direction) async {
        guard prefs.dir != d else { return }
        prefs.dir = d
        savePrefs()
        await reload()
    }

    func savePrefs() {
        do { try prefs.save() } catch {
            banner = .warning("Couldn’t save your settings, but the conversion will still work.")
        }
    }
}
