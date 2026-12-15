// What the app knows and does: keeps the shares mounted, checks the worker, and says what's going on.

import AppKit
import ServiceManagement
import SwiftUI

@MainActor
final class AppModel: ObservableObject {
    @Published var config = AppConfig.load()
    @Published var token = Token.load()
    @Published var headline = "Starting…"
    @Published var detail: String? = nil
    @Published var icon = "mountain.2"
    @Published var missing: [String] = []        // shares (or the edits folder) that aren't there right now
    @Published var problems: [String] = []       // from the server's live page
    @Published var busy: String? = nil           // e.g. updating the worker
    @Published var updateLog: [String] = []
    @Published var remotePaused = false          // paused from the mesh view (the server keeps it)
    @Published var licence: License.Status = .missing   // the key kept on the NAS, checked on this Mac

    private var timer: Timer?
    private var refreshing = false
    private var nextStartTry = Date.distantPast   // when to try starting a worker that isn't running again
    private var nextEnd = Date.distantPast        // Stop and return to queue: end a busy worker at most once a minute
    private var nextLicence = Date.distantPast    // the licence key on the NAS: read once a minute

    var server: Server? { Server.address(config.server).map { Server(base: $0, token: token) } }

    func start() {
        // Every 5 s, so Pause on the mesh view takes hold within a few seconds
        timer = Timer.scheduledTimer(withTimeInterval: 5, repeats: true) { [weak self] _ in
            Task { @MainActor in await self?.refresh() }
        }
        Task {
            if config.isSetUp && config.installed != Paths.bundleStamp { await update() }
            await refresh()
        }
    }

    // MARK: - Licence

    /// Reads the key kept on the NAS and checks it here. An unreachable NAS keeps what was last known.
    func refreshLicence() async {
        guard let server, let s = try? await server.get("/api/settings") else { return }
        licence = License.check(s["licence_key"] as? String, lastSeen: License.lastSeen())
    }

    // MARK: - Refresh

    func refresh() async {
        guard !refreshing else { return }
        refreshing = true
        defer { refreshing = false }
        guard config.isSetUp else {
            show("Not set up yet", "Choose Setup… to connect this Mac to the server.", icon: "mountain.2")
            return
        }
        missing = await keepMounted()
        let state = await Worker.state()
        let live = try? await server?.live(worker: config.workerName)
        problems = live?.problems ?? []
        if Date() >= nextLicence { nextLicence = Date().addingTimeInterval(60); await refreshLicence() }

        if let b = busy { return show(b, nil, icon: "arrow.triangle.2.circlepath") }
        if config.paused { return show("Paused", "The worker won't take jobs until you resume it.", icon: "pause.circle") }
        // Paused from the mesh view (only an answer from the server changes this, so a dropped network never
        // freezes or wakes the worker by itself).
        if let live { remotePaused = live.paused }
        if let live, live.paused {
            if let pid = state.pid, state.running {
                let frozen = await Worker.isFrozen(pid)
                if live.holding {
                    if !frozen { await Worker.freeze(pid) }
                    return show("Paused from the mesh view", "Its job is on hold where it stopped; Resume carries on "
                                + "from there.", icon: "pause.circle")
                }
                // No job on hold but the worker was on one: Stop and return to queue. End it to free everything.
                if (frozen || ["indexing", "exporting"].contains(live.status)) && Date() >= nextEnd {
                    nextEnd = Date().addingTimeInterval(60)
                    await Worker.end(pid)
                }
            }
            return show("Paused from the mesh view", "It takes no jobs until it's resumed.", icon: "pause.circle")
        }
        if live != nil, let pid = state.pid, state.running, await Worker.isFrozen(pid) { await Worker.thaw(pid) }
        // A worker that isn't running comes first: missing shares would otherwise hide it.
        if !state.running {
            // Not loaded at all (macOS refused to start it, e.g. with no network): try again every 2 minutes, so
            // the Mac recovers by itself when the connection comes back.
            if !state.loaded && Paths.testRoot == nil && Date() >= nextStartTry {
                nextStartTry = Date().addingTimeInterval(120)
                if await Worker.resume() {
                    return show("Starting the worker…", "It wasn't running, so the app started it again.",
                                icon: "arrow.triangle.2.circlepath")
                }
            }
            var why = state.loaded ? "It stopped (exit \(state.lastExit ?? "?")); macOS restarts it shortly."
                : "macOS didn't start it. The app tries again every 2 minutes; check the network. If it lasts, "
                  + "choose Setup… → Install and start."
            if !missing.isEmpty { why += " Also waiting for \(missing.joined(separator: ", ")) to mount." }
            return show("The worker isn't running", why, icon: "exclamationmark.triangle.fill")
        }
        if !missing.isEmpty {
            return show("Waiting for \(missing.joined(separator: ", "))", "Not mounted. Is the NAS on the network?",
                        icon: "exclamationmark.triangle.fill")
        }
        guard let live else {
            return show("Can't reach the server", config.server, icon: "exclamationmark.triangle.fill")
        }
        if !live.online { return show("Starting up…", "Not reporting to the server yet.", icon: "mountain.2") }
        let clip = live.clip ?? ""
        switch live.status {
        case "indexing": show("Indexing \(clip)", live.stage.map { "Step: \($0)" }, icon: "mountain.2.fill")
        case "exporting":
            show("Exporting \(clip)", live.progress.map { "\(Int(($0 * 100).rounded()))% done" }, icon: "mountain.2.fill")
        case "idle": show("Idle", "Nothing in the queue.", icon: "mountain.2")
        case let s where s.hasPrefix("waiting"):
            show(s.prefix(1).uppercased() + s.dropFirst(), nil, icon: "exclamationmark.triangle.fill")
        default: show(live.status.isEmpty ? "Working" : live.status.capitalized, clip.isEmpty ? nil : clip,
                      icon: "mountain.2.fill")
        }
    }

