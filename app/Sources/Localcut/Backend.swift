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
        #if LOCALCUT_DMG
        env["PATH"] = packagedPath + ":" + (env["PATH"] ?? "")
        #endif
        env["PYTHONUNBUFFERED"] = "1"
        return env
    }()

    #if LOCALCUT_DMG
    static let packagedBin = Bundle.main.resourceURL!.appendingPathComponent("bin").path
    static let packagedPath = packagedBin + ":" + Bundle.main.executableURL!.deletingLastPathComponent().path
    #endif

    static var executable: String {
        #if LOCALCUT_DMG
        return packagedBin + "/localcut"
        #else
        if let e = ProcessInfo.processInfo.environment["LOCALCUT_BIN"], FileManager.default.isExecutableFile(atPath: e) { return e }
        let home = NSHomeDirectory()
        for c in ["\(home)/.local/bin/localcut", "/opt/homebrew/bin/localcut", "/usr/local/bin/localcut"]
        where FileManager.default.isExecutableFile(atPath: c) { return c }
        for dir in (environment["PATH"] ?? "").split(separator: ":") {
            let c = "\(dir)/localcut"
            if FileManager.default.isExecutableFile(atPath: c) { return c }
        }
        return "localcut"
        #endif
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
                    // Cancellation between registration and launch can miss a process that did not exist yet.
                    if !box.set(p), p.isRunning { p.terminate() }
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

/// One resident `localcut app serve` process for the app's lifetime (restarted if it dies). Requests are JSON
/// lines with an id; replies come back by id. This removes Python start-up, imports and media probes from every
/// edit (≈600 ms → ≈40 ms per save on an 80-shot film).
actor BackendServer {
    static let shared = BackendServer()

    private struct Request: Encodable { let id: Int; let method: String; let args: [String: JSON] }
    private var proc: Process?
    private var input: FileHandle?
    private var updating = false
    private var nextID = 1
    private var waiting: [Int: CheckedContinuation<Data, Error>] = [:]

    private func ensureRunning() throws {
        guard !updating else { throw Backend.Failure(message: "Installing a software update.") }
        if let p = proc, p.isRunning { return }
        let p = Process()
        p.executableURL = URL(fileURLWithPath: Backend.executable)
        p.arguments = ["app", "serve"]
        p.environment = Backend.environment
        let inPipe = Pipe(), outPipe = Pipe()
        p.standardInput = inPipe
        p.standardOutput = outPipe
        // back-end diagnostics: ~/Library/Logs/localcut/serve.log (overwritten each launch)
        let logDir = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Logs/localcut")
        try? FileManager.default.createDirectory(at: logDir, withIntermediateDirectories: true)
        let logURL = logDir.appendingPathComponent("serve.log")
        FileManager.default.createFile(atPath: logURL.path, contents: nil)
        p.standardError = (try? FileHandle(forWritingTo: logURL)) ?? FileHandle.nullDevice
        // Assemble lines in arrival order right here (chunks must never be reordered); hand whole lines on.
        let assembler = LineAssembler()
        outPipe.fileHandleForReading.readabilityHandler = { h in
            let d = h.availableData
            guard !d.isEmpty else { return }
            for line in assembler.feed(d) {
                Task { await BackendServer.shared.received(line: line) }
            }
        }
        p.terminationHandler = { process in Task { await BackendServer.shared.died(process) } }
        try p.run()
        proc = p
        input = inPipe.fileHandleForWriting
    }

    private func received(line: Data) {
        do {
            guard let obj = try? JSONSerialization.jsonObject(with: line) as? [String: Any],
                  let id = obj["id"] as? Int, let cont = waiting.removeValue(forKey: id) else {
                trace("server: unmatched reply \(String(data: line.prefix(80), encoding: .utf8) ?? "?")"); return }
            if let err = obj["error"] as? String {
                cont.resume(throwing: Backend.Failure(message: err))
            } else if let result = obj["result"], let data = try? JSONSerialization.data(withJSONObject: result) {
                cont.resume(returning: data)
            } else {
                cont.resume(throwing: Backend.Failure(message: "empty reply from localcut"))
            }
        }
    }

    private func died(_ process: Process) {
        guard proc === process else { return }
        proc = nil
        input = nil
        for (_, c) in waiting { c.resume(throwing: Backend.Failure(message: "the localcut back end stopped — retrying")) }
        waiting = [:]
    }

    func call(_ method: String, _ args: [String: JSON]) async throws -> Data {
        try ensureRunning()
        let id = nextID
        nextID += 1
        let line = try JSONEncoder().encode(Request(id: id, method: method, args: args)) + Data([10])
        return try await withCheckedThrowingContinuation { cont in
            waiting[id] = cont
            do { try input?.write(contentsOf: line) } catch {
                waiting.removeValue(forKey: id)
                cont.resume(throwing: Backend.Failure(message: "couldn't reach the localcut back end: \(error.localizedDescription)"))
            }
        }
    }

    func json<T: Decodable>(_ type: T.Type, _ method: String, _ args: [String: JSON]) async throws -> T {
        var lastError: Error?
        for _ in 0..<2 {                                   // one automatic retry if the process had died
            do {
                let data = try await call(method, args)
                return try JSONDecoder().decode(T.self, from: data)
            } catch let e as Backend.Failure where e.message.contains("retrying") {
                lastError = e
            }
        }
        throw lastError ?? Backend.Failure(message: "localcut back end failed")
    }

    /// Release the shared CLI activity lock without interrupting pending requests.
    func pauseForUpdate() async -> Bool {
        for _ in 0..<40 where !waiting.isEmpty { try? await Task.sleep(for: .milliseconds(25)) }
        guard waiting.isEmpty, !Task.isCancelled else { return false }
        updating = true
        try? input?.close()
        if let p = proc {
            for _ in 0..<40 where p.isRunning { try? await Task.sleep(for: .milliseconds(25)) }
            if p.isRunning { updating = false; return false }
        }
        return true
    }

    func resumeAfterUpdate() { updating = false }
    func stop() { proc?.terminate() }
}

/// Splits a byte stream into lines; thread-safe, preserves order.
final class LineAssembler: @unchecked Sendable {
    private let lock = NSLock()
    private var buffer = Data()
    func feed(_ d: Data) -> [Data] {
        lock.lock(); defer { lock.unlock() }
        buffer.append(d)
        var lines: [Data] = []
        while let nl = buffer.firstIndex(of: 10) {
            lines.append(Data(buffer[buffer.startIndex..<nl]))
            buffer.removeSubrange(buffer.startIndex...nl)
        }
        return lines
    }
}
