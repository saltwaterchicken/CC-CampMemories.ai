// Where the app keeps things, and its saved settings.

import Foundation

enum Paths {
    static let home = FileManager.default.homeDirectoryForCurrentUser

    /// For trying the app out without touching the real install: CAMPMEMORIES_APP_ROOT=<folder> keeps everything
    /// in that folder and stops before the background worker is installed.
    static let testRoot: URL? = ProcessInfo.processInfo.environment["CAMPMEMORIES_APP_ROOT"].map {
        URL(fileURLWithPath: $0, isDirectory: true)
    }
    static var root: URL { testRoot ?? home.appending(path: "Library/Application Support/CampMemories") }
    static var config: URL { root.appending(path: "app.json") }
    static var worker: URL { root.appending(path: "worker") }       // the same folder `campmemories service` uses
    static var source: URL { worker.appending(path: "source") }    // the worker code this app carries, copied out
    static var venv: URL { worker.appending(path: "venv") }
    static var token: URL { worker.appending(path: "token") }
    static var log: URL { home.appending(path: "Library/Logs/CampMemories/worker.log") }

    static let label = "ai.campmemories.worker"
    static var plist: URL { home.appending(path: "Library/LaunchAgents/\(label).plist") }

    static var resources: URL { Bundle.main.resourceURL! }
    static var bundledWorker: URL { resources.appending(path: "worker") }
    static var bundledUV: URL { resources.appending(path: "bin/uv") }

    /// The ffmpeg and ffprobe this app carries (an LGPL build, mac-app/ffmpeg/build-ffmpeg.sh).
    static var bundledBin: URL { resources.appending(path: "ffmpeg") }
    /// Where the worker finds them: copied out of the app, so the background worker doesn't depend on where the
    /// app is kept. `campmemories service` puts this folder first on the worker's PATH.
    static var workerBin: URL { worker.appending(path: "bin") }
    static var hasBundledFFmpeg: Bool {
        FileManager.default.isExecutableFile(atPath: bundledBin.appending(path: "ffmpeg").path)
    }

    /// ffmpeg: the app's own copy, otherwise Homebrew's (a build without one, for development).
    static var ffmpeg: URL? {
        [bundledBin.appending(path: "ffmpeg"), URL(fileURLWithPath: "/opt/homebrew/bin/ffmpeg"),
         URL(fileURLWithPath: "/usr/local/bin/ffmpeg")]
            .first { FileManager.default.isExecutableFile(atPath: $0.path) }
    }

    /// The commit this app was built from (build.sh), shown in the menu.
    static var build: String {
        Bundle.main.object(forInfoDictionaryKey: "CampMemoriesBuild") as? String ?? "development"
    }

    /// Which build of the worker this app carries (written by build.sh), to know when to update the installed one.
    static var bundleStamp: String {
        (try? String(contentsOf: bundledWorker.appending(path: ".stamp"), encoding: .utf8))?
            .trimmingCharacters(in: .whitespacesAndNewlines) ?? "dev"
    }
}

/// A folder the worker reads footage from (one per server share), or the folder edits go to.
struct Place: Codable, Hashable, Identifiable {
    var name: String          // the share's name on the server
    var path: String = ""     // where it is on this Mac, e.g. /Volumes/Footage
    var smb: String? = nil    // smb://nas/Footage when the app mounts it (and mounts it again if it drops)
    var id: String { name }

    init(name: String, path: String = "", smb: String? = nil) {
        self.name = name
        self.path = path
        self.smb = smb
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        name = try c.decodeIfPresent(String.self, forKey: .name) ?? ""
        path = try c.decodeIfPresent(String.self, forKey: .path) ?? ""
        smb = try c.decodeIfPresent(String.self, forKey: .smb)
    }
}

struct AppConfig: Codable {
    var server = ""
    var shares: [Place] = []
    var edits = Place(name: "CampMemories Edits")
    var workerName = AppConfig.defaultName
    var installed: String? = nil   // bundleStamp of the worker last installed
    var paused = false

    var isSetUp: Bool { installed != nil }

    init() {}

    /// Any field missing from the file keeps its default, so a settings file from an older version still loads.
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let d = AppConfig()
        server = try c.decodeIfPresent(String.self, forKey: .server) ?? d.server
        shares = try c.decodeIfPresent([Place].self, forKey: .shares) ?? d.shares
        edits = try c.decodeIfPresent(Place.self, forKey: .edits) ?? d.edits
        workerName = try c.decodeIfPresent(String.self, forKey: .workerName) ?? d.workerName
        installed = try c.decodeIfPresent(String.self, forKey: .installed)
        paused = try c.decodeIfPresent(Bool.self, forKey: .paused) ?? d.paused
    }

    static var defaultName: String {
        ProcessInfo.processInfo.hostName.components(separatedBy: ".").first ?? "mac"
    }

    static func load() -> AppConfig {
        guard let data = try? Data(contentsOf: Paths.config),
              let c = try? JSONDecoder().decode(AppConfig.self, from: data) else { return AppConfig() }
        return c
    }

    func save() {
        try? FileManager.default.createDirectory(at: Paths.root, withIntermediateDirectories: true)
        let enc = JSONEncoder()
        enc.outputFormatting = [.prettyPrinted, .sortedKeys]
        try? enc.encode(self).write(to: Paths.config, options: .atomic)
    }
}

enum Token {
    static func load() -> String {
        (try? String(contentsOf: Paths.token, encoding: .utf8))?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
    }

    /// Kept in a file only this user can read: the background worker reads it from there.
    static func save(_ token: String) throws {
        try FileManager.default.createDirectory(at: Paths.worker, withIntermediateDirectories: true)
        try (token + "\n").write(to: Paths.token, atomically: true, encoding: .utf8)
        try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: Paths.token.path)
    }
}
