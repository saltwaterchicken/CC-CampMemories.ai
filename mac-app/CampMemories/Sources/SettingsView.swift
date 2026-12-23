// Settings… (menu bar): a small window that stays on top, in the black theme of the mesh view and live page, with
// a blue accent. Three tabs: Licence (the key kept on the NAS for every Mac), Notifications (ntfy alerts the NAS
// sends) and Cloud AI (CloudTab.swift: the Anthropic API key and the monthly cap). Setup is shown greyed out for later. Mock-up: docs/settings-mockup.html.

import AppKit
import SwiftUI

enum Theme {
    static let bg = Color(hex: 0x04060B), win = Color(hex: 0x070A11), pane = Color(hex: 0x0B1019)
    static let line = Color(hex: 0x1D2534), ink = Color(hex: 0xE9EDF5), dim = Color(hex: 0x8B95A8)
    static let accent = Color(hex: 0x6AA8FF), amber = Color(hex: 0xF2B45A), red = Color(hex: 0xFF6B5E)
}

extension Color {
    init(hex: UInt32) {
        self.init(red: Double(hex >> 16 & 0xFF) / 255, green: Double(hex >> 8 & 0xFF) / 255, blue: Double(hex & 0xFF) / 255)
    }
}

@MainActor
enum SettingsWindow {
    private static var window: NSWindow?

    static func show(model: AppModel, tab: SettingsTab = .licence) {
        if window == nil {
            let w = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 520, height: 600),
                             styleMask: [.titled, .closable], backing: .buffered, defer: false)
            w.isReleasedWhenClosed = false
            w.level = .floating
            w.appearance = NSAppearance(named: .darkAqua)
            w.backgroundColor = NSColor(Theme.win)
            w.titlebarAppearsTransparent = true
            w.title = "Settings"
            w.contentView = NSHostingView(rootView: SettingsView(model: model, start: tab) { [weak w] in w?.title = $0 })
            w.center()
            window = w
        }
        NSApp.activate(ignoringOtherApps: true)
        window?.makeKeyAndOrderFront(nil)
    }
}

enum SettingsTab: String, CaseIterable { case licence = "Licence", notifications = "Notifications", cloud = "Cloud AI" }

/// What the NAS keeps: the ntfy settings and the licence key.
@MainActor
final class SettingsState: ObservableObject {
    @Published var loaded = false
    @Published var error: String?
    @Published var ntfyServer = "https://ntfy.sh"
    @Published var topic = ""
    @Published var events: [String: Bool] = [:]
    @Published var testResult: (ok: Bool, text: String)?
    @Published var saving = false

    func load(_ server: Server?) async {
        guard let server else { error = "Connect this Mac to the server first (Setup…)."; return }
        do {
            apply(try await server.get("/api/settings"))
            error = nil
            loaded = true
        } catch {
            self.error = error.localizedDescription
        }
    }

    private func apply(_ s: [String: Any]) {
        guard let n = s["ntfy"] as? [String: Any] else { return }
        ntfyServer = n["server"] as? String ?? "https://ntfy.sh"
        topic = n["topic"] as? String ?? ""
        events = n["events"] as? [String: Bool] ?? [:]
    }

    /// Saves the ntfy settings on the NAS. Returns false (with the reason shown) if the NAS refused them.
    @discardableResult
    func saveNtfy(_ server: Server?) async -> Bool {
        guard let server else { return false }
        saving = true
        defer { saving = false }
        do {
            apply(try await server.post("/api/settings", ["ntfy": ["server": ntfyServer, "topic": topic, "events": events]]))
            error = nil
            return true
        } catch {
            self.error = error.localizedDescription
            return false
        }
    }

    func sendTest(_ server: Server?) async {
        testResult = nil
        guard await saveNtfy(server), let server else { return }
        do {
            try await server.post("/api/notify/test", [:], timeout: 20)
            testResult = (true, "Sent. It should be on your phone in a few seconds.")
        } catch {
            testResult = (false, error.localizedDescription)
        }
    }

    /// "campmemories-" and 24 random hex digits: long enough that nobody guesses it.
    static func newTopic() -> String {
        "campmemories-" + (0..<12).map { _ in String(format: "%02x", UInt8.random(in: 0...255)) }.joined()
    }
}

