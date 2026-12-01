// swift-tools-version: 6.0
// localcut — native Mac app. Build: app/build.sh  (→ app/build/localcut.app)
import PackageDescription

let package = Package(
    name: "Localcut",
    platforms: [.macOS("26.0")],
    targets: [
        .executableTarget(
            name: "Localcut",
            path: "Sources/Localcut",
            swiftSettings: [.swiftLanguageMode(.v5)]
        ),
    ]
)
