// swift-tools-version: 6.0
import PackageDescription

// A tiny Mac helper app that reads calendars and contacts through Apple's frameworks, so
// macOS asks "Ellie Helper wants access to your calendars" and Ellie never needs your
// Google password or tokens. The brain runs it with `open -W` and reads JSON from it.
let package = Package(
    name: "EllieHelper",
    platforms: [.macOS(.v14)],
    targets: [
        .executableTarget(name: "EllieHelper")
    ]
)
