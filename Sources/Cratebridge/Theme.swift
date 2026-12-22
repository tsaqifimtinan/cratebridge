import SwiftUI
import AppKit

/// Design tokens for Cratebridge. Colors follow the system appearance.
enum Theme {
    // MARK: Colors (dark / light)

    static let bgNS            = dynamicNS(dark: 0x1A1A27, light: 0xF4F5FA)
    static let bg              = Color(nsColor: bgNS)
    static let surface         = dynamic(dark: 0x22233A, light: 0xFFFFFF)
    static let surfaceRaised   = dynamic(dark: 0x2C2E48, light: 0xE9EBF5)
    static let surfaceSelected = dynamic(dark: 0x363955, light: 0xDDE0EF)
    static let border          = dynamic(dark: 0x363955, light: 0xD3D6E8)
    static let controlBorder   = dynamic(dark: 0x7D80A6, light: 0x6F7294)
    static let text            = dynamic(dark: 0xFFFFFF, light: 0x1A1A27)
    static let textMuted       = dynamic(dark: 0xB4B6D0, light: 0x50536F)
    static let accent          = dynamic(dark: 0x0A6FD6, light: 0x0A6FD6)
    static let onAccent        = Color.white
    static let accentText      = dynamic(dark: 0x5CB0FF, light: 0x0A62BD)
    static let waveform        = dynamic(dark: 0xA9A6E8, light: 0x5550B8)
    static let success         = dynamic(dark: 0x4CD98A, light: 0x136C3B)
    static let warning         = dynamic(dark: 0xFFB454, light: 0x8A4F00)
    static let danger          = dynamic(dark: 0xFF8A82, light: 0xB3261E)

    // MARK: Radius

    enum Radius {
        static let small: CGFloat = 4
        static let medium: CGFloat = 8
        static let large: CGFloat = 16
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
                .foregroundStyle(Theme.onAccent)
                .padding(.horizontal, Theme.Spacing.l)
                .padding(.vertical, Theme.Spacing.s)
                .background(Theme.accent, in: RoundedRectangle(cornerRadius: Theme.Radius.medium))
                .overlay(
                    RoundedRectangle(cornerRadius: Theme.Radius.medium)
                        .fill(Color.black.opacity(configuration.isPressed ? 0.2 : 0))
                )
                .opacity(isEnabled ? 1 : 0.4)
                .contentShape(RoundedRectangle(cornerRadius: Theme.Radius.medium))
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
                .foregroundStyle(Theme.text)
                .padding(.horizontal, Theme.Spacing.l)
                .padding(.vertical, Theme.Spacing.s)
                .background(
                    configuration.isPressed ? Theme.surfaceSelected : Theme.surfaceRaised,
                    in: RoundedRectangle(cornerRadius: Theme.Radius.medium)
                )
                .overlay(
                    RoundedRectangle(cornerRadius: Theme.Radius.medium)
                        .strokeBorder(Theme.controlBorder, lineWidth: 1)
                )
                .opacity(isEnabled ? 1 : 0.4)
                .contentShape(RoundedRectangle(cornerRadius: Theme.Radius.medium))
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
