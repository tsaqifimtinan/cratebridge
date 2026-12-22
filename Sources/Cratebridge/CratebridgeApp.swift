import SwiftUI
import AppKit

let helpURL = URL(string: "https://github.com/tsaqifimtinan/djconversionprogram")!

let links = [("GitHub", "https://github.com/tsaqifimtinan/djconversionprogram"),
             ("Instagram", "https://instagram.com/r.enno__"),
             ("SoundCloud", "https://soundcloud.com/rennomusic")]

@main
struct CratebridgeApp: App {
    @StateObject private var model = Converter()

    var body: some Scene {
        WindowGroup("Cratebridge") {
            ContentView().environmentObject(model)
        }
        .windowStyle(.hiddenTitleBar)
        .commands { menus }

        // A plain Window rather than the Settings scene: that scene ignores
        // .hiddenTitleBar, while this one keeps the three window buttons.
        Window("Settings", id: settingsWindowID) {
            SettingsView().environmentObject(model)
        }
        .windowStyle(.hiddenTitleBar)
        .windowResizability(.contentSize)   // width is pinned, height can grow
    }

    @CommandsBuilder private var menus: some Commands {
        CommandGroup(replacing: .appInfo) {
            Button("About Cratebridge") { showAbout() }
        }
        // Replaces the item the Settings scene used to provide.
        CommandGroup(replacing: .appSettings) { SettingsMenuButton() }
        // Single-window app — "New Window" would only confuse.
        CommandGroup(replacing: .newItem) {}

        CommandGroup(after: .newItem) {
            Button("Open Serato Folder…") {
                if let path = Panels.chooseFolder(title: "Choose your “_Serato_” folder",
                                                  start: model.prefs.paths.serato) {
                    Task { await model.setSerato(path) }
                }
            }
            .keyboardShortcut("o")

            // Named for the forward direction, but it picks the same file either way —
            // in reverse that XML is the source, so the crate list has to refollow it.
            Button(model.prefs.dir == .rekordboxToSerato ? "Choose XML…" : "Export XML…") {
                if let path = Panels.chooseOutput(start: model.prefs.paths.output) {
                    Task { await model.setOutputAndReload(path) }
                }
            }
            .keyboardShortcut("e")

            Divider()

            Button("Reload Crates") { Task { await model.reload() } }
                .keyboardShortcut("r")
                .disabled(model.phase.busy)

            Button("Export Crates as Text…") { Task { await model.exportText() } }
                .keyboardShortcut("e", modifiers: [.command, .shift])
                .disabled(!model.canConvert)
        }

        CommandGroup(after: .pasteboard) {
            Divider()
            Button("Select All Crates") { model.setAll(true) }
                .keyboardShortcut("a")
                .disabled(model.crates.isEmpty)
            Button("Deselect All Crates") { model.setAll(false) }
                .keyboardShortcut("a", modifiers: [.command, .shift])
                .disabled(model.crates.isEmpty)
            Divider()
            Button("Find Crate…") { model.focusSearchToken += 1 }
                .keyboardShortcut("f")
                .disabled(model.crates.isEmpty)
        }

        CommandGroup(replacing: .help) {
            Button("Cratebridge Help") { NSWorkspace.shared.open(helpURL) }
        }
    }

    /// The standard AppKit panel — it picks up the name, version and icon straight
    /// from the bundle, so there is no second place to rebrand.
    private func showAbout() {
        let credits = NSMutableAttributedString(
            string: "Crates, hot cues and beatgrids, converted for rekordbox.\nby Renno\n\n",
            attributes: [.font: NSFont.systemFont(ofSize: 11),
                         .foregroundColor: NSColor.secondaryLabelColor])
        for (i, (name, url)) in links.enumerated() {
            if i > 0 { credits.append(NSAttributedString(string: "   ")) }
            credits.append(NSAttributedString(string: name, attributes: [
                .link: url, .font: NSFont.systemFont(ofSize: 11)]))
        }
        NSApp.activate(ignoringOtherApps: true)
        NSApp.orderFrontStandardAboutPanel(options: [.credits: credits])
    }
}

