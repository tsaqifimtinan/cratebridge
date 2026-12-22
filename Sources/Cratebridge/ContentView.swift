import SwiftUI
import AppKit

struct ContentView: View {
    @EnvironmentObject var model: Converter
    @State private var dropTargeted = false
    @FocusState private var searchFocused: Bool

    var body: some View {
        HStack(spacing: 0) {
            PathSidebar()
                .frame(width: 210)
                .frame(maxHeight: .infinity, alignment: .top)
                .background(Theme.surface)
            Rectangle().fill(Theme.border).frame(width: 1)
            VStack(spacing: 0) {
                VStack(alignment: .leading, spacing: Theme.Spacing.m) {
                    DirectionBar()
                    crateList
                }
                .padding([.horizontal, .top], Theme.Spacing.l)
                footer
            }
            .background(Theme.bg)
        }
        .foregroundStyle(Theme.text)
        .frame(minWidth: 760, minHeight: 480)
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
                RoundedRectangle(cornerRadius: Theme.Radius.medium)
                    .strokeBorder(Theme.accentText, lineWidth: 3)
                    .padding(Theme.Spacing.xs)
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
            VStack(spacing: Theme.Spacing.m) {
                SearchField(query: $model.query, focused: $searchFocused)
                VStack(spacing: 0) {
                    CrateListHeader(model: model)
                    Rectangle().fill(Theme.border).frame(height: 1)
                    if model.visible.isEmpty {
                        ContentUnavailableBox(listing: false, query: model.query)
                    } else {
                        ScrollView {
                            LazyVStack(spacing: 2) {
                                ForEach(model.visible) { crate in
                                    CrateRow(crate: crate, toggle: { model.toggle(crate.id) })
                                }
                            }
                            .padding(Theme.Spacing.xs)
                        }
                    }
                }
                .background(Theme.surface, in: RoundedRectangle(cornerRadius: Theme.Radius.medium))
                .clipShape(RoundedRectangle(cornerRadius: Theme.Radius.medium))
                .overlay(RoundedRectangle(cornerRadius: Theme.Radius.medium)
                    .strokeBorder(Theme.border))
            }
        }
    }

    // MARK: - footer

    private var footer: some View {
        VStack(alignment: .leading, spacing: 10) {
            if let banner = model.banner { BannerView(banner: banner) }

            switch model.phase {
            case .reading(let done, let total) where total > 0:
                WaveformProgress(done: done, total: total)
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
                    .foregroundStyle(Theme.textMuted)
                    .font(Theme.Font.body)
                Spacer()
                Button("Export Text…") { Task { await model.exportText() } }
                    .buttonStyle(SecondaryButtonStyle())
                    .disabled(!model.canConvert)
                    .help("Save the ticked crates as readable tracklists (.txt)")
                Button("Convert") { Task { await model.preflight() } }
                    .buttonStyle(PrimaryButtonStyle())
                    .keyboardShortcut(.defaultAction)
                    .disabled(!model.canConvert)
            }
        }
        .padding(Theme.Spacing.l)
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
            Text("Write to Serato?").font(Theme.Font.title)

            Text("Cue points and beatgrids are written **into the audio files "
                 + "themselves**. A “.bak” copy is made beside each one first.")
                .font(Theme.Font.body)
                .fixedSize(horizontal: false, vertical: true)

            Rectangle().fill(Theme.border).frame(height: 1)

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
            .font(Theme.Font.body)

            Text("Into \(destination.tildeAbbreviated)")
                .font(Theme.Font.caption).foregroundStyle(Theme.textMuted)
                .lineLimit(1).truncationMode(.head)

            HStack {
                Spacer()
                Button("Cancel", role: .cancel, action: cancel).keyboardShortcut(.cancelAction)
                    .buttonStyle(SecondaryButtonStyle())
                Button("Write", action: go).keyboardShortcut(.defaultAction)
                    .buttonStyle(PrimaryButtonStyle())
                    .disabled(counts.tracks == 0 && counts.playlists == 0)
            }
        }
        .foregroundStyle(Theme.text)
        .padding(20)
        .frame(width: 420)
        .background(Theme.surface)
    }

    @ViewBuilder private func row(_ label: String, _ value: String, note: Bool = false) -> some View {
        GridRow {
            Text(label).foregroundStyle(note ? Theme.warning : Theme.text)
            Text(value).monospacedDigit().gridColumnAlignment(.trailing)
        }
    }
}

// MARK: - pieces

