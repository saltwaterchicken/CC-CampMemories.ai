// The setup window: server, footage shares, edits folder, this Mac, install.

import AppKit
import SwiftUI

struct SetupView: View {
    @ObservedObject var model: AppModel
    var close: () -> Void

    @State private var address: String
    @State private var token: String
    @State private var shares: [Place]
    @State private var edits: Place
    @State private var name: String
    @State private var connected: Server? = nil
    @State private var message: String? = nil
    @State private var checking = false
    @State private var log: [String] = []
    @State private var installing = false
    @State private var done = false
    @State private var loginItem = true
    @State private var ffmpegFound = Paths.ffmpeg != nil

    init(model: AppModel, close: @escaping () -> Void) {
        self.model = model
        self.close = close
        let c = model.config
        _address = State(initialValue: c.server)
        _token = State(initialValue: model.token)
        _shares = State(initialValue: c.shares)
        _edits = State(initialValue: c.edits)
        _name = State(initialValue: c.workerName)
    }

    var body: some View {
        Form {
            Section {
                TextField("Address", text: $address, prompt: Text("nas.local or 192.168.1.20"))
                SecureField("Token", text: $token, prompt: Text("from token.txt in the server's data folder"))
                HStack {
                    Button("Choose token.txt…", action: chooseToken)
                    Spacer()
                    if checking { ProgressView().controlSize(.small) }
                    Button(connected == nil ? "Connect" : "Connect again") { Task { await connect() } }
                        .keyboardShortcut(.defaultAction)
                        .disabled(address.isEmpty || token.isEmpty || checking || installing)
                }
                if let message { Text(message).foregroundStyle(connected == nil ? Theme.red : Theme.dim) }
            } header: {
                Text("1. The server on the NAS")
            }

            Section {
                if connected == nil {
                    Text("Connect to the server first.").foregroundStyle(.secondary)
                } else if shares.isEmpty {
                    Text("The server doesn't watch any shares yet. Add one in its compose.yaml.").foregroundStyle(Theme.red)
                }
                ForEach($shares) { $share in
                    PlaceRow(place: $share, server: connected, chooseNote: "Choose where the \(share.name) share "
                             + "is on this Mac")
                }
            } header: {
                Text("2. Footage shares")
            } footer: {
                Text("The Mac reads the clips from these. macOS asks for the NAS login once and can keep it in the "
                     + "keychain. The app mounts them again if they drop.").foregroundStyle(.secondary)
            }

            Section {
                TextField("Share name on the NAS", text: $edits.name)
                PlaceRow(place: $edits, server: connected, chooseNote: "Choose the folder for finished videos",
                         showName: false)
            } header: {
                Text("3. Where finished videos go")
            } footer: {
                Text("A share for edits, for example \"CampMemories Edits\". Mount it, or choose any folder.")
                    .foregroundStyle(.secondary)
            }

            Section {
                TextField("This Mac's name on the server", text: $name)
                if Paths.hasBundledFFmpeg {
                    Label("ffmpeg included", systemImage: "checkmark.circle").foregroundStyle(Theme.accent)
                } else if ffmpegFound {
                    Label("ffmpeg found", systemImage: "checkmark.circle").foregroundStyle(Theme.accent)
                } else {
                    VStack(alignment: .leading, spacing: 6) {
                        Label("ffmpeg isn't installed. In Terminal (with Homebrew from brew.sh):",
                              systemImage: "exclamationmark.triangle").foregroundStyle(Theme.amber)
                        HStack {
                            Text("brew install ffmpeg").font(.system(.body, design: .monospaced)).textSelection(.enabled)
                            Button("Copy") {
                                NSPasteboard.general.clearContents()
                                NSPasteboard.general.setString("brew install ffmpeg", forType: .string)
                            }
                            Button("Check again") { ffmpegFound = Paths.ffmpeg != nil }
                        }
                    }
                }
            } header: {
                Text("4. This Mac")
            }

            Section {
                Toggle("Open CC CampMemories.ai at login (keeps the shares mounted)", isOn: $loginItem)
                HStack {
                    if let why = notReady { Text(why).foregroundStyle(.secondary) }
                    Spacer()
                    if installing { ProgressView().controlSize(.small) }
                    if done {
                        Button("Close", action: close).keyboardShortcut(.defaultAction)
                    } else {
                        Button(model.config.isSetUp ? "Save and restart the worker" : "Install and start") {
                            Task { await install() }
                        }
                        .disabled(notReady != nil || installing)
                    }
                }
                if !log.isEmpty {
                    ScrollViewReader { proxy in
                        ScrollView {
                            VStack(alignment: .leading, spacing: 1) {
                                ForEach(Array(log.enumerated()), id: \.offset) { i, line in
                                    Text(line).font(.system(size: 11, design: .monospaced)).id(i)
                                        .frame(maxWidth: .infinity, alignment: .leading)
                                }
                            }
                        }
                        .frame(height: 150)
                        .onChange(of: log.count) { _, n in proxy.scrollTo(n - 1, anchor: .bottom) }
                    }
                }
                if done {
                    Label("The worker is running. It shows in the menu bar; you can close this window.",
                          systemImage: "checkmark.circle.fill").foregroundStyle(Theme.accent)
                }
            } header: {
                Text("5. Install")
            } footer: {
                Text("The first install downloads Python and the worker's packages (a few GB); the first clip it "
                     + "indexes downloads the speech, picture and describing models (about 8 GB).").foregroundStyle(.secondary)
            }
        }
        .formStyle(.grouped)
        // The black theme of the mesh view, live page and Settings, with their blue accent
        .scrollContentBackground(.hidden)
        .background(Theme.win)
        .tint(Theme.accent)
        .environment(\.colorScheme, .dark)
        .frame(minWidth: 600, minHeight: 640)
        .task { if !address.isEmpty && !token.isEmpty { await connect() } }
    }