struct SettingsView: View {
    @ObservedObject var model: AppModel
    @StateObject private var state = SettingsState()
    @State private var tab: SettingsTab
    var setTitle: (String) -> Void

    init(model: AppModel, start: SettingsTab, setTitle: @escaping (String) -> Void) {
        self.model = model
        _tab = State(initialValue: start)
        self.setTitle = setTitle
    }

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 4) {
                tabButton(.licence, "key")
                tabButton(.notifications, "bell")
                tabButton(.cloud, "cloud")
                VStack(spacing: 3) {
                    Image(systemName: "gearshape").font(.system(size: 18)).frame(height: 24)
                    Text("Setup (later)").font(.system(size: 11))
                }
                .frame(minWidth: 74).padding(.vertical, 6).padding(.horizontal, 10)
                .foregroundStyle(Theme.dim.opacity(0.45))
                .help("Later: Setup could move in here, with a wizard for first-time setup")
            }
            .padding(.bottom, 10)
            Rectangle().fill(Theme.line).frame(height: 1)
            Group {
                switch tab {
                case .licence: LicenceTab(model: model)
                case .notifications: NotificationsTab(model: model, state: state)
                case .cloud: CloudTab(model: model)
                }
            }
            .padding(.horizontal, 26).padding(.top, 20).padding(.bottom, 24)
        }
        .frame(width: 520)
        .fixedSize(horizontal: false, vertical: true)
        .background(Theme.win)
        .foregroundStyle(Theme.ink)
        .tint(Theme.accent)
        .environment(\.colorScheme, .dark)
        .onAppear { setTitle(tab.rawValue) }
        .task { await state.load(model.server); await model.refreshLicence() }
    }

    private func tabButton(_ t: SettingsTab, _ symbol: String) -> some View {
        Button {
            tab = t
            setTitle(t.rawValue)
        } label: {
            VStack(spacing: 3) {
                Image(systemName: symbol).font(.system(size: 18)).frame(height: 24)
                Text(t.rawValue).font(.system(size: 11))
            }
            .frame(minWidth: 74).padding(.vertical, 6).padding(.horizontal, 10)
            .foregroundStyle(tab == t ? Theme.accent : Theme.dim)
            .background(RoundedRectangle(cornerRadius: 7).fill(tab == t ? Theme.accent.opacity(0.13) : .clear))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
    }
}

// MARK: - Pieces

struct Panel<Content: View>: View {
    @ViewBuilder var content: Content
    var body: some View {
        VStack(alignment: .leading, spacing: 0) { content }
            .padding(.horizontal, 14).padding(.vertical, 4)
            .background(RoundedRectangle(cornerRadius: 9).fill(Theme.pane))
            .overlay(RoundedRectangle(cornerRadius: 9).stroke(Theme.line))
    }
}

struct PanelRow<Content: View>: View {
    var label: String?
    var last = false
    @ViewBuilder var content: Content
    var body: some View {
        VStack(spacing: 0) {
            HStack(alignment: .center, spacing: 10) {
                if let label { Text(label).frame(width: 92, alignment: .leading) }
                content.frame(maxWidth: .infinity, alignment: .leading)
            }
            .padding(.vertical, 9)
            if !last { Rectangle().fill(Theme.line).frame(height: 1) }
        }
    }
}

struct Sub: View {
    var text: String
    init(_ text: String) { self.text = text }
    var body: some View { Text(text).font(.system(size: 11.5)).foregroundStyle(Theme.dim).fixedSize(horizontal: false, vertical: true) }
}

struct DarkButton: ButtonStyle {
    var primary = false
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .padding(.horizontal, 12).padding(.vertical, 4)
            .foregroundStyle(primary ? Theme.bg : Theme.ink)
            .fontWeight(primary ? .semibold : .regular)
            .background(RoundedRectangle(cornerRadius: 7).fill(primary ? Theme.accent : Color.white.opacity(configuration.isPressed ? 0.14 : 0.07)))
            .overlay(RoundedRectangle(cornerRadius: 7).stroke(primary ? .clear : Color.white.opacity(0.14)))
    }
}

struct DarkField: ViewModifier {
    func body(content: Content) -> some View {
        content.textFieldStyle(.plain)
            .padding(.horizontal, 8).padding(.vertical, 5)
            .background(RoundedRectangle(cornerRadius: 6).fill(Theme.bg))
            .overlay(RoundedRectangle(cornerRadius: 6).stroke(Theme.line))
    }
}