private let settingsWindowID: String = "settings"

/// A View of its own because openWindow is only readable from the environment.
private struct SettingsMenuButton: View {
    @Environment(\.openWindow) private var openWindow

    var body: some View {
        Button("Settings…") { openWindow(id: settingsWindowID) }
            .keyboardShortcut(",")
    }
}

struct SettingsView: View {
    @EnvironmentObject var model: Converter
    @AppStorage(textDetailsKey) private var textDetails = true

    private var custom: Bool { model.prefs.mode == "custom" }

    private var divider: some View { Theme.border.frame(height: 1) }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Picker("Folders:", selection: Binding(get: { model.prefs.mode },
                                                  set: { m in Task { await model.setMode(m) } })) {
                Text("Default locations").tag("default")
                Text("Custom").tag("custom")
            }
            .pickerStyle(.radioGroup)
            .horizontalRadioGroupLayout()
            .padding(.vertical, Theme.Spacing.m)
            divider

            LabeledContent("Serato folder:") {
                pathRow(model.prefs.paths.serato) {
                    if let p = Panels.chooseFolder(title: "Choose your “_Serato_” folder",
                                                  start: model.prefs.paths.serato) {
                        Task { await model.setSerato(p) }
                    }
                }
            }
            .padding(.vertical, Theme.Spacing.m)
            divider

            LabeledContent("rekordbox XML:") {
                pathRow(model.prefs.paths.output) {
                    if let p = Panels.chooseOutput(start: model.prefs.paths.output) {
                        Task { await model.setOutputAndReload(p) }
                    }
                }
            }
            .padding(.vertical, Theme.Spacing.m)
            divider

            Toggle("Include BPM, key and length in text exports", isOn: $textDetails)
                .toggleStyle(CheckboxToggleStyle(showsLabel: true))
                .padding(.vertical, Theme.Spacing.m)
            divider

            Text("Default locations use ~/Music/_Serato_ and ~/Music/rekordbox.xml. "
               + "Serato to rekordbox merges into that XML, keeping a .bak of the previous one. "
               + "rekordbox to Serato writes cues into the audio files, keeping a .bak of each.")
                .font(Theme.Font.body)
                .foregroundStyle(Theme.textMuted)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.vertical, Theme.Spacing.m)
        }
        // ponytail: a hand-built group, not Form(.grouped): macOS ignores
        // .listRowBackground there, so its section fill can't take Theme.surface.
        .padding(.horizontal, Theme.Spacing.l)
        .background(Theme.surface, in: RoundedRectangle(cornerRadius: Theme.Radius.medium))
        .overlay(RoundedRectangle(cornerRadius: Theme.Radius.medium)
            .strokeBorder(Theme.border, lineWidth: 1))
        .padding([.horizontal, .bottom], Theme.Spacing.xl)
        .padding(.top, Theme.Spacing.s)  // the title bar safe area already clears the traffic lights
        .font(Theme.Font.body)
        .foregroundStyle(Theme.text)
        .tint(Theme.accent)
        // Lets zoom grow the window taller; the width stays pinned at 480.
        .frame(maxHeight: .infinity, alignment: .top)
        .background(Theme.bg.ignoresSafeArea())
        .frame(width: 480)
    }

    private func pathRow(_ path: String, choose: @escaping () -> Void) -> some View {
        HStack {
            Text(path.tildeAbbreviated)
                .lineLimit(1)
                .truncationMode(.head)
                .help(path)
                .foregroundStyle(custom ? Theme.text : Theme.textMuted)
            Spacer()
            Button("Choose…", action: choose)
                .buttonStyle(SecondaryButtonStyle())
                .disabled(!custom)
        }
    }
}
