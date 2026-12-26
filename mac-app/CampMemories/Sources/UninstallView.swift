// The Uninstall window: three checkboxes (Uninstall.Part), each with its size and the exact items, then Move to
// Trash. Removing the app or the worker quits the app, since what it runs on is gone.

import AppKit
import SwiftUI

@MainActor
enum UninstallWindow {
    private static var window: NSWindow?

    static func show(model: AppModel) {
        if window == nil {
            let w = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 560, height: 560),
                             styleMask: [.titled, .closable], backing: .buffered, defer: false)
            w.isReleasedWhenClosed = false
            w.level = .floating
            w.appearance = NSAppearance(named: .darkAqua)
            w.backgroundColor = NSColor(Theme.win)
            w.titlebarAppearsTransparent = true
            w.title = "Uninstall CC CampMemories.ai"
            w.contentView = NSHostingView(rootView: UninstallView(model: model) { [weak w] in w?.close() })
            w.center()
            window = w
        }
        NSApp.activate(ignoringOtherApps: true)
        window?.makeKeyAndOrderFront(nil)
    }
}

struct UninstallView: View {
    @ObservedObject var model: AppModel
    var close: () -> Void
    @State private var items: [Uninstall.Part: [URL]] = [:]
    @State private var sizes: [Uninstall.Part: Int64] = [:]
    @State private var ticked: Set<Uninstall.Part> = []
    @State private var confirming = false
    @State private var working = false
    @State private var result: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("Uninstall CC CampMemories.ai").font(.title2.bold()).foregroundStyle(Theme.ink)
            Text("Tick what to remove from this Mac. Everything goes to the Trash, so Put Back works until you empty it. "
                 + "Your footage, its .cc-index folders, finished videos, the shares and everything on the NAS are "
                 + "never touched. To take this Mac off the server's list, use Forget on the mesh view.")
                .font(.callout).foregroundStyle(Theme.dim).fixedSize(horizontal: false, vertical: true)
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    ForEach(Uninstall.Part.allCases) { part in row(part) }
                }
            }
            if let result { Text(result).font(.callout).foregroundStyle(Theme.amber).fixedSize(horizontal: false, vertical: true) }
            HStack {
                Spacer()
                Button("Cancel", action: close)
                Button(working ? "Moving to the Trash…" : "Move to Trash") { confirming = true }
                    .keyboardShortcut(.defaultAction)
                    .disabled(ticked.isEmpty || working)
            }
        }
        .padding(22)
        .frame(width: 560, height: 560)
        .background(Theme.win)
        .task { await measure() }
        .confirmationDialog("Move what's ticked to the Trash?", isPresented: $confirming) {
            Button("Move to Trash", role: .destructive) { Task { await remove() } }
        } message: {
            Text(ticked.contains(.app) || ticked.contains(.worker)
                 ? "The worker stops now and the app quits when it's done. You can Put Back from the Trash."
                 : "You can Put Back from the Trash.")
        }
    }

    @ViewBuilder private func row(_ part: Uninstall.Part) -> some View {
        let urls = items[part] ?? []
        VStack(alignment: .leading, spacing: 4) {
            Toggle(isOn: Binding(get: { ticked.contains(part) }, set: { on in
                if on { ticked.insert(part) } else { ticked.remove(part) }
            })) {
                Text(part.title + (sizes[part].map { " · " + ByteCountFormatter.string(fromByteCount: $0, countStyle: .file) } ?? ""))
                    .font(.headline).foregroundStyle(Theme.ink)
            }
            .disabled(urls.isEmpty || working)
            Text(urls.isEmpty ? part.note + " Nothing of this is on this Mac." : part.note)
                .font(.caption).foregroundStyle(Theme.dim).fixedSize(horizontal: false, vertical: true)
            ForEach(urls.filter { $0.pathExtension != "refs" }, id: \.self) { u in
                Text(u.path.replacingOccurrences(of: Paths.home.path, with: "~"))
                    .font(.caption.monospaced()).foregroundStyle(Theme.dim).lineLimit(1).truncationMode(.middle)
            }
        }
        .padding(12)
        .background(RoundedRectangle(cornerRadius: 8).fill(Theme.pane))
    }

    private func measure() async {
        let found = Uninstall.items(home: Paths.home, app: Bundle.main.bundleURL)
        items = found
        let measured = await Task.detached {
            found.mapValues { Uninstall.size(of: $0) }
        }.value
        sizes = measured
    }

    private func remove() async {
        working = true
        defer { working = false }
        let parts = ticked
        if parts.contains(.worker) {
            await Worker.pause()                      // stop it first, so nothing is written while it goes
            model.setLoginItem(false)
        }
        var urls: [URL] = []
        // Looked up again: another app may have started using one of the shared model files since the window opened
        let now = Uninstall.items(home: Paths.home, app: Bundle.main.bundleURL)
        for p in [Uninstall.Part.worker, .models, .app] where parts.contains(p) {
            urls += (items[p] ?? []).filter((now[p] ?? []).contains)
        }
        let failed = await Task.detached { Uninstall.moveToTrash(urls) }.value
        if parts.contains(.worker) { Uninstall.removePreferences() }
        if failed.isEmpty {
            if parts.contains(.app) || parts.contains(.worker) { NSApp.terminate(nil); return }
            result = "Done: moved to the Trash."
        } else {
            result = "Couldn't move: " + failed.map { $0.url.lastPathComponent + " (" + $0.reason + ")" }.joined(separator: ", ")
        }
        await measure()
        ticked = ticked.filter { !(items[$0] ?? []).isEmpty }
    }
}
