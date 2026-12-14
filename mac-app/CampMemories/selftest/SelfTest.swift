// Checks the app's non-window parts against a running server: address parsing, connecting, the token check,
// the live status, and a full worker install in test mode (everything in a scratch folder; nothing is started).
// Run it with selftest.sh, not directly.

import Foundation

@main @MainActor
struct SelfTest {
    static var failed = 0

    static func check(_ ok: Bool, _ what: String) {
        print((ok ? "  ok   " : "  FAIL ") + what)
        if !ok { failed += 1 }
    }

    static func main() async {
        let env = ProcessInfo.processInfo.environment
        guard Paths.testRoot != nil, let addr = env["SELFTEST_SERVER"], let tokenFile = env["SELFTEST_TOKEN_FILE"],
              let footage = env["SELFTEST_FOOTAGE"], let edits = env["SELFTEST_EDITS"] else {
            print("run selftest.sh"); exit(2)
        }
        let token = (try? String(contentsOfFile: tokenFile, encoding: .utf8))?
            .trimmingCharacters(in: .whitespacesAndNewlines) ?? ""

        print("Addresses")
        check(Server.address("nas.local")?.absoluteString == "http://nas.local:8750", "nas.local gets http and 8750")
        check(Server.address("192.168.1.20:9000")?.absoluteString == "http://192.168.1.20:9000", "a given port is kept")
        check(Server.address(" http://nas:8750/live ")?.absoluteString == "http://nas:8750", "a page path is dropped")
        check(Server.address("") == nil, "empty is refused")
        let s = Server(base: Server.address("nas.local")!, token: "")
        check(s.smbURL(share: "CampMemories Edits") == "smb://nas.local/CampMemories%20Edits", "share URL is encoded")

        print("Settings")
        let old = try? JSONDecoder().decode(AppConfig.self, from: Data(#"{"server":"http://nas:8750","shares":[{"name":"F"}]}"#.utf8))
        check(old?.server == "http://nas:8750" && old?.shares.first?.path == "" && old?.edits.name == "CampMemories Edits",
              "a settings file with missing fields still loads")

        print("Worker state")
        // launchctl print: the worker's own lines are one tab in; nested sections have their own "state" lines.
        let lc = "ai.campmemories.worker = {\n\tactive count = 1\n\tstate = running\n\tpid = 4242\n\tlast exit code = (never exited)\n"
            + "\tsockets = {\n\t\tstate = active\n\t}\n\tendpoints = {\n\t\tstate = active\n\t}\n\tjob state = running\n}\n"
        let ws = Worker.parseState(lc)
        check(ws.running && ws.lastExit == "(never exited)" && ws.pid == 4242,
              "a running worker reads as running, with its pid (nested state lines ignored)")
        check(!Worker.parseState("x = {\n\tstate = not running\n\tlast exit code = 1\n}\n").running, "a stopped worker reads as stopped")

        print("Server")
        let server = Server(base: Server.address(addr)!, token: token)
        let shares = (try? await server.check()) ?? []
        check(!shares.isEmpty, "connects and lists shares: \(shares)")
        do {
            _ = try await Server(base: server.base, token: "wrong").check()
            check(false, "a wrong token is refused")
        } catch {
            check(error.localizedDescription.contains("token"), "a wrong token is refused: \(error.localizedDescription)")
        }
        do {
            _ = try await Server(base: Server.address("127.0.0.1:9")!, token: token).check()
            check(false, "an unreachable server is reported")
        } catch {
            check(error.localizedDescription.hasPrefix("Can't reach"), "an unreachable server is reported")
        }
        let live = try? await server.live(worker: "nobody")
        check(live != nil && live?.online == false, "reads the live status")
        check(Mounts.mountedPath("smb://no-such-nas.invalid/x") == nil, "an unmounted share isn't found")

        print("Worker install (test mode: nothing is started)")
        var c = AppConfig()
        c.server = server.base.absoluteString
        c.shares = [Place(name: shares.first ?? "Footage", path: footage)]
        c.edits = Place(name: "Edits", path: edits)
        c.workerName = "selftest"
        let lines = Lines()
        do {
            try await Worker.install(c, token: token) { lines.add($0) }
            check(true, "install finished")
        } catch {
            check(false, "install: \(error.localizedDescription)")
        }
        let all = lines.all
        if failed > 0 { print(all.suffix(15).joined(separator: "\n")) }
        check(FileManager.default.isExecutableFile(atPath: Paths.venv.appending(path: "bin/campmemories").path),
              "the worker's environment was built")
        check(Token.load() == token, "the token was saved")
        let mode = (try? FileManager.default.attributesOfItem(atPath: Paths.token.path)[.posixPermissions]) as? Int
        check(mode == 0o600, "only this user can read the token")
        check(all.last?.contains("--no-sync --server \(c.server) --name selftest --share \(c.shares[0].name)=\(footage)")
              == true, "it would start the worker with the right settings")
        let rc = await Run.run(Paths.venv.appending(path: "bin/campmemories"), ["service", "install", "--help"])
        check(rc == 0, "the installed worker runs")
        let st = await Worker.state()
        check(!st.running, "nothing was started")

        print(failed == 0 ? "All passed." : "\(failed) failed.")
        exit(failed == 0 ? 0 : 1)
    }
}

final class Lines: @unchecked Sendable {
    private var lines: [String] = []
    private let lock = NSLock()
    func add(_ s: String) { lock.lock(); lines.append(s); lock.unlock() }
    var all: [String] { lock.lock(); defer { lock.unlock() }; return lines }
}
