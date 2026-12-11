// swift-tools-version: 6.0
import PackageDescription

// All app logic lives here so it can be tested on the Mac with `swift test`.
// The iOS app target only adds screens, the camera, voice and Face ID.
let package = Package(
    name: "EllieKit",
    platforms: [.iOS(.v18), .macOS(.v15)],
    products: [
        .library(name: "EllieKit", targets: ["EllieKit"])
    ],
    targets: [
        .target(name: "EllieKit"),
        .testTarget(name: "EllieKitTests", dependencies: ["EllieKit"]),
    ]
)
