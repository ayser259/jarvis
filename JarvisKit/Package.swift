// swift-tools-version: 6.2
import PackageDescription

// Built here in the strictest setting the apps use (Swift 6, MainActor by default),
// so the vendored file compiles in every one of them.
let strict: [SwiftSetting] = [.swiftLanguageMode(.v6), .defaultIsolation(MainActor.self)]

let package = Package(
    name: "JarvisKit",
    platforms: [.macOS(.v14), .iOS(.v17), .watchOS(.v10)],
    products: [.library(name: "JarvisKit", targets: ["JarvisKit"])],
    targets: [
        .target(name: "JarvisKit", swiftSettings: strict),
        .testTarget(name: "JarvisKitTests", dependencies: ["JarvisKit"], swiftSettings: [.swiftLanguageMode(.v6)]),
    ]
)