/// The direction switch. It sits above the crate list because it decides what the paths mean.
/// Buttons rather than a segmented Picker so the selected segment can take the accent fill;
/// each one writes through the same binding the Picker used.
private struct DirectionBar: View {
    @EnvironmentObject var model: Converter

    var body: some View {
        let selection = Binding(get: { model.prefs.dir },
                                set: { d in Task { await model.setDirection(d) } })
        HStack(spacing: 2) {
            ForEach(Direction.allCases) { d in
                let selected = selection.wrappedValue == d
                Button(d.label) { selection.wrappedValue = d }
                    .buttonStyle(SegmentStyle(selected: selected))
            }
        }
        .padding(2)
        .background(Theme.surfaceRaised, in: RoundedRectangle(cornerRadius: Theme.Radius.medium))
        // VoiceOver gets the same segmented Picker this used to be.
        .accessibilityRepresentation {
            Picker("", selection: selection) {
                ForEach(Direction.allCases) { Text($0.label).tag($0) }
            }
            .pickerStyle(.segmented)
            .labelsHidden()
        }
        .disabled(model.phase.busy)
    }
}

private struct SegmentStyle: ButtonStyle {
    let selected: Bool

    func makeBody(configuration: Configuration) -> some View {
        Segment(configuration: configuration, selected: selected)
    }

    private struct Segment: View {
        let configuration: Configuration
        let selected: Bool
        @Environment(\.isEnabled) private var isEnabled

        private var fill: Color {
            if selected { return Theme.accent }
            return configuration.isPressed ? Theme.surfaceSelected : .clear
        }

        var body: some View {
            configuration.label
                .font(Theme.Font.label)
                .foregroundStyle(selected ? Theme.onAccent : Theme.text)
                .lineLimit(1)
                .frame(maxWidth: .infinity)
                .padding(.vertical, 6)
                .background(fill, in: RoundedRectangle(cornerRadius: Theme.Radius.small + 2))
                .contentShape(Rectangle())
                .opacity(isEnabled ? 1 : 0.4)
        }
    }
}

private struct PathSidebar: View {
    @EnvironmentObject var model: Converter

    var body: some View {
        VStack(alignment: .leading, spacing: Theme.Spacing.s) {
            HStack(spacing: Theme.Spacing.s) {
                Image(systemName: "music.note.list")
                    .foregroundStyle(Theme.textMuted)
                    .frame(width: 16)
                Text(model.source.tildeAbbreviated)
            }
            Image(systemName: "arrow.down")
                .font(Theme.Font.caption)
                .foregroundStyle(Theme.textMuted)
                .frame(width: 16)
            HStack(spacing: Theme.Spacing.s) {
                Color.clear.frame(width: 16, height: 1)
                Text(model.destination.tildeAbbreviated)
            }
            Button("Change…") { Panels.openSettings() }
                .controlSize(.small)
                .padding(.top, Theme.Spacing.s)
        }
        .font(Theme.Font.body)
        .lineLimit(1)
        .truncationMode(.head)
        .padding(Theme.Spacing.l)
    }
}

private struct SearchField: View {
    @Binding var query: String
    @FocusState.Binding var focused: Bool

    var body: some View {
        HStack(spacing: 6) {
            Image(systemName: "magnifyingglass").foregroundStyle(Theme.textMuted)
            TextField("Filter crates", text: $query)
                .textFieldStyle(.plain)
                .font(Theme.Font.body)
                .focused($focused)
                .onSubmit { focused = false }
            if !query.isEmpty {
                Button {
                    query = ""
                } label: {
                    Image(systemName: "xmark.circle.fill").foregroundStyle(Theme.textMuted)
                }
                .buttonStyle(.plain)
                .accessibilityLabel("Clear search")
            }
        }
        .padding(.horizontal, Theme.Spacing.s)
        .padding(.vertical, 7)
        .background(Theme.surfaceRaised, in: RoundedRectangle(cornerRadius: Theme.Radius.medium))
        .overlay(RoundedRectangle(cornerRadius: Theme.Radius.medium)
            .strokeBorder(focused ? Theme.accentText : .clear, lineWidth: 2))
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
        .font(Theme.Font.caption)
        .foregroundStyle(Theme.textMuted)
        .padding(.horizontal, Theme.Spacing.m)  // row padding + list inset, so the columns line up
        .padding(.vertical, 6)
    }
}

private struct CrateRow: View {
    let crate: Crate
    let toggle: () -> Void
    @State private var hovered = false

    private var fill: Color {
        if crate.isOn { return Theme.surfaceSelected }
        return hovered ? Theme.surfaceRaised : .clear
    }

