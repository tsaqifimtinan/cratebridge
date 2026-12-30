import SwiftUI
import AppKit

/// Design tokens for Cratebridge. Colors follow the system appearance.
enum Theme {
    // MARK: Colors (dark / light)

    static let bgNS            = dynamicNS(dark: 0x141413, light: 0xF3F2EE)
    static let bg              = Color(nsColor: bgNS)
    static let surface         = dynamic(dark: 0x1C1C1A, light: 0xFAF9F6)
    static let surfaceRaised   = dynamic(dark: 0x252523, light: 0xE8E6E0)
    static let surfaceSelected = dynamic(dark: 0x31312E, light: 0xDCDAD2)
    static let border          = dynamic(dark: 0x34342F, light: 0xD6D3CA)
    static let controlBorder   = dynamic(dark: 0x7A7870, light: 0x77746A)
    static let text            = dynamic(dark: 0xEDEBE6, light: 0x1A1A18)
    static let textMuted       = dynamic(dark: 0xA8A69E, light: 0x57554F)
    static let accent          = dynamic(dark: 0xEDEBE6, light: 0x1A1A18)
    static let onAccent        = dynamic(dark: 0x141413, light: 0xF3F2EE)
    static let accentText      = dynamic(dark: 0xEDEBE6, light: 0x1A1A18)
    static let waveform        = dynamic(dark: 0xEDEBE6, light: 0x1A1A18)
    static let success         = dynamic(dark: 0x86C79C, light: 0x1F6B3F)
    static let warning         = dynamic(dark: 0xE2AE62, light: 0x80500A)
    static let danger          = dynamic(dark: 0xF08C82, light: 0xA2312A)

    // MARK: Radius

    enum Radius {
        static let small: CGFloat = 2
        static let medium: CGFloat = 4
        static let large: CGFloat = 8
    }

    // MARK: Spacing

    enum Spacing {
        static let xs: CGFloat = 4
        static let s: CGFloat = 8
        static let m: CGFloat = 12
        static let l: CGFloat = 16
        static let xl: CGFloat = 24
        static let xxl: CGFloat = 32
    }

    // MARK: Type

    enum Font {
        // ponytail: system font for now; swap the body of `font` to change typeface everywhere.
        static func font(_ size: CGFloat, _ weight: SwiftUI.Font.Weight = .regular) -> SwiftUI.Font {
            .system(size: size, weight: weight)
        }
        static let title   = font(18, .semibold)
        static let body    = font(13)
        static let label   = font(13, .medium)
        static let caption = font(11)
        static let badge   = font(11, .semibold)
    }

    private static func dynamic(dark: UInt32, light: UInt32) -> Color {
        Color(nsColor: dynamicNS(dark: dark, light: light))
    }

    private static func dynamicNS(dark: UInt32, light: UInt32) -> NSColor {
        NSColor(name: nil) { appearance in
            let isDark = appearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua
            return rgb(isDark ? dark : light)
        }
    }

    private static func rgb(_ hex: UInt32) -> NSColor {
        NSColor(srgbRed: CGFloat((hex >> 16) & 0xFF) / 255,
                green: CGFloat((hex >> 8) & 0xFF) / 255,
                blue: CGFloat(hex & 0xFF) / 255,
                alpha: 1)
    }
}

// MARK: - Button styles

struct PrimaryButtonStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        StyledLabel(configuration: configuration)
    }

    private struct StyledLabel: View {
        let configuration: Configuration
        @Environment(\.isEnabled) private var isEnabled

        var body: some View {
            configuration.label
                .font(Theme.Font.label)
                .textCase(.uppercase)
                .foregroundStyle(Theme.onAccent)
                .padding(.horizontal, Theme.Spacing.l)
                .padding(.vertical, Theme.Spacing.s)
                .background(Theme.accent, in: Capsule())
                .overlay(
                    Capsule()
                        .fill(Theme.bg.opacity(configuration.isPressed ? 0.2 : 0))
                )
                .opacity(isEnabled ? 1 : 0.4)
                .contentShape(Capsule())
        }
    }
}

struct SecondaryButtonStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        StyledLabel(configuration: configuration)
    }

    private struct StyledLabel: View {
        let configuration: Configuration
        @Environment(\.isEnabled) private var isEnabled

        var body: some View {
            configuration.label
                .font(Theme.Font.label)
                .textCase(.uppercase)
                .foregroundStyle(Theme.text)
                .padding(.horizontal, Theme.Spacing.l)
                .padding(.vertical, Theme.Spacing.s)
                .background(
                    configuration.isPressed ? Theme.surfaceSelected : Theme.surfaceRaised,
                    in: Capsule()
                )
                .overlay(
                    Capsule()
                        .strokeBorder(Theme.controlBorder, lineWidth: 1)
                )
                .opacity(isEnabled ? 1 : 0.4)
                .contentShape(Capsule())
        }
    }
}

// MARK: - Checkbox

/// Flat 15pt checkbox. Shadows SwiftUI's own CheckboxToggleStyle inside this module;
/// `.checkbox` still means the system one.
struct CheckboxToggleStyle: ToggleStyle {
    /// Custom styles get the label even under .labelsHidden(), so it's opt-in.
    var showsLabel = false

    func makeBody(configuration: Configuration) -> some View {
        Box(configuration: configuration, showsLabel: showsLabel)
    }

    private struct Box: View {
        let configuration: Configuration
        let showsLabel: Bool
        @State private var hovered = false

        var body: some View {
            let shape = RoundedRectangle(cornerRadius: Theme.Radius.small)
            // A Button inside keeps it focusable and Space-toggleable from the keyboard.
            Button { configuration.isOn.toggle() } label: {
                HStack(spacing: Theme.Spacing.s) {
                    ZStack {
                        if configuration.isOn {
                            shape.fill(Theme.accent)
                            Image(systemName: "checkmark")
                                .font(.system(size: 9, weight: .semibold))
                                .foregroundStyle(Theme.onAccent)
                        } else {
                            shape.strokeBorder(Theme.controlBorder.opacity(hovered ? 1 : 0.6),
                                               lineWidth: 1)
                        }
                    }
                    .frame(width: 15, height: 15)
                    .contentShape(shape)
                    if showsLabel { configuration.label.contentShape(Rectangle()) }
                }
            }
            .buttonStyle(.plain)
            .onHover { hovered = $0 }
            .animation(.easeOut(duration: 0.1), value: configuration.isOn)
            .animation(.easeOut(duration: 0.1), value: hovered)
            // VoiceOver sees a native checkbox, so it reads checked / unchecked.
            .accessibilityRepresentation {
                Toggle(isOn: configuration.$isOn) { configuration.label }
                    .toggleStyle(.checkbox)
            }
        }
    }
}

// MARK: - CountBadge

struct CountBadge: View {
    let count: Int

    var body: some View {
        Text(count, format: .number)
            .font(Theme.Font.badge)
            .monospacedDigit()
            .foregroundStyle(Theme.textMuted)
            .padding(.horizontal, Theme.Spacing.s)
            .padding(.vertical, 2)
            .background(Theme.surfaceRaised, in: Capsule())
    }
}