// MARK: - Licence

struct LicenceTab: View {
    @ObservedObject var model: AppModel
    @State private var editing = false
    @State private var key = ""
    @State private var problem: String?
    @State private var saving = false

    var body: some View {
        let status = model.licence
        VStack(alignment: .leading, spacing: 14) {
            if let l = status.license, status.isValid, l.daysLeft(at: Date()) <= License.reminderDays {
                note("Your licence runs out in \(l.daysLeft(at: Date())) day(s).",
                     "Ask Capture Camp Media for a new key, then press Enter New Key.")
            } else if !status.isValid, status.license != nil, let p = status.problem {
                note("Licence not in use", p)
            }
            if editing || status.license == nil {
                Panel {
                    PanelRow(label: "Status", last: true) { badge(status) }
                }
                Text("Licence key").font(.system(size: 13, weight: .semibold))
                TextEditor(text: $key)
                    .font(.system(size: 11.5, design: .monospaced))
                    .scrollContentBackground(.hidden)
                    .padding(6).frame(height: 64)
                    .background(RoundedRectangle(cornerRadius: 6).fill(Theme.bg))
                    .overlay(RoundedRectangle(cornerRadius: 6).stroke(Theme.line))
                Sub("Paste the whole key from the email, from CI1- to the end. The same key works for CC Media Sherpa and "
                    + "CC Frame Puller. It's saved on the NAS, so you enter it once for every Mac. Each Mac checks it "
                    + "itself, offline.")
                if let problem { Text(problem).font(.system(size: 11.5)).foregroundStyle(Theme.red) }
                HStack {
                    Spacer()
                    if editing { Button("Cancel") { editing = false; problem = nil; key = "" }.buttonStyle(DarkButton()) }
                    Button(saving ? "Saving…" : "Activate") { Task { await activate() } }
                        .buttonStyle(DarkButton(primary: true)).disabled(saving)
                }
            } else if let l = status.license {
                Panel {
                    PanelRow(label: "Status") { badge(status) }
                    PanelRow(label: "Licensed to") { Text(l.email).textSelection(.enabled) }
                    PanelRow(label: "Runs until") {
                        HStack(spacing: 4) {
                            Text(License.format(l.expires))
                            Text("(\(l.daysLeft(at: Date())) days left)").foregroundStyle(Theme.dim).font(.system(size: 11.5))
                        }
                    }
                    PanelRow(label: "Kept on", last: true) {
                        HStack(spacing: 4) { Text("the NAS"); Sub("— every Mac reads it from there") }
                    }
                }
                HStack { Spacer(); Button("Enter New Key…") { editing = true }.buttonStyle(DarkButton()) }
            }
        }
    }

    private func badge(_ s: License.Status) -> some View {
        HStack(spacing: 6) {
            Circle().fill(s.isValid ? Theme.accent : s.license != nil ? Theme.amber : Theme.dim).frame(width: 8, height: 8)
            Text(s.isValid ? "Licensed" : s.summary).fontWeight(.semibold)
        }
    }

    private func note(_ title: String, _ text: String) -> some View {
        HStack(alignment: .top, spacing: 10) {
            Text("⚠︎").foregroundStyle(Theme.amber)
            VStack(alignment: .leading, spacing: 2) { Text(title).fontWeight(.semibold); Sub(text) }
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 12).padding(.vertical, 9)
        .background(RoundedRectangle(cornerRadius: 8).fill(Theme.amber.opacity(0.12)))
        .overlay(RoundedRectangle(cornerRadius: 8).stroke(Theme.amber.opacity(0.3)))
    }

    /// Checks the key here first, then keeps it on the NAS for every Mac.
    private func activate() async {
        let checked = License.check(key, lastSeen: License.lastSeen())
        guard checked.isValid else {
            problem = checked.problem ?? "That key can't be used."
            return
        }
        guard let server = model.server else { problem = "Connect this Mac to the server first (Setup…)."; return }
        saving = true
        defer { saving = false }
        do {
            try await server.post("/api/settings", ["licence_key": key.filter { !$0.isWhitespace }])
            model.licence = checked
            editing = false
            problem = nil
            key = ""
        } catch {
            problem = error.localizedDescription
        }
    }
}

// MARK: - Notifications

