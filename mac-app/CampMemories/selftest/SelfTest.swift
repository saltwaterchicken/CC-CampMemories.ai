// Checks the app's non-window parts against a running server: address parsing, connecting, the token check,
// the live status, and a full worker install in test mode (everything in a scratch folder; nothing is started).
// Run it with selftest.sh, not directly.

import CryptoKit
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

        licenceChecks()
        uninstallChecks()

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

extension SelfTest {
    /// Licence keys: made here with a throwaway keypair, checked the way the app checks the real ones.
    static func licenceChecks() {
        print("Licence keys")
        let priv = Curve25519.Signing.PrivateKey()
        let pub = priv.publicKey.rawRepresentation.base64EncodedString()
        func make(_ expires: String) -> String {
            let enc = JSONEncoder()
            enc.outputFormatting = .sortedKeys
            let data = try! enc.encode(License.Payload(email: "director@camp.example", issued: "2026-01-01", expires: expires, v: 1))
            func b64(_ d: Data) -> String {
                d.base64EncodedString().replacingOccurrences(of: "+", with: "-").replacingOccurrences(of: "/", with: "_")
                    .replacingOccurrences(of: "=", with: "")
            }
            return License.prefix + b64(data) + "." + b64(try! priv.signature(for: data))
        }
        let now = License.day("2026-12-14")!
        let key = make("2027-08-31")
        check(License.check(key, now: now, publicKey: pub).license?.email == "director@camp.example"
              && License.check(key, now: now, publicKey: pub).isValid, "a signed key is valid")
        let broken = String(key.prefix(30)) + "\n  " + String(key.dropFirst(30))
        check(License.check(broken, now: now, publicKey: pub).isValid, "line breaks from email are ignored")
        check(License.check(key, now: now).isValid == false, "a key signed by another key pair is refused")
        check(License.check(make("2026-12-01"), now: now, publicKey: pub) == .expired(License.check(make("2026-12-01"),
              now: License.day("2026-11-01")!, publicKey: pub).license!), "an old key has run out")
        if case .clockTurnedBack = License.check(key, now: now, lastSeen: License.day("2027-01-10")!, publicKey: pub) {
            check(true, "a clock turned back is caught")
        } else { check(false, "a clock turned back is caught") }
        check(License.check(nil) == .missing && License.check("  ") == .missing, "no key is missing")
        if case .invalid = License.check("ABC-123") { check(true, "a non-key is refused") } else { check(false, "a non-key is refused") }
        check(License.check(make("2027-08-31"), now: now, publicKey: pub).license?.daysLeft(at: now) == 261, "days left count today")
    }
}


extension SelfTest {
    /// The models' big files live in a store shared with other apps' models: ours are counted and offered, a file
    /// another model links to isn't.
    static func sharedModelChecks(hub: URL, home: URL) {
        let fm = FileManager.default
        let siglip = "models--google--siglip-base-patch16-224", other = "models--someone--other-model"
        let hash = { (c: Character) in String(repeating: String(c), count: 64) }
        func file(_ c: Character, users: [String], listed: [String]? = nil) {
            let dir = hub.appending(path: "blobs/\(c)\(c)")
            try? fm.createDirectory(at: dir, withIntermediateDirectories: true)
            try? Data(count: 1_000_000).write(to: dir.appending(path: hash(c)))
            let refs = (listed ?? users).map { "\($0)/blobs/\(c)\n" }.joined()
            try? refs.write(to: dir.appending(path: hash(c) + ".refs"), atomically: true, encoding: .utf8)
            for u in users {
                let blobs = hub.appending(path: "\(u)/blobs")
                try? fm.createDirectory(at: blobs, withIntermediateDirectories: true)
                try? fm.createSymbolicLink(atPath: blobs.appending(path: String(c)).path,
                                           withDestinationPath: "../../blobs/\(c)\(c)/\(hash(c))")
            }
        }
        file("a", users: [siglip])
        file("b", users: [siglip, other])
        file("c", users: [other])
        file("d", users: [siglip, other], listed: [siglip])     // a list that misses the other model
        file("e", users: [], listed: [siglip])                  // left by an uninstall that took only the links
        let names = { Uninstall.sharedModelFiles(hub: hub).map { String($0.lastPathComponent.prefix(1)) + ($0.pathExtension) } }
        check(names().isEmpty, "a store without the library's mark is left alone")
        try? "1\n".write(to: hub.appending(path: "blobs/.huggingface-shared-blobs"), atomically: true, encoding: .utf8)
        check(names() == ["a", "arefs", "e", "erefs"], "only our models' big files, never one another model uses: \(names())")
        let models = Uninstall.items(home: home, app: nil)[.models] ?? []
        check(Uninstall.size(of: models) >= 2_000_000, "their real size is counted")
        for u in models { try? fm.removeItem(at: u) }
        let link = hub.appending(path: "\(other)/blobs/b").path
        check(fm.contents(atPath: link)?.count == 1_000_000, "the other model still works afterwards")
        try? "2\n".write(to: hub.appending(path: "blobs/.huggingface-shared-blobs"), atomically: true, encoding: .utf8)
        check(names().isEmpty, "a newer layout is left alone")
    }

    /// Uninstall lists only what's there, only our own models, and never a translocated app (a fake home folder).
    static func uninstallChecks() {
        print("Uninstall")
        let fm = FileManager.default
        let home = fm.temporaryDirectory.appending(path: "cm-uninstall-\(UUID().uuidString)")
        defer { try? fm.removeItem(at: home) }
        for p in ["Library/Application Support/CampMemories/worker", "Library/Caches/CampMemories/seasons",
                  "Library/Logs/CampMemories", ".cache/huggingface/hub/models--google--siglip-base-patch16-224",
                  ".cache/huggingface/hub/models--someone--other-model", "Apps/CC CampMemories.ai.app"] {
            try? fm.createDirectory(at: home.appending(path: p), withIntermediateDirectories: true)
        }
        let app = home.appending(path: "Apps/CC CampMemories.ai.app")
        let found = Uninstall.items(home: home, app: app)
        let rel = { (u: URL) in String(u.path.dropFirst(home.path.count + 1)) }
        check((found[.worker] ?? []).map(rel) == ["Library/Application Support/CampMemories", "Library/Caches/CampMemories",
                                                  "Library/Logs/CampMemories"], "the worker part lists only what's there")
        check((found[.models] ?? []).map(rel) == [".cache/huggingface/hub/models--google--siglip-base-patch16-224"],
              "only our own models, never another app's")
        check(found[.app] == [app], "the app is offered")
        sharedModelChecks(hub: home.appending(path: ".cache/huggingface/hub"), home: home)
        check(Uninstall.items(home: home, app: URL(fileURLWithPath: "/private/var/folders/x/AppTranslocation/y/CC.app"))[.app] == [],
              "a translocated copy is never offered")
    }
}
