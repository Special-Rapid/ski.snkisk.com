// swift-tools-version: 6.0
import PackageDescription

let package = Package(
    name: "SkiMotionArchive",
    platforms: [.iOS(.v16), .macOS(.v13)],
    products: [.library(name: "SkiMotionArchive", targets: ["SkiMotionArchive"])],
    dependencies: [
        .package(url: "https://github.com/weichsel/ZIPFoundation.git", exact: "0.9.21")
    ],
    targets: [
        .target(name: "SkiMotionArchive", dependencies: ["ZIPFoundation"], path: "SkiMotion/Export"),
        .executableTarget(name: "ArchiveChecks", dependencies: ["SkiMotionArchive"], path: "Tests/ArchiveChecks")
    ]
)
