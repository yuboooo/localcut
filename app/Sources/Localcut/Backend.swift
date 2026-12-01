import Foundation

/// Runs the `localcut` command-line tool. The app holds no editing logic of its own: it sends intents and reads
/// back JSON (see src/localcut/app_api.py).
enum Backend {
    struct Failure: LocalizedError {
        let message: String
        var errorDescription: String? { message }
    }

    /// The user's login-shell PATH — GUI apps start with a minimal PATH that lacks Homebrew, ~/.local/bin, etc.
    static let environment: [String: String] = {
        var env = ProcessInfo.processInfo.environment
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/bin/zsh")
        p.arguments = ["-lic", "printf %s \"$PATH\""]
        let out = Pipe()
        p.standardOutput = out
        p.standardError = Pipe()
        p.standardInput = FileHandle.nullDevice
        if (try? p.run()) != nil {
            p.waitUntilExit()
            let path = String(data: out.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? ""
            if !path.isEmpty { env["PATH"] = path }
        }
        let home = NSHomeDirectory()
        env["PATH"] = [env["PATH"] ?? "", "\(home)/.local/bin", "/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin"]
            .filter { !$0.isEmpty }.joined(separator: ":")
        env["PYTHONUNBUFFERED"] = "1"
        return env
    }()

    static var executable: String {
        if let e = ProcessInfo.processInfo.environment["LOCALCUT_BIN"], FileManager.default.isExecutableFile(atPath: e) { return e }
        let home = NSHomeDirectory()
        for c in ["\(home)/.local/bin/localcut", "/opt/homebrew/bin/localcut", "/usr/local/bin/localcut"]
        where FileManager.default.isExecutableFile(atPath: c) { return c }
        for dir in (environment["PATH"] ?? "").split(separator: ":") {
            let c = "\(dir)/localcut"
            if FileManager.default.isExecutableFile(atPath: c) { return c }
        }
        return "localcut"
    }

    /// Holds the running process so task cancellation can stop it.
    final class ProcBox: @unchecked Sendable {
        private let lock = NSLock()
        private var proc: Process?
        private var cancelled = false
        func set(_ p: Process) -> Bool { lock.lock(); defer { lock.unlock() }; proc = p; return !cancelled }
        func cancel() { lock.lock(); cancelled = true; let p = proc; lock.unlock(); if p?.isRunning == true { p?.terminate() } }
    }

    /// Run `localcut <args>` and return stdout. Throws with the tool's own error message.
    /// Cancelling the calling task terminates the process.
    static func run(_ args: [String], stdin: Data? = nil, cwd: String? = nil) async throws -> Data {
        let box = ProcBox()
        return try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation { cont in
                DispatchQueue.global(qos: .userInitiated).async {
                    let p = Process()
                    p.executableURL = URL(fileURLWithPath: executable)
                    p.arguments = args
                    p.environment = environment
                    if let cwd { p.currentDirectoryURL = URL(fileURLWithPath: cwd) }
                    let out = Pipe(), err = Pipe(), inp = Pipe()
                    p.standardOutput = out
                    p.standardError = err
                    p.standardInput = stdin == nil ? FileHandle.nullDevice : inp
                    guard box.set(p) else { cont.resume(throwing: CancellationError()); return }
                    do { try p.run() } catch {
                        cont.resume(throwing: Failure(message: "Could not start localcut (\(executable)). Is it installed? \(error.localizedDescription)"))
                        return
                    }
                    if let stdin {
                        inp.fileHandleForWriting.write(stdin)
                        try? inp.fileHandleForWriting.close()
                    }
                    // read both pipes concurrently (a full stderr pipe would otherwise block the child)
                    let errData = ReadBuffer()
                    let g = DispatchGroup()
                    g.enter(); DispatchQueue.global().async { errData.data = err.fileHandleForReading.readDataToEndOfFile(); g.leave() }
                    let outData = out.fileHandleForReading.readDataToEndOfFile()
                    p.waitUntilExit()
                    g.wait()
                    if p.terminationReason == .uncaughtSignal { cont.resume(throwing: CancellationError()); return }
                    if let e = try? JSONDecoder().decode(ErrorReply.self, from: outData) {
                        cont.resume(throwing: Failure(message: e.error)); return
                    }
                    if p.terminationStatus != 0 {
                        let tail = String(data: errData.data, encoding: .utf8)?.split(separator: "\n").suffix(4).joined(separator: "\n") ?? ""
                        cont.resume(throwing: Failure(message: tail.isEmpty ? "localcut \(args.first ?? "") failed" : tail)); return
                    }
                    cont.resume(returning: outData)
                }
            }
        } onCancel: { box.cancel() }
    }

    final class ReadBuffer: @unchecked Sendable { var data = Data() }

    static func json<T: Decodable>(_ type: T.Type, _ args: [String], stdin: Data? = nil) async throws -> T {
        let data = try await run(args, stdin: stdin)
        do { return try JSONDecoder().decode(T.self, from: data) } catch {
            throw Failure(message: "Unexpected reply from localcut: \(error)")
        }
    }

    /// Long-running command with live output, as whole lines in order. Ends with the exit status.
    enum Event: Sendable { case line(String), exit(Int32) }

    static func stream(_ args: [String], cwd: String?) -> AsyncStream<Event> {
        AsyncStream { continuation in
            let p = Process()
            p.executableURL = URL(fileURLWithPath: executable)
            p.arguments = args
            p.environment = environment
            if let cwd { p.currentDirectoryURL = URL(fileURLWithPath: cwd) }
            let out = Pipe()
            p.standardOutput = out
            p.standardError = out
            p.standardInput = FileHandle.nullDevice
            let pending = ReadBuffer()                       // partial line carried between chunks
            let serial = DispatchQueue(label: "localcut.stream")
            out.fileHandleForReading.readabilityHandler = { h in
                let d = h.availableData
                serial.sync {
                    guard !d.isEmpty else { return }
                    pending.data.append(d)
                    while let nl = pending.data.firstIndex(where: { $0 == 10 || $0 == 13 }) {
                        let lineData = pending.data[pending.data.startIndex..<nl]
                        pending.data.removeSubrange(pending.data.startIndex...nl)
                        if let line = String(data: lineData, encoding: .utf8), !line.isEmpty { continuation.yield(.line(line)) }
                    }
                }
            }
            p.terminationHandler = { proc in
                out.fileHandleForReading.readabilityHandler = nil
                serial.sync {
                    if let rest = String(data: pending.data, encoding: .utf8), !rest.isEmpty { continuation.yield(.line(rest)) }
                }
                continuation.yield(.exit(proc.terminationStatus))
                continuation.finish()
            }
            continuation.onTermination = { reason in
                if case .cancelled = reason, p.isRunning { p.terminate() }
            }
            do { try p.run() } catch { continuation.yield(.exit(-1)); continuation.finish() }
        }
    }
}