    private var notReady: String? {
        if connected == nil { return "Connect to the server first." }
        if !shares.contains(where: { !$0.path.isEmpty }) { return "Mount or choose at least one footage share." }
        if edits.path.isEmpty { return "Choose where finished videos go." }
        if !ffmpegFound { return "Install ffmpeg first." }
        if name.trimmingCharacters(in: .whitespaces).isEmpty { return "Give this Mac a name." }
        return nil
    }

    private func chooseToken() {
        let panel = NSOpenPanel()
        panel.message = "Choose token.txt (from the server's data folder)"
        panel.allowsMultipleSelection = false
        guard panel.runModal() == .OK, let url = panel.url,
              let text = try? String(contentsOf: url, encoding: .utf8) else { return }
        token = text.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private func connect() async {
        guard let base = Server.address(address) else {
            message = "That doesn't look like an address."
            return
        }
        checking = true
        defer { checking = false }
        let s = Server(base: base, token: token.trimmingCharacters(in: .whitespacesAndNewlines))
        do {
            let names = try await s.check()
            connected = s
            address = base.absoluteString
            // Keep what was set up before for shares that are still there; add new ones.
            shares = names.map { n in shares.first(where: { $0.name == n }) ?? Place(name: n) }
            message = "Connected. The server watches: \(names.isEmpty ? "no shares yet" : names.joined(separator: ", "))."
        } catch {
            connected = nil
            message = error.localizedDescription
        }
    }

    private func install() async {
        guard let s = connected else { return }
        installing = true
        log = []
        var c = model.config
        c.server = s.base.absoluteString
        c.shares = shares.filter { !$0.path.isEmpty }
        c.edits = edits
        c.workerName = name.trimmingCharacters(in: .whitespaces)
        do {
            try await model.installFromSetup(c, token: s.token, loginItem: loginItem) { line in
                Task { @MainActor in log.append(line) }
            }
            done = true
        } catch {
            log.append("⚠︎ " + error.localizedDescription)
        }
        installing = false
    }
}

/// One share or folder: where it is on this Mac, with buttons to mount it from the NAS or choose a folder.
struct PlaceRow: View {
    @Binding var place: Place
    var server: Server?
    var chooseNote: String
    var showName = true
    @State private var mounting = false
    @State private var error: String? = nil

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                if showName { Text(place.name).bold() }
                Spacer()
                if place.path.isEmpty {
                    Text("Not on this Mac yet").foregroundStyle(.secondary)
                } else if FileManager.default.fileExists(atPath: place.path) {
                    Label(place.path, systemImage: "checkmark.circle").foregroundStyle(Theme.accent).lineLimit(1)
                        .truncationMode(.middle)
                } else {
                    Label("\(place.path) (not mounted now)", systemImage: "exclamationmark.triangle")
                        .foregroundStyle(Theme.amber).lineLimit(1).truncationMode(.middle)
                }
            }
            HStack {
                Button("Mount from the NAS") { Task { await mount() } }
                    .disabled(server == nil || place.name.isEmpty || mounting)
                Button("Choose folder…", action: choose)
                if mounting { ProgressView().controlSize(.small) }
            }
            if let error { Text(error).foregroundStyle(Theme.red).font(.callout) }
        }
    }

    private func mount() async {
        guard let server else { return }
        mounting = true
        defer { mounting = false }
        let smb = server.smbURL(share: place.name)
        do {
            place.path = try await Mounts.mount(smb, allowUI: true)
            place.smb = smb
            error = nil
        } catch {
            self.error = error.localizedDescription
        }
    }

    private func choose() {
        let panel = NSOpenPanel()
        panel.message = chooseNote
        panel.canChooseFiles = false
        panel.canChooseDirectories = true
        panel.canCreateDirectories = true
        if !place.path.isEmpty { panel.directoryURL = URL(fileURLWithPath: place.path) }
        guard panel.runModal() == .OK, let url = panel.url else { return }
        place.path = url.path
        // A folder on a mounted NAS share: remember the share, so it's mounted again if it drops.
        let remote = (try? url.resourceValues(forKeys: [.volumeURLForRemountingKey]))?.volumeURLForRemounting
        place.smb = remote?.scheme?.lowercased() == "smb" ? remote?.absoluteString : nil
        error = nil
    }
}