    private func show(_ h: String, _ d: String?, icon: String) {
        headline = h
        detail = d
        self.icon = icon
    }

    /// Mounts again any share that dropped (quietly, with the login in the keychain). Returns what's still missing.
    private func keepMounted() async -> [String] {
        var out: [String] = []
        for p in config.shares + [config.edits] where !p.path.isEmpty {
            if let smb = p.smb, Mounts.mountedPath(smb) == nil {
                _ = try? await Mounts.mount(smb, allowUI: false)
            }
            if !FileManager.default.fileExists(atPath: p.path) { out.append(p.name) }
        }
        return out
    }

    // MARK: - Actions

    func installFromSetup(_ c: AppConfig, token: String, loginItem: Bool,
                          log: @escaping @Sendable (String) -> Void) async throws {
        var c = c
        c.paused = false
        try await Worker.install(c, token: token, log: log)
        c.installed = Paths.bundleStamp
        c.save()
        config = c
        self.token = token
        setLoginItem(loginItem)
        await refresh()
    }

    /// After a new version of the app: install its worker over the old one, keeping every setting.
    func update() async {
        busy = "Updating the worker…"
        await refresh()
        do {
            try await Worker.install(config, token: token) { [weak self] line in
                Task { @MainActor in self?.updateLog.append(line) }
            }
            config.installed = Paths.bundleStamp
            config.paused = false
            config.save()
            busy = nil
        } catch {
            busy = nil
            show("Updating the worker failed", error.localizedDescription, icon: "exclamationmark.triangle.fill")
            return
        }
        await refresh()
    }

    /// Resume after a pause from the mesh view.
    func resumeRemote() async {
        do { try await server?.post("/api/workers/pause", ["worker": config.workerName, "paused": false]) }
        catch { show("Couldn't resume", error.localizedDescription, icon: "exclamationmark.triangle.fill"); return }
        await refresh()
    }

    func togglePause() async {
        if config.paused {
            if await Worker.resume() { config.paused = false }
        } else {
            await Worker.pause()
            config.paused = true
        }
        config.save()
        await refresh()
    }

    var opensAtLogin: Bool { SMAppService.mainApp.status == .enabled }

    func setLoginItem(_ on: Bool) {
        do {
            if on { try SMAppService.mainApp.register() } else { try SMAppService.mainApp.unregister() }
        } catch {
            NSLog("CampMemories: login item: \(error.localizedDescription)")
        }
        objectWillChange.send()
    }

    func open(_ path: String) {
        guard let base = server?.base, let url = URL(string: path, relativeTo: base) else { return }
        NSWorkspace.shared.open(url)
    }
}
