// swift-tools-version: 5.9
import PackageDescription

// The .app bundle around this executable is assembled by build.sh — SwiftPM only
// builds the binary. Open this file in Xcode to get a project.
let package = Package(
    name: "Cratebridge",
    platforms: [.macOS(.v13)],  // .dropDestination(for:) is 13+
    targets: [.executableTarget(name: "Cratebridge", path: "Sources/Cratebridge")]
)
