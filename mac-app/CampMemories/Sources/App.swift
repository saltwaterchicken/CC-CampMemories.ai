// CC CampMemories.ai: the Mac's menu-bar app. It sets this Mac up as a CampMemories.ai worker (server, shares,
// edits folder, background worker), keeps the shares mounted, and shows what the worker is doing.
// Queuing videos happens on the server's page; "Open page" opens the mesh view, which links to everything else.

import AppKit
import SwiftUI

@main
struct CampMemoriesApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var delegate

    var body: some Scene {
        MenuBarExtra {
            MenuView(model: delegate.model, showSetup: delegate.showSetup)
        } label: {
            MenuIcon(model: delegate.model)
        }
    }
}

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    let model = AppModel()
    private var setupWindow: NSWindow?

    func applicationDidFinishLaunching(_ notification: Notification) {
        model.start()
        if !model.config.isSetUp { showSetup() }
    }

    /// Opening the app again while it runs (from Applications or Spotlight) shows the setup window.
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        showSetup()
        return false
    }

    func showSetup() {
        if setupWindow == nil {
            let w = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 640, height: 760),
                             styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
            w.title = "CC CampMemories.ai Setup"
            w.appearance = NSAppearance(named: .darkAqua)   // the app's black theme, whatever the Mac's own setting
            w.backgroundColor = NSColor(Theme.win)
            w.isReleasedWhenClosed = false
            w.contentView = NSHostingView(rootView: SetupView(model: model) { [weak w] in w?.close() })
            w.center()
            setupWindow = w
        }
        NSApp.activate(ignoringOtherApps: true)
        setupWindow?.makeKeyAndOrderFront(nil)
    }
}

struct MenuIcon: View {
    @ObservedObject var model: AppModel
    var body: some View {
        // Always the CC mark (brand/menubar.png, carried only by builds made with the logo), so people know where
        // the app lives: full while working, dimmed otherwise. Problems and pauses show in the menu, not the icon.
        // Builds without the logo (CI) keep the symbols.
        if let mark = MenuIcon.mark {
            Image(nsImage: model.icon == "mountain.2.fill" ? mark : MenuIcon.dimmed ?? mark)
        } else {
            Image(systemName: model.icon)
        }
    }

    static let mark: NSImage? = {
        guard let i = NSImage(contentsOf: Paths.resources.appending(path: "MenuIcon.png")) else { return nil }
        i.size = NSSize(width: 18, height: 18)   // 36 px drawn for Retina
        i.isTemplate = true                       // macOS colours it for a light or dark menu bar
        return i
    }()

    static let dimmed: NSImage? = mark.map { m in
        let i = NSImage(size: m.size, flipped: false) { r in m.draw(in: r, from: .zero, operation: .sourceOver, fraction: 0.55); return true }
        i.isTemplate = true
        return i
    }
}

struct MenuView: View {
    @ObservedObject var model: AppModel
    var showSetup: () -> Void

    var body: some View {
        Button("About CC CampMemories.ai") { About.show(model: model) }
        Divider()
        Text(model.headline)
        if let d = model.detail { Text(d) }
        if model.config.isSetUp {
            ForEach(model.problems.prefix(3), id: \.self) { Text("⚠︎ " + $0) }
            Divider()
            ForEach(model.config.shares) { s in
                Text((model.missing.contains(s.name) ? "⚠︎ " : "✓ ") + s.name)
            }
            Text((model.missing.contains(model.config.edits.name) ? "⚠︎ " : "✓ ") + "Edits: " + model.config.edits.name)
            Divider()
            if model.remotePaused {
                Button("Resume (paused from the mesh view)") { Task { await model.resumeRemote() } }
            }
            Button(model.config.paused ? "Resume the worker" : "Pause the worker") {
                Task { await model.togglePause() }
            }
            .disabled(model.busy != nil)
            Button("Open page") { model.open("/mesh") }   // the mesh view: the NAS opens Add footage, Videos the Videos tab, Details /live
            Button("Show the worker's log") { NSWorkspace.shared.open(Paths.log) }
        }
        Divider()
        Button("Setup…", action: showSetup)
        Button("Settings…") { SettingsWindow.show(model: model) }
        Toggle("Open at login", isOn: Binding(get: { model.opensAtLogin }, set: { model.setLoginItem($0) }))
        Text("Build " + Paths.build)
        Divider()
        Button("Uninstall CC CampMemories.ai…") { UninstallWindow.show(model: model) }
        Button(model.config.isSetUp ? "Quit (the worker keeps running)" : "Quit") { NSApp.terminate(nil) }
    }
}
