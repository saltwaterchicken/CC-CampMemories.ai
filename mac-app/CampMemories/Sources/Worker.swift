// Installing, updating, pausing and checking the background worker.
//
// The app carries the worker's Python code and uv. Installing copies the code to Application Support, has uv build
// its environment there (uv also fetches Python 3.12 and the packages, a few GB the first time), and then runs the
// worker's own `campmemories service install --no-sync`, which writes the launchd agent and starts it.

import Foundation

enum Run {
    /// Runs a program, passing each line it prints to onLine. Returns its exit code.
    static func run(_ exe: URL, _ args: [String], env extra: [String: String] = [:],
                    onLine: @escaping @Sendable (String) -> Void = { _ in }) async -> Int32 {
        await withCheckedContinuation { (done: CheckedContinuation<Int32, Never>) in
            let p = Process()
            p.executableURL = exe
            p.arguments = args
            var env = ProcessInfo.processInfo.environment
            env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
            env.merge(extra) { _, new in new }
            p.environment = env
            let pipe = Pipe()
            p.standardOutput = pipe
            p.standardError = pipe
            let lines = LineSplitter(onLine)
            pipe.fileHandleForReading.readabilityHandler = { h in
                let data = h.availableData
                if data.isEmpty { h.readabilityHandler = nil } else { lines.add(data) }
            }
            p.terminationHandler = { proc in
                pipe.fileHandleForReading.readabilityHandler = nil
                lines.add(pipe.fileHandleForReading.readDataToEndOfFile())
                lines.flush()
                done.resume(returning: proc.terminationStatus)
            }
            do { try p.run() } catch {
                onLine("Couldn't start \(exe.lastPathComponent): \(error.localizedDescription)")
                done.resume(returning: -1)
            }
        }
    }

    /// Output, split into lines (progress bars that redraw with \r count as lines too).
    final class LineSplitter: @unchecked Sendable {
        private var buffer = ""
        private let lock = NSLock()
        private let onLine: @Sendable (String) -> Void
        init(_ onLine: @escaping @Sendable (String) -> Void) { self.onLine = onLine }

        func add(_ data: Data) {
            guard !data.isEmpty else { return }
            lock.lock(); defer { lock.unlock() }
            buffer += String(decoding: data, as: UTF8.self)
            while let r = buffer.firstIndex(where: { $0 == "\n" || $0 == "\r" }) {
                let line = String(buffer[..<r]).trimmingCharacters(in: .whitespaces)
                buffer = String(buffer[buffer.index(after: r)...])
                if !line.isEmpty { onLine(line) }
            }
        }

        func flush() {
            lock.lock(); defer { lock.unlock() }
            let line = buffer.trimmingCharacters(in: .whitespacesAndNewlines)
            buffer = ""
            if !line.isEmpty { onLine(line) }
        }
    }
}

enum Worker {
    static var domain: String { "gui/\(getuid())" }

    /// Installs or updates the worker and starts it. Lines go to log as it works.
    static func install(_ c: AppConfig, token: String, log: @escaping @Sendable (String) -> Void) async throws {
        let fm = FileManager.default
        guard Paths.ffmpeg != nil else {
            throw ServerError(message: "ffmpeg isn't installed. In Terminal: brew install ffmpeg (Homebrew from "
                                       + "brew.sh), then try again.")
        }
        guard fm.isExecutableFile(atPath: Paths.bundledUV.path), fm.fileExists(atPath: Paths.bundledWorker.path) else {
            throw ServerError(message: "This copy of the app is missing its worker. Build it with build.sh.")
        }

        log("Copying the worker into Application Support…")
        try fm.createDirectory(at: Paths.worker, withIntermediateDirectories: true)
        if fm.fileExists(atPath: Paths.source.path) { try fm.removeItem(at: Paths.source) }
        try fm.copyItem(at: Paths.bundledWorker, to: Paths.source)
        if Paths.hasBundledFFmpeg {
            log("Copying ffmpeg…")
            if fm.fileExists(atPath: Paths.workerBin.path) { try fm.removeItem(at: Paths.workerBin) }
            try fm.createDirectory(at: Paths.workerBin, withIntermediateDirectories: true)
            for name in ["ffmpeg", "ffprobe"] {
                let dest = Paths.workerBin.appending(path: name)
                try fm.copyItem(at: Paths.bundledBin.appending(path: name), to: dest)
                // A copy out of a downloaded app keeps the download mark, and macOS would refuse to run it from
                // the background worker; the app itself was already opened and approved.
                removexattr(dest.path, "com.apple.quarantine", 0)
            }
        }
        try Token.save(token)

        log("Setting up Python and the worker's packages (the first time downloads a few GB)…")
        let rc = await Run.run(Paths.bundledUV,
                               ["sync", "--locked", "--no-dev", "--no-editable", "--all-extras",
                                "--project", Paths.source.path],
                               env: ["UV_PROJECT_ENVIRONMENT": Paths.venv.path, "UV_PYTHON_PREFERENCE": "only-managed",
                                     "UV_NO_PROGRESS": "1"],
                               onLine: log)
        guard rc == 0 else { throw ServerError(message: "Setting up the worker failed (see the lines above).") }

        var args = ["service", "install", "--no-sync", "--server", c.server, "--name", c.workerName]
        for s in c.shares { args += ["--share", "\(s.name)=\(s.path)"] }
        if !c.edits.path.isEmpty { args += ["--edits-out", c.edits.path] }
        if Paths.testRoot != nil {
            log("Test mode (CAMPMEMORIES_APP_ROOT): not starting it. It would run: campmemories "
                + args.joined(separator: " "))
            return
        }
        log("Starting the worker in the background…")
        let rc2 = await Run.run(Paths.venv.appending(path: "bin/campmemories"), args, onLine: log)
        guard rc2 == 0 else { throw ServerError(message: "Starting the worker failed (see the lines above).") }
    }

