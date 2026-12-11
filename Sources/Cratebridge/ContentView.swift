import SwiftUI
import AppKit

struct ContentView: View {
    @EnvironmentObject var model: Converter
    @State private var dropTargeted = false
    @FocusState private var searchFocused: Bool

    var body: some View {
        VStack(spacing: 0) {
            DirectionBar()
            Divider()
            PathBar()
            Divider()
            crateList
            Divider()
            footer
        }
        .frame(minWidth: 620, minHeight: 440)
        .sheet(isPresented: .init(get: { model.pending != nil },
                                  set: { if !$0 { model.pending = nil } })) {
            if let counts = model.pending {
                PreflightSheet(counts: counts, destination: model.destination,
                               cancel: { model.pending = nil },
                               go: { Task { await model.convert() } })
            }
        }
        .dropDestination(for: URL.self) { urls, _ in
            guard let folder = urls.first else { return false }
            return accept(folder)
        } isTargeted: { dropTargeted = $0 }
        .overlay {
            if dropTargeted {
                RoundedRectangle(cornerRadius: 8)
                    .strokeBorder(Color.accentColor, lineWidth: 3)
                    .padding(4)
                    .allowsHitTesting(false)
            }
        }
        .alert(model.failure?.title ?? "Conversion failed",
               isPresented: .init(get: { model.failure != nil },
                                  set: { if !$0 { model.failure = nil } }),
               presenting: model.failure) { failure in
            Button("OK", role: .cancel) {}
            if let detail = failure.detail {
                // The raw exception stays off the headline but within reach for a bug report.
                Button("Copy Details") {
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString(detail, forType: .string)
                }
            }
        } message: { failure in
            Text(failure.message)
        }
        .task { await model.reload() }
        .onChange(of: model.focusSearchToken) { _ in searchFocused = true }
    }

    // MARK: - crate list

    @ViewBuilder private var crateList: some View {
        if model.crates.isEmpty {
            ContentUnavailableBox(listing: model.phase == .listing, query: "")
        } else {
            VStack(spacing: 0) {
                SearchField(query: $model.query, focused: $searchFocused)
                Divider()
                CrateListHeader(model: model)
                Divider()
                if model.visible.isEmpty {
                    ContentUnavailableBox(listing: false, query: model.query)
                } else {
                    ScrollView {
                        LazyVStack(spacing: 0) {
                            ForEach(Array(model.visible.enumerated()), id: \.element.id) { index, crate in
                                CrateRow(crate: crate, alternate: index % 2 == 1,
                                         toggle: { model.toggle(crate.id) })
                            }
                        }
                    }
                    .background(Color(nsColor: .textBackgroundColor))
                }
            }
            .overlay(RoundedRectangle(cornerRadius: 6).strokeBorder(.separator))
            .padding(1)
        }
    }

    // MARK: - footer

    private var footer: some View {
        VStack(alignment: .leading, spacing: 10) {
            if let banner = model.banner { BannerView(banner: banner) }

            switch model.phase {
            case .reading(let done, let total) where total > 0:
                ProgressView(value: Double(done), total: Double(total)) {
                    Text("Reading tracks…")
                } currentValueLabel: {
                    Text("\(done) of \(total)").monospacedDigit()
                }
            case .reading, .listing:
                ProgressView().progressViewStyle(.linear)
            case .writing:
                ProgressView {
                    Text(model.prefs.dir.writesAudioFiles
                         ? "Writing crates and tagging tracks…" : "Writing the rekordbox XML…")
                }
                .progressViewStyle(.linear)
            case .idle:
                EmptyView()
            }

            HStack {
                Text("\(model.picked.count) of \(model.crates.count) crates · "
                     + "\(model.entryCount) entries")
                    .foregroundStyle(.secondary)
                    .font(.callout)
                Spacer()
                Button("Export Text…") { Task { await model.exportText() } }
                    .disabled(!model.canConvert)
                    .help("Save the ticked crates as readable tracklists (.txt)")
                Button("Convert") { Task { await model.preflight() } }
                    .keyboardShortcut(.defaultAction)
                    .disabled(!model.canConvert)
            }
        }
        .padding(16)
    }

    // MARK: - drop

    /// Accepts the `_Serato_` folder itself, or a music folder that contains one —
    /// and, when rekordbox is the source, a dropped .xml instead.
    private func accept(_ folder: URL) -> Bool {
        var isDir: ObjCBool = false
        guard FileManager.default.fileExists(atPath: folder.path, isDirectory: &isDir)
        else { return false }

        if !isDir.boolValue {
            guard model.prefs.dir == .rekordboxToSerato,
                  folder.pathExtension.lowercased() == "xml" else {
                model.banner = .warning("Drop a rekordbox XML export, or a Serato library folder.")
                return false
            }
            Task { await model.setOutputAndReload(folder.path) }
            return true
        }

        let candidate = folder.lastPathComponent == "_Serato_"
            ? folder : folder.appendingPathComponent("_Serato_")
        guard FileManager.default.fileExists(atPath:
                candidate.appendingPathComponent("Subcrates").path) else {
            model.banner = .warning("“\(folder.lastPathComponent)” isn’t a Serato library. "
                                  + "Drop the folder named “_Serato_”, or the music folder holding it.")
            return false
        }
        Task { await model.setSerato(candidate.path) }
        return true
    }
}

