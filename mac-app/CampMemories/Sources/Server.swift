// Talking to the CampMemories.ai server on the NAS, and mounting its shares.

import Foundation
import NetFS

struct ServerError: LocalizedError {
    let message: String
    var errorDescription: String? { message }
}

// On the main actor: its answers are plain dictionaries (not Sendable), and every caller is a window or the
// app's model, so they never cross to another thread. (Older Swift, as in CI, refuses that crossing.)
@MainActor
struct Server {
    let base: URL
    let token: String

    /// "nas.local", "192.168.1.20:8750" or a full http:// address; port 8750 unless one is given.
    nonisolated static func address(_ text: String) -> URL? {
        var t = text.trimmingCharacters(in: .whitespacesAndNewlines)
        if t.isEmpty { return nil }
        if !t.contains("://") { t = "http://" + t }
        guard var c = URLComponents(string: t), c.host?.isEmpty == false else { return nil }
        if c.port == nil { c.port = 8750 }
        c.path = ""
        return c.url
    }

    var host: String { base.host() ?? "" }

    /// Sends JSON and returns the answer. A refusal comes back as the server's own words ("Set a topic first.").
    @discardableResult
    func post(_ path: String, _ body: [String: Any], timeout: TimeInterval = 8) async throws -> [String: Any] {
        var req = URLRequest(url: URL(string: path, relativeTo: base)!, timeoutInterval: timeout)
        req.httpMethod = "POST"
        req.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = try JSONSerialization.data(withJSONObject: body)
        let (data, resp) = try await URLSession.shared.data(for: req)
        let code = (resp as? HTTPURLResponse)?.statusCode ?? 0
        let obj = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] ?? [:]
        guard code == 200 else {
            throw ServerError(message: (obj["error"] as? String).map { $0.prefix(1).uppercased() + $0.dropFirst() }
                                       ?? "The server said HTTP \(code).")
        }
        return obj
    }

    func get(_ path: String, auth: Bool = true) async throws -> [String: Any] {
        var req = URLRequest(url: URL(string: path, relativeTo: base)!, timeoutInterval: 8)
        if auth { req.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization") }
        let data: Data, resp: URLResponse
        do {
            (data, resp) = try await URLSession.shared.data(for: req)
        } catch {
            throw ServerError(message: "Can't reach the server at \(base.absoluteString). Is the address right, and is "
                                       + "the NAS on? (\(error.localizedDescription))")
        }
        let code = (resp as? HTTPURLResponse)?.statusCode ?? 0
        if code == 401 {
            throw ServerError(message: "The server says the token is wrong. Copy it again from token.txt in the "
                                       + "server's data folder.")
        }
        guard code == 200, let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            throw ServerError(message: "Unexpected answer from \(base.absoluteString) (HTTP \(code)). Is this the "
                                       + "CampMemories.ai server?")
        }
        return obj
    }

    /// Checks the address and token; returns the names of the footage shares the server watches.
    func check() async throws -> [String] {
        _ = try await get("/health", auth: false)
        let browse = try await get("/api/browse")
        return (browse["roots"] as? [[String: Any]] ?? []).compactMap { $0["name"] as? String }
    }

    func smbURL(share: String) -> String {
        var c = URLComponents()
        c.scheme = "smb"
        c.host = host
        c.path = "/" + share
        return c.url?.absoluteString ?? "smb://\(host)/\(share)"
    }
}

/// What the live page knows about this Mac's worker.
struct MacLive {
    var online = false
    var paused = false      // paused from the mesh view
    var holding = false     // ...with a job on hold, which the app freezes the worker on
    var status = ""
    var clip: String? = nil
    var stage: String? = nil
    var progress: Double? = nil
    var problems: [String] = []
}

extension Server {
    func live(worker: String) async throws -> MacLive {
        let d = try await get("/api/live")
        var m = MacLive()
        let macs = d["macs"] as? [[String: Any]] ?? []
        if let mac = macs.first(where: { ($0["name"] as? String)?.lowercased() == worker.lowercased() }) {
            m.online = mac["online"] as? Bool ?? false
            m.paused = mac["paused"] as? Bool ?? false
            m.holding = mac["holding"] is NSNumber
            m.status = mac["status"] as? String ?? ""
            if let job = mac["job"] as? [String: Any] {
                m.clip = job["clip"] as? String
                m.stage = job["stage"] as? String
                m.progress = job["progress"] as? Double
            }
        }
        m.problems = (d["problems"] as? [[String: Any]] ?? []).compactMap { $0["text"] as? String }
        return m
    }
}

enum Mounts {
    /// Where an smb:// share is mounted on this Mac right now, if it is.
    static func mountedPath(_ smb: String) -> String? {
        guard let want = URL(string: smb) else { return nil }
        let keys: [URLResourceKey] = [.volumeURLForRemountingKey]
        for vol in FileManager.default.mountedVolumeURLs(includingResourceValuesForKeys: keys, options: []) ?? [] {
            guard let remote = (try? vol.resourceValues(forKeys: Set(keys)))?.volumeURLForRemounting else { continue }
            if same(remote, want) { return vol.path }
        }
        return nil
    }

    private static func same(_ a: URL, _ b: URL) -> Bool {
        func share(_ u: URL) -> String {
            (u.path.removingPercentEncoding ?? u.path).trimmingCharacters(in: CharacterSet(charactersIn: "/")).lowercased()
        }
        return a.scheme?.lowercased() == b.scheme?.lowercased() && a.host()?.lowercased() == b.host()?.lowercased()
            && share(a) == share(b)
    }

    /// Mounts the share. With allowUI, macOS asks for the NAS login if the keychain doesn't have it (and offers to
    /// remember it); without, it uses only what the keychain has, for mounting again in the background.
    static func mount(_ smb: String, allowUI: Bool) async throws -> String {
        if let p = mountedPath(smb) { return p }
        guard let url = URL(string: smb) else { throw ServerError(message: "Not a share address: \(smb)") }
        let result: (Int32, [String]) = await Task.detached {
            let open = NSMutableDictionary()
            open["UIOption"] = allowUI ? "AllowUI" : "NoUI"     // kNAUIOptionKey / kNAUIOptionAllowUI / kNAUIOptionNoUI
            var points: Unmanaged<CFArray>? = nil
            let rc = NetFSMountURLSync(url as CFURL, nil, nil, nil, open, nil, &points)
            let list = (points?.takeRetainedValue() as? [String]) ?? []
            return (rc, list)
        }.value
        if let p = result.1.first ?? mountedPath(smb) { return p }
        switch result.0 {
        case 0: throw ServerError(message: "Mounted \(smb), but macOS didn't say where.")
        case Int32(ECANCELED), -128: throw ServerError(message: "Mounting \(smb) was cancelled.")
        case Int32(ENOENT): throw ServerError(message: "The NAS has no share at \(smb). Check its name on the NAS.")
        case Int32(EAUTH), Int32(EACCES), Int32(EPERM):
            throw ServerError(message: "The NAS didn't accept the login for \(smb).")
        default: throw ServerError(message: "Couldn't mount \(smb) (error \(result.0)).")
        }
    }
}