    struct State {
        var loaded = false
        var running = false
        var lastExit: String? = nil
        var pid: Int32? = nil
    }

    static func state() async -> State {
        let col = Collect()
        let rc = await Run.run(URL(fileURLWithPath: "/bin/launchctl"), ["print", "\(domain)/\(Paths.label)"]) { line in
            col.add(line)
        }
        let out = col.take()
        guard rc == 0 else { return State() }
        return parseState(out)
    }

    /// The worker's own lines only: launchctl indents them with one tab. Nested sections (its sockets and
    /// endpoints) have their own "state = active" lines, two tabs in, which used to overwrite "running" and
    /// made the menu say the worker wasn't running while it was.
    static func parseState(_ out: String) -> State {
        var s = State(loaded: true)
        var sawState = false, sawExit = false
        for line in out.split(separator: "\n") where line.hasPrefix("\t") && !line.hasPrefix("\t\t") {
            let parts = line.split(separator: "=", maxSplits: 1).map { $0.trimmingCharacters(in: .whitespaces) }
            guard parts.count == 2 else { continue }
            if parts[0] == "state" && !sawState { s.running = parts[1] == "running"; sawState = true }
            if parts[0] == "last exit code" && !sawExit { s.lastExit = parts[1]; sawExit = true }
            if parts[0] == "pid" && s.pid == nil { s.pid = Int32(parts[1]) }
        }
        return s
    }

    // MARK: Pause from the mesh view

    /// The worker and every process under it (ffmpeg and the like), parent first.
    static func tree(_ pid: Int32) async -> [Int32] {
        var out = [pid], i = 0
        while i < out.count && out.count < 200 {
            let col = Collect()
            _ = await Run.run(URL(fileURLWithPath: "/usr/bin/pgrep"), ["-P", String(out[i])]) { col.add($0) }
            out += col.take().split(separator: "\n").compactMap { Int32($0.trimmingCharacters(in: .whitespaces)) }
            i += 1
        }
        return out
    }

    /// Whether the worker is frozen (stopped by a signal): ps shows its state starting with T.
    static func isFrozen(_ pid: Int32) async -> Bool {
        let col = Collect()
        _ = await Run.run(URL(fileURLWithPath: "/bin/ps"), ["-o", "stat=", "-p", String(pid)]) { col.add($0) }
        return col.take().trimmingCharacters(in: .whitespacesAndNewlines).hasPrefix("T")
    }

    /// Paused with a job: freeze the worker where it is. CPU and GPU go idle at once; the memory it holds stays
    /// until it's resumed or stopped. The server keeps the job for this Mac meanwhile.
    static func freeze(_ pid: Int32) async { for p in await tree(pid) { kill(p, SIGSTOP) } }

    static func thaw(_ pid: Int32) async { for p in await tree(pid).reversed() { kill(p, SIGCONT) } }

    /// Stop and return to queue: the server has already put the job back, so end the worker and everything under
    /// it, which frees its memory too. launchd starts it again; paused, it takes nothing.
    static func end(_ pid: Int32) async {
        let all = await tree(pid)
        for p in all.reversed() { kill(p, SIGKILL) }
    }

    /// Pausing stops the worker now (a job it had goes back to the queue) and keeps it from starting at login
    /// until it's resumed.
    static func pause() async {
        _ = await Run.run(URL(fileURLWithPath: "/bin/launchctl"), ["bootout", "\(domain)/\(Paths.label)"])
    }

    static func resume() async -> Bool {
        await Run.run(URL(fileURLWithPath: "/bin/launchctl"), ["bootstrap", domain, Paths.plist.path]) == 0
    }
}

/// Gathers a command's lines when only the whole output is wanted.
final class Collect: @unchecked Sendable {
    private var lines: [String] = []
    private let lock = NSLock()
    func add(_ s: String) { lock.lock(); lines.append(s); lock.unlock() }
    func take() -> String { lock.lock(); defer { lines = []; lock.unlock() }; return lines.joined(separator: "\n") }
}
