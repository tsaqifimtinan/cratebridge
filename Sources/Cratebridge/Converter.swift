import Foundation

struct Crate: Identifiable, Equatable {
    let id: Int          // index into the helper's crate list — the two calls agree by order
    let name: String
    let tracks: Int
    var isOn: Bool
}

struct Counts: Decodable {
    let tracks, cued, gridded, playlists, missing, unreadable: Int
    let merged: Bool
    let total_tracks, total_playlists: Int
}

/// Every line the helper emits decodes into this; only the relevant fields are set.
private struct Reply: Decodable {
    struct CrateInfo: Decodable { let parts: [String]; let tracks: Int }
    struct Progress: Decodable { let done: Int; let total: Int }
    var ok: Bool?
    var error: String?
    var detail: String?
    var crates: [CrateInfo]?
    var counts: Counts?
    var progress: Progress?
}

/// A problem worth interrupting the user for. `detail` is the raw exception and
/// lives behind a disclosure triangle — never in the headline.
struct Failure: Identifiable, Error {
    let id = UUID()
    let message: String
    let detail: String?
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

    func reload() async {
        phase = .listing
        banner = nil
        query = ""      // a stale filter over a fresh library reads as "it only found 3 crates"
        defer { phase = .idle }
        do {
            let reply = try await run(["list", prefs.paths.serato], onProgress: { _, _ in })
            crates = (reply.crates ?? []).enumerated().map { i, c in
                Crate(id: i, name: c.parts.joined(separator: " / "), tracks: c.tracks, isOn: true)
            }
            if crates.isEmpty {
                banner = .warning("That Serato library has no crates in it yet.")
            }
        } catch let f as Failure {
            crates = []
            banner = .warning(f.message)   // a bad folder is inline, not a modal
        } catch {
            crates = []
            banner = .warning("Couldn’t read that folder.")
        }
    }

    func convert() async {
        let selection = picked.map { String($0.id) }
        let out = prefs.paths.output
        phase = .reading(done: 0, total: 0)
        banner = nil
        defer { phase = .idle }
        do {
            let reply = try await run(["convert", prefs.paths.serato, out, selection.joined(separator: ",")]) {
                [weak self] done, total in
                Task { @MainActor in
                    self?.phase = done >= total ? .writing : .reading(done: done, total: total)
                }
            }
            phase = .writing
            banner = .success(Self.summary(reply.counts, out: out))
        } catch let f as Failure {
            failure = f
        } catch {
            failure = Failure(message: "The conversion failed.", detail: "\(error)")
        }
    }

    private static func summary(_ c: Counts?, out: String) -> String {
        guard let c else { return "Done." }
        let file = (out as NSString).lastPathComponent
        var s = "\(c.tracks) tracks and \(c.playlists) playlists "
             + (c.merged ? "merged into \(file)" : "written to \(file)")
        if c.merged { s += " — \(c.total_tracks) tracks in total" }
        let skipped = c.missing + c.unreadable
        if skipped > 0 { s += ". \(skipped) file\(skipped == 1 ? "" : "s") couldn’t be read." }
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

    func setMode(_ mode: String) async {
        prefs.mode = mode
        savePrefs()
        await reload()
    }

    func savePrefs() {
        do { try prefs.save() } catch {
            banner = .warning("Couldn’t save your settings, but the conversion will still work.")
        }
    }
}
