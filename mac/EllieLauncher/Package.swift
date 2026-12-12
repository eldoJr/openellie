// swift-tools-version: 6.0
import PackageDescription

// Ellie for the Mac desktop: a panel you summon with Option-Space, like Spotlight.
// It reuses EllieKit (the iPhone app's tested client and conversation logic) and talks to
// the brain on this Mac at 127.0.0.1. Built into ~/Applications by scripts/build-launcher.sh.
let package = Package(
    name: "EllieLauncher",
    platforms: [.macOS(.v15)],
    dependencies: [.package(path: "../../ios/EllieKit")],
    targets: [
        .executableTarget(
            name: "EllieLauncher",
            dependencies: [.product(name: "EllieKit", package: "EllieKit")]
        )
    ]
)
