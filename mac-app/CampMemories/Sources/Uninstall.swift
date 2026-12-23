// Uninstall CC CampMemories.ai… (menu bar): what the app and its worker have put on this Mac, in three parts the
// user ticks separately. Only things they made themselves are listed: never footage or its .cc-index folders,
// finished videos, the shares or their mounts, or anything on the NAS (a Mac is forgotten from the mesh view).
// Everything goes to the Trash, so Put Back works. Modelled on CC Media Sherpa's Uninstall.

import Foundation

enum Uninstall {
    enum Part: String, CaseIterable, Identifiable, Sendable {
        case app, worker, models
        var id: String { rawValue }
        var title: String {
            switch self {
            case .app: "The app"
            case .worker: "The worker, its settings and caches"
            case .models: "The AI models"
            }
        }
        var note: String {
            switch self {
            case .app: "CC CampMemories.ai itself."
            case .worker: "The background worker (stopped first), this Mac's setup (server, token, shares, edits "
                + "folder), proxies and analysis kept here, cached Prompt readings, logs and preferences. The NAS "
                + "keeps the catalog, so nothing is lost there."
            case .models: "Whisper, SigLIP and Qwen3-VL in the shared Hugging Face folder. Other apps' models stay. "
                + "If you install again, they download again (about 8 GB)."
            }
        }
    }

    /// The models the worker downloads (describe.py, embed.py, config.py). Only these are offered.
    static let models = ["mlx-community/whisper-large-v3-turbo", "google/siglip-base-patch16-224",
                         "mlx-community/Qwen3-VL-8B-Instruct-4bit"]
    static let appID = "ai.campmemories.app"

    /// What each part would move to the Trash: only items that are there now. `app` is offered only when it's a
    /// real .app somewhere the user put it.
    static func items(home: URL, app: URL?, fileManager fm: FileManager = .default) -> [Part: [URL]] {
        let lib = home.appending(path: "Library")
        func l(_ p: String) -> URL { lib.appending(path: p) }
        let worker = [
            l("LaunchAgents/\(Paths.label).plist"),
            l("Application Support/CampMemories"),        // app.json, the worker, its token
            l("Caches/CampMemories"),                     // proxies, analysis, season catalogs, briefs, music
            l("Logs/CampMemories"),
            l("Caches/\(appID)"), l("Preferences/\(appID).plist"), l("HTTPStorages/\(appID)"),
            l("HTTPStorages/\(appID).binarycookies"), l("WebKit/\(appID)"),
            l("Saved Application State/\(appID).savedState"),
        ]
        let hub = home.appending(path: ".cache/huggingface/hub")
        let models = Self.models.map { hub.appending(path: "models--" + $0.replacingOccurrences(of: "/", with: "--")) }
        let exists = { (u: URL) in fm.fileExists(atPath: u.path) }
        var out: [Part: [URL]] = [.worker: worker.filter(exists), .models: models.filter(exists)]
        out[.app] = app.flatMap { isRemovableApp($0) && exists($0) ? [$0] : nil } ?? []
        return out
    }

    /// A .app the user put somewhere, not one macOS runs from a hidden quarantine copy (App Translocation).
    static func isRemovableApp(_ url: URL) -> Bool {
        url.pathExtension == "app" && !url.path.contains("/AppTranslocation/")
    }

    /// Space on disk, counting everything inside a folder.
    static func size(of urls: [URL], fileManager fm: FileManager = .default) -> Int64 {
        let keys: [URLResourceKey] = [.totalFileAllocatedSizeKey, .fileAllocatedSizeKey]
        func one(_ u: URL) -> Int64 {
            let v = try? u.resourceValues(forKeys: Set(keys))
            return Int64(v?.totalFileAllocatedSize ?? v?.fileAllocatedSize ?? 0)
        }
        var total: Int64 = 0
        for u in urls {
            total += one(u)
            guard let walk = fm.enumerator(at: u, includingPropertiesForKeys: keys) else { continue }
            for case let inner as URL in walk { total += one(inner) }
        }
        return total
    }

    /// Moves each item to the Trash; one already gone (inside an earlier one) is skipped. Returns what couldn't
    /// be moved, with why.
    static func moveToTrash(_ urls: [URL], fileManager fm: FileManager = .default) -> [(url: URL, reason: String)] {
        var failed: [(url: URL, reason: String)] = []
        for u in urls where fm.fileExists(atPath: u.path) {
            do { try fm.trashItem(at: u, resultingItemURL: nil) } catch {
                failed.append((u, error.localizedDescription))
            }
        }
        return failed
    }

    /// Clears the app's preferences the way macOS expects (its preferences service keeps them in memory, so
    /// moving the file alone isn't enough).
    static func removePreferences(defaults: UserDefaults = .standard) {
        defaults.removePersistentDomain(forName: appID)
        defaults.synchronize()
    }
}
