// Read the beta seed once. Keep it out of files, arguments, logs and the environment.
// Sparkle still produces both signatures. Verify with only the pinned public key.
import CryptoKit
import Foundation
import Security

enum Failure: Error {
    case keychain(OSStatus), invalidKey, invalidSignature, toolFailed
}

func betaSeed() throws -> Data {
    // Same service and account as Sparkle 2.11 generate_keys.
    var item: CFTypeRef?
    let status = SecItemCopyMatching([
        kSecClass: kSecClassGenericPassword,
        kSecAttrService: "https://sparkle-project.org",
        kSecAttrAccount: "dev.localcut.beta",
        kSecAttrProtocol: kSecAttrProtocolSSH,
        kSecReturnData: true
    ] as CFDictionary, &item)
    guard status == errSecSuccess else { throw Failure.keychain(status) }
    guard let data = item as? Data else { throw Failure.invalidKey }
    return data
}

func run(_ executable: String, _ args: [String], input: Data? = nil) throws -> String {
    let process = Process(), stdin = Pipe(), stdout = Pipe()
    process.executableURL = URL(fileURLWithPath: executable)
    process.arguments = args
    process.standardInput = stdin
    process.standardOutput = stdout
    try process.run()
    if let input { try stdin.fileHandleForWriting.write(contentsOf: input) }
    try stdin.fileHandleForWriting.close()
    let output = stdout.fileHandleForReading.readDataToEndOfFile()
    process.waitUntilExit()
    guard process.terminationStatus == 0 else { throw Failure.toolFailed }
    return String(decoding: output, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines)
}

func sign() throws {
    let args = CommandLine.arguments
    guard args.count == 7, !FileManager.default.fileExists(atPath: "-"),
          let publicBytes = Data(base64Encoded: args[2]) else { throw Failure.invalidKey }
    let pinned = try Curve25519.Signing.PublicKey(rawRepresentation: publicBytes)
    let encoded = try args[1] == "beta" ? betaSeed() : Data(contentsOf: URL(fileURLWithPath: args[1]))
    guard let seed = Data(base64Encoded: encoded, options: .ignoreUnknownCharacters),
          try Curve25519.Signing.PrivateKey(rawRepresentation: seed).publicKey.rawRepresentation == publicBytes
    else { throw Failure.invalidKey }
    let input = seed.base64EncodedData() + Data([10])
    let tool = args[3], image = args[4], feed = args[5], version = args[6]
    let flags = ["--ed-key-file", "-", "-p"]
    let sig = try run(tool, flags + [image], input: input)
    guard let signature = Data(base64Encoded: sig),
          pinned.isValidSignature(signature, for: try Data(contentsOf: URL(fileURLWithPath: image), options: .mappedIfSafe))
    else { throw Failure.invalidSignature }
    _ = try run("/usr/bin/python3", ["packaging/feed.py", image, sig, version])
    _ = try run(tool, flags + [feed], input: input)
    // Validate Sparkle 2.11's embedded trailer and the exact bytes preceding it.
    let xml = try Data(contentsOf: URL(fileURLWithPath: feed))
    let marker = Data("<!-- sparkle-signatures:\nedSignature: ".utf8)
    guard let split = xml.range(of: marker, options: .backwards) else { throw Failure.invalidSignature }
    let trailer = String(decoding: xml[split.upperBound...], as: UTF8.self).components(separatedBy: "\n")
    guard trailer.count == 4, trailer[3].isEmpty, trailer[2] == "-->", trailer[1] == "length: \(split.lowerBound)",
          let feedSignature = Data(base64Encoded: trailer[0]),
          pinned.isValidSignature(feedSignature, for: xml.prefix(split.lowerBound))
    else { throw Failure.invalidSignature }
}

do { try sign() } catch {
    fputs("Update signing or verification failed: \(error)\n", stderr)
    exit(1)
}
