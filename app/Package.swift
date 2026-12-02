// swift-tools-version: 6.0
// localcut — native Mac app + the film engine shared by the app's preview, its export and `localcut render`.
// Build: app/build.sh  (→ app/build/localcut.app, with localcut-engine inside)
import PackageDescription

let package = Package(
    name: "Localcut",
    platforms: [.macOS("26.0")],
    products: [
        .library(name: "LocalcutEngine", targets: ["LocalcutEngine"]),
        .executable(name: "localcut-engine", targets: ["localcut-engine"]),
    ],
    dependencies: [
        .package(url: "https://github.com/migueldeicaza/SwiftTerm", from: "1.2.0"),
    ],
    targets: [
        // one engine: builds the composition (picture, colour, graphics, subtitles, sound) and exports it
        .target(
            name: "LocalcutEngine",
            path: "Sources/LocalcutEngine",
            swiftSettings: [.swiftLanguageMode(.v5)]
        ),
        // command line: `localcut render` (and agents) export through this — same engine as the app
        .executableTarget(
            name: "localcut-engine",
            dependencies: ["LocalcutEngine"],
            path: "Sources/localcut-engine",
            swiftSettings: [.swiftLanguageMode(.v5)]
        ),
        .executableTarget(
            name: "Localcut",
            dependencies: ["LocalcutEngine", .product(name: "SwiftTerm", package: "SwiftTerm")],
            path: "Sources/Localcut",
            swiftSettings: [.swiftLanguageMode(.v5)]
        ),
    ]
)