    var body: some View {
        HStack(spacing: 10) {
            Toggle("", isOn: Binding(get: { crate.isOn }, set: { _ in toggle() }))
                .labelsHidden()
                .accessibilityLabel(crate.name)
                .frame(width: 20)
            Text(crate.name)
                .font(Theme.Font.body)
                .lineLimit(1)
                .truncationMode(.tail)
                .frame(maxWidth: .infinity, alignment: .leading)
            CountBadge(count: crate.tracks)
                .frame(width: 60, alignment: .trailing)
        }
        .padding(.horizontal, Theme.Spacing.s)
        .padding(.vertical, Theme.Spacing.xs)
        .background(fill, in: RoundedRectangle(cornerRadius: Theme.Radius.medium))
        .onHover { hovered = $0 }
    }
}

private struct BannerView: View {
    let banner: Banner

    var body: some View {
        let (icon, tint, text): (String, Color, String) = switch banner {
        case .success(let t): ("checkmark.circle.fill", Theme.success, t)
        case .warning(let t): ("exclamationmark.triangle.fill", Theme.warning, t)
        }
        return HStack(alignment: .firstTextBaseline, spacing: 8) {
            Image(systemName: icon).foregroundStyle(tint)
            Text(text).fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 0)
        }
        .font(Theme.Font.body)
        .padding(10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Theme.surfaceRaised, in: RoundedRectangle(cornerRadius: Theme.Radius.medium))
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
                    .foregroundStyle(Theme.textMuted)
                Text("No crates match “\(query)”").font(Theme.Font.title)
            } else {
                Image(systemName: "shippingbox")
                    .font(.system(size: 34))
                    .foregroundStyle(Theme.textMuted)
                Text("No crates to show").font(Theme.Font.title)
                Text("Drop your “_Serato_” folder here, or choose one with ⌘O.")
                    .font(Theme.Font.body)
                    .foregroundStyle(Theme.textMuted)
            }
        }
        .multilineTextAlignment(.center)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .overlay {
            if isEmptyLibrary {
                RoundedRectangle(cornerRadius: Theme.Radius.large)
                    .strokeBorder(Theme.controlBorder, style: StrokeStyle(lineWidth: 2, dash: [6, 4]))
                    .allowsHitTesting(false)
            }
        }
        .background(Theme.bg)
    }

    /// The only state where dropping a folder is the next step.
    private var isEmptyLibrary: Bool { !listing && query.isEmpty }
}

/// Determinate progress for .reading, drawn as a waveform that fills left to right.
private struct WaveformProgress: View {
    let done: Int
    let total: Int

    // ponytail: fixed decorative shape, not real audio.
    private static let heights: [CGFloat] = [
        0.35, 0.55, 0.8, 0.5, 0.65, 1.0, 0.7, 0.45, 0.6, 0.85, 0.55, 0.3,
        0.5, 0.75, 0.95, 0.6, 0.4, 0.7, 0.9, 0.65, 0.45, 0.8, 0.55, 0.35,
        0.6, 0.85, 1.0, 0.75, 0.5, 0.4, 0.65, 0.9, 0.7, 0.45, 0.3, 0.55,
        0.8, 0.6, 0.95, 0.7, 0.5, 0.35, 0.6, 0.75, 0.5, 0.4, 0.55, 0.3,
    ]

    private var fraction: CGFloat { min(1, max(0, CGFloat(done) / CGFloat(total))) }

    var body: some View {
        VStack(alignment: .leading, spacing: Theme.Spacing.xs) {
            Text("Reading tracks…").font(Theme.Font.body)
            bars(Theme.border)
                .overlay {
                    GeometryReader { g in
                        bars(Theme.waveform)
                            .mask(alignment: .leading) {
                                Rectangle().frame(width: g.size.width * fraction)
                            }
                    }
                }
                .frame(height: 28)
            Text("\(done) of \(total)")
                .font(Theme.Font.caption)
                .monospacedDigit()
                .foregroundStyle(Theme.textMuted)
        }
        // VoiceOver gets the same ProgressView this used to be, value included.
        .accessibilityRepresentation {
            ProgressView(value: Double(done), total: Double(total)) {
                Text("Reading tracks…")
            } currentValueLabel: {
                Text("\(done) of \(total)").monospacedDigit()
            }
        }
    }

    private func bars(_ color: Color) -> some View {
        HStack(alignment: .center, spacing: 2) {
            ForEach(Self.heights.indices, id: \.self) { i in
                Capsule()
                    .fill(color)
                    .frame(maxWidth: .infinity)
                    .frame(height: 28 * Self.heights[i])
            }
        }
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