// MARK: - pre-flight

/// Shown before a rekordbox → Serato run, because that one rewrites audio files.
/// Every number here came from the real conversion with its writes turned off.
private struct PreflightSheet: View {
    let counts: Counts
    let destination: String
    let cancel: () -> Void
    let go: () -> Void

    private var skipped: Int { counts.missing + counts.unreadable + (counts.skipped ?? 0) }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("Write to Serato?").font(.headline)

            Text("Cue points and beatgrids are written **into the audio files "
                 + "themselves**. A “.bak” copy is made beside each one first.")
                .fixedSize(horizontal: false, vertical: true)

            Divider()

            Grid(alignment: .leading, horizontalSpacing: 12, verticalSpacing: 6) {
                row("Tracks to tag", "\(counts.tracks)")
                row("Crates to write", "\(counts.playlists)")
                if let n = counts.backed_up, n > 0 { row("Originals to back up", "\(n)") }
                if let n = counts.memory_promoted, n > 0 {
                    row("Moved into free hot cue slots", "\(n)", note: true)
                }
                if let n = counts.memory_dropped, n > 0 {
                    // Serato gives loops their own slots; rekordbox shares one set of
                    // 8 with hot cues, so a full track has nowhere left to put them.
                    row("Dropped — all 8 cue slots full", "\(n)", note: true)
                }
                if skipped > 0 { row("Files skipped", "\(skipped)", note: true) }
            }
            .font(.callout)

            Text("Into \(destination.tildeAbbreviated)")
                .font(.caption).foregroundStyle(.secondary)
                .lineLimit(1).truncationMode(.head)

            HStack {
                Spacer()
                Button("Cancel", role: .cancel, action: cancel).keyboardShortcut(.cancelAction)
                Button("Write", action: go).keyboardShortcut(.defaultAction)
                    .disabled(counts.tracks == 0 && counts.playlists == 0)
            }
        }
        .padding(20)
        .frame(width: 420)
    }

    @ViewBuilder private func row(_ label: String, _ value: String, note: Bool = false) -> some View {
        GridRow {
            Text(label).foregroundStyle(note ? .secondary : .primary)
            Text(value).monospacedDigit().gridColumnAlignment(.trailing)
        }
    }
}

// MARK: - pieces

/// The direction switch. It sits above the paths because it decides what they mean.
private struct DirectionBar: View {
    @EnvironmentObject var model: Converter

    var body: some View {
        Picker("", selection: .init(get: { model.prefs.dir },
                                    set: { d in Task { await model.setDirection(d) } })) {
            ForEach(Direction.allCases) { Text($0.label).tag($0) }
        }
        .pickerStyle(.segmented)
        .labelsHidden()
        .disabled(model.phase.busy)
        .padding(.horizontal, 16)
        .padding(.vertical, 8)
        .background(.bar)
    }
}

private struct PathBar: View {
    @EnvironmentObject var model: Converter

    var body: some View {
        HStack(spacing: 8) {
            Image(systemName: "music.note.list").foregroundStyle(.secondary)
            Text(model.source.tildeAbbreviated)
            Image(systemName: "arrow.right").foregroundStyle(.secondary).font(.caption)
            Text(model.destination.tildeAbbreviated)
            Spacer()
            Button("Change…") { Panels.openSettings() }
                .controlSize(.small)
        }
        .font(.callout)
        .lineLimit(1)
        .truncationMode(.head)
        .padding(.horizontal, 16)
        .padding(.vertical, 10)
        .background(.bar)
    }
}

private struct SearchField: View {
    @Binding var query: String
    @FocusState.Binding var focused: Bool

    var body: some View {
        HStack(spacing: 6) {
            Image(systemName: "magnifyingglass").foregroundStyle(.secondary)
            TextField("Filter crates", text: $query)
                .textFieldStyle(.plain)
                .focused($focused)
                .onSubmit { focused = false }
            if !query.isEmpty {
                Button {
                    query = ""
                } label: {
                    Image(systemName: "xmark.circle.fill").foregroundStyle(.secondary)
                }
                .buttonStyle(.plain)
                .accessibilityLabel("Clear search")
            }
        }
        .padding(.horizontal, 8)
        .padding(.vertical, 6)
        .background(.bar)
    }
}

private struct CrateListHeader: View {
    @ObservedObject var model: Converter

    var body: some View {
        HStack(spacing: 10) {
            Toggle("", isOn: Binding(
                get: { !model.visible.isEmpty && model.visible.allSatisfy(\.isOn) },
                set: { model.setAll($0) }
            ))
            .labelsHidden()
            .accessibilityLabel("Select All")
            .frame(width: 20)
            Text("Crate")
                .frame(maxWidth: .infinity, alignment: .leading)
            Text("Tracks")
                .frame(width: 60, alignment: .trailing)
        }
        .font(.caption)
        .foregroundStyle(.secondary)
        .padding(.horizontal, 8)
        .padding(.vertical, 6)
        .background(.bar)
    }
}

