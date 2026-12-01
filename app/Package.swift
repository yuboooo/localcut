// swift-tools-version: 6.0
// localcut — native Mac app. Build: app/build.sh  (→ app/build/localcut.app)
import PackageDescription

let package = Package(
    name: "Localcut",
    platforms: [.macOS("26.0")],
    dependencies: [
        .package(url: "https://github.com/migueldeicaza/SwiftTerm", from: "1.2.0"),
    ],
    targets: [
        .executableTarget(
            name: "Localcut",
            dependencies: [.product(name: "SwiftTerm", package: "SwiftTerm")],
            path: "Sources/Localcut",
            swiftSettings: [.swiftLanguageMode(.v5)]
        ),
    ]
)