struct NotificationsTab: View {
    @ObservedObject var model: AppModel
    @ObservedObject var state: SettingsState
    @State private var saveTask: Task<Void, Never>?

    static let alerts: [(key: String, title: String, text: String)] = [
        ("video", "A video is finished", "Its name, the Mac that made it, and its poster as the picture."),
        ("indexed", "Indexing is complete and caught up",
         "Sent when the pool is fully indexed again, but only after more than 25 clips were waiting, so a few new "
             + "clips don't set it off."),
        ("review", "Something needs a look", "A job failed twice and waits for you on the server page."),
        ("mac", "A Mac went offline or stopped", "Only while there's work waiting that it could have done."),
        ("night", "The night's work is done", "The queue is empty: how many videos were made and clips indexed."),
    ]

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            if let e = state.error { Text(e).font(.system(size: 12)).foregroundStyle(Theme.red) }
            Text("Phone and Watch alerts (ntfy)").font(.system(size: 13, weight: .semibold))
            Panel {
                PanelRow(label: "Server") {
                    TextField("https://ntfy.sh", text: $state.ntfyServer).modifier(DarkField()).onSubmit { save(now: true) }
                }
                PanelRow(label: "Topic") {
                    HStack(spacing: 8) {
                        TextField("Empty: alerts are off", text: $state.topic).modifier(DarkField()).onSubmit { save(now: true) }
                        Button("New topic") { state.topic = SettingsState.newTopic(); save(now: true) }.buttonStyle(DarkButton())
                    }
                }
                PanelRow(last: true) {
                    HStack(alignment: .center, spacing: 10) {
                        VStack(alignment: .leading, spacing: 4) {
                            Sub("Subscribe to this topic in the ntfy app on your iPhone. Anyone who knows it can read the "
                                + "alerts, so keep it long. The NAS sends them, so you hear about every Mac. Empty topic: "
                                + "alerts are off.")
                            if let r = state.testResult {
                                Text(r.text).font(.system(size: 11.5)).foregroundStyle(r.ok ? Theme.accent : Theme.red)
                            }
                        }
                        Button("Send a test") { Task { await state.sendTest(model.server) } }
                            .buttonStyle(DarkButton()).disabled(state.topic.isEmpty || !state.loaded)
                    }
                }
            }
            Text("Send an alert when…").font(.system(size: 13, weight: .semibold))
            Panel {
                ForEach(Array(Self.alerts.enumerated()), id: \.offset) { i, a in
                    PanelRow(last: i == Self.alerts.count - 1) {
                        Toggle(isOn: Binding(get: { state.events[a.key] ?? false },
                                             set: { state.events[a.key] = $0; save(now: true) })) {
                            VStack(alignment: .leading, spacing: 2) {
                                Text(a.title).fontWeight(.semibold)
                                Sub(a.text)
                            }
                        }
                        .toggleStyle(.checkbox)
                    }
                }
            }
            .disabled(!state.loaded)
            Sub("How \"A video is finished\" looks on the phone:")
            HStack(spacing: 10) {
                RoundedRectangle(cornerRadius: 4)
                    .fill(LinearGradient(colors: [Color(hex: 0x1B2547), Color(hex: 0x8A4A8F), Color(hex: 0xF2A35A)],
                                         startPoint: .topLeading, endPoint: .bottomTrailing))
                    .frame(width: 64, height: 36)
                VStack(alignment: .leading, spacing: 1) {
                    Text("Video finished: Lake Day (B)").font(.system(size: 12, weight: .semibold))
                    Sub("Made on Office mini.")
                }
                Spacer(minLength: 0)
            }
            .padding(.horizontal, 11).padding(.vertical, 9)
            .background(RoundedRectangle(cornerRadius: 10).fill(Theme.bg))
            .overlay(RoundedRectangle(cornerRadius: 10).stroke(Theme.line))
        }
        .onChange(of: state.ntfyServer) { save(now: false) }
        .onChange(of: state.topic) { save(now: false) }
        .onDisappear { save(now: true) }
    }

    /// Typing saves a second after the last key; buttons and ticks save at once.
    private func save(now: Bool) {
        guard state.loaded else { return }
        saveTask?.cancel()
        saveTask = Task {
            if !now { try? await Task.sleep(for: .seconds(1)) }
            guard !Task.isCancelled else { return }
            await state.saveNtfy(model.server)
        }
    }
}