private struct CrateRow: View {
    let crate: Crate
    let alternate: Bool
    let toggle: () -> Void

    var body: some View {
        HStack(spacing: 10) {
            Toggle("", isOn: Binding(get: { crate.isOn }, set: { _ in toggle() }))
                .labelsHidden()
                .accessibilityLabel(crate.name)
                .frame(width: 20)
            Text(crate.name)
                .lineLimit(1)
                .truncationMode(.tail)
                .frame(maxWidth: .infinity, alignment: .leading)
            Text(crate.tracks, format: .number)
                .monospacedDigit()
                .foregroundStyle(.secondary)
                .frame(width: 60, alignment: .trailing)
        }
        .padding(.horizontal, 8)
        .padding(.vertical, 3)
        .background(alternate ? Color(nsColor: .controlBackgroundColor) : Color.clear)
    }
}

private struct BannerView: View {
    let banner: Banner

    var body: some View {
        let (icon, tint, text): (String, Color, String) = switch banner {
        case .success(let t): ("checkmark.circle.fill", .green, t)
        case .warning(let t): ("exclamationmark.triangle.fill", .orange, t)
        }
        return HStack(alignment: .firstTextBaseline, spacing: 8) {
            Image(systemName: icon).foregroundStyle(tint)
            Text(text).fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 0)
        }
        .font(.callout)
        .padding(10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color(nsColor: .controlBackgroundColor), in: RoundedRectangle(cornerRadius: 6))
    }
}

private struct ContentUnavailableBox: View {
    let listing: Bool
    let query: String

    var body: some View {
        VStack(spacing: 10) {
            if listing {
                ProgressView()
            } else if !query.isEmpty {
                Image(systemName: "magnifyingglass")
                    .font(.system(size: 34))
                    .foregroundStyle(.secondary)
                Text("No crates match “\(query)”").font(.headline)
            } else {
                Image(systemName: "shippingbox")
                    .font(.system(size: 34))
                    .foregroundStyle(.secondary)
                Text("No crates to show").font(.headline)
                Text("Drop your “_Serato_” folder here, or choose one with ⌘O.")
                    .font(.callout)
                    .foregroundStyle(.secondary)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(Color(nsColor: .textBackgroundColor))
    }
}

// MARK: - panels

enum Panels {
    /// SettingsLink is macOS 14+, and AppKit renamed the action in the same release.
    static func openSettings() {
        let selector = if #available(macOS 14, *) { Selector(("showSettingsWindow:")) }
                       else { Selector(("showPreferencesWindow:")) }
        NSApp.sendAction(selector, to: nil, from: nil)
    }

    /// NSOpenPanel directly rather than .fileImporter — the app is unsandboxed, so
    /// there is nothing a security-scoped bookmark would buy us here.
    static func chooseFolder(title: String, start: String) -> String? {
        let panel = NSOpenPanel()
        panel.message = title
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.allowsMultipleSelection = false
        panel.directoryURL = URL(fileURLWithPath: start)
        return panel.runModal() == .OK ? panel.url?.path : nil
    }

    /// 'GIGS / wedding 23/5' → 'GIGS - wedding 23-5.txt'. Mirrors text_filename() in
    /// the helper; this one only seeds the save panel, so a mismatch is harmless.
    static func textFileName(for crate: String) -> String {
        let unsafe = CharacterSet(charactersIn: "\\/:*?\"<>|").union(.controlCharacters)
        let flat = crate.replacingOccurrences(of: " / ", with: " - ")
            .components(separatedBy: unsafe).joined(separator: "-")
            .trimmingCharacters(in: CharacterSet(charactersIn: " ."))
        return (flat.isEmpty ? "crate" : String(flat.prefix(80))) + ".txt"
    }

    static func chooseTextFile(suggested: String) -> String? {
        let panel = NSSavePanel()
        panel.message = "Where should the tracklist go?"
        panel.nameFieldStringValue = suggested
        panel.allowedContentTypes = [.plainText]
        panel.canCreateDirectories = true
        return panel.runModal() == .OK ? panel.url?.path : nil
    }

    static func chooseTextFolder(count: Int) -> String? {
        let panel = NSOpenPanel()
        panel.message = "Choose a folder for \(count) tracklists — one .txt file per crate."
        panel.prompt = "Export"
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.canCreateDirectories = true
        panel.allowsMultipleSelection = false
        return panel.runModal() == .OK ? panel.url?.path : nil
    }

    static func chooseOutput(start: String) -> String? {
        let panel = NSSavePanel()
        panel.message = "Where should the rekordbox XML go?"
        panel.nameFieldStringValue = (start as NSString).lastPathComponent
        panel.directoryURL = URL(fileURLWithPath: (start as NSString).deletingLastPathComponent)
        panel.allowedContentTypes = [.xml]
        return panel.runModal() == .OK ? panel.url?.path : nil
    }
}
