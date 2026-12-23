// Settings → Cloud AI: the one place to enter an Anthropic API key, kept on the NAS for every Mac (it's never shown
// again, only its last four characters), the monthly cap ($25 to start), and this month's spend. Claude is used
// only for videos ticked "Claude" on the Videos page; it gets text, never video or pictures (cloud.py).

import Foundation
import SwiftUI

@MainActor
final class CloudState: ObservableObject {
    @Published var loaded = false
    @Published var error: String?
    @Published var hasKey = false
    @Published var keyHint: String?
    @Published var cap = 25.0
    @Published var spent = 0.0
    @Published var month = ""
    @Published var readUSD = 0.06
    @Published var planUSD = 0.20
    @Published var measured = false

    func load(_ server: Server?) async {
        guard let server else { error = "Connect this Mac to the server first (Setup…)."; return }
        do {
            apply(try await server.get("/api/cloud"))
            error = nil
            loaded = true
        } catch {
            self.error = error.localizedDescription
        }
    }

    func apply(_ s: [String: Any]) {
        hasKey = s["has_key"] as? Bool ?? false
        keyHint = s["key_hint"] as? String
        cap = (s["cap_usd"] as? NSNumber)?.doubleValue ?? cap
        spent = (s["spent_usd"] as? NSNumber)?.doubleValue ?? 0
        month = s["month"] as? String ?? ""
        if let e = s["estimate"] as? [String: Any] {
            readUSD = (e["read_usd"] as? NSNumber)?.doubleValue ?? readUSD
            planUSD = (e["plan_usd"] as? NSNumber)?.doubleValue ?? planUSD
            measured = e["measured"] as? Bool ?? false
        }
    }

    @discardableResult
    func save(_ server: Server?, _ body: [String: Any]) async -> Bool {
        guard let server else { error = "Connect this Mac to the server first (Setup…)."; return false }
        do {
            apply(try await server.post("/api/cloud", body))
            error = nil
            return true
        } catch {
            self.error = error.localizedDescription
            return false
        }
    }

    /// Asks Anthropic about the model the worker uses: free, and it proves the key works before it's saved.
    /// (Swift has no official Anthropic SDK, so this one call is plain HTTP.)
    static func check(_ key: String) async -> String? {
        var r = URLRequest(url: URL(string: "https://api.anthropic.com/v1/models/claude-opus-5-5")!, timeoutInterval: 15)
        r.setValue(key, forHTTPHeaderField: "x-api-key")
        r.setValue("2026-10-21", forHTTPHeaderField: "anthropic-version")
        do {
            let (_, resp) = try await URLSession.shared.data(for: r)
            switch (resp as? HTTPURLResponse)?.statusCode ?? 0 {
            case 200: return nil
            case 401: return "Anthropic refused that key. Copy it again from console.anthropic.com (API keys)."
            case 403: return "That key isn't allowed to use Claude Opus 5.5."
            case 404: return "That key's account can't see Claude Opus 5.5."
            case let c: return "Anthropic answered \(c). Try again in a minute."
            }
        } catch {
            return "Couldn't reach Anthropic from this Mac: \(error.localizedDescription)"
        }
    }

    static func money(_ v: Double) -> String { String(format: "$%.2f", v) }
}

struct CloudTab: View {
    @ObservedObject var model: AppModel
    @StateObject private var state = CloudState()
    @State private var editing = false
    @State private var key = ""
    @State private var problem: String?
    @State private var working = false
    @State private var capText = ""

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            if let e = state.error { Text(e).font(.system(size: 12)).foregroundStyle(Theme.red) }
            Text("Claude (cloud AI)").font(.system(size: 13, weight: .semibold))
            Panel {
                PanelRow(label: "API key") {
                    HStack(spacing: 6) {
                        Circle().fill(state.hasKey ? Theme.accent : Theme.dim).frame(width: 8, height: 8)
                        Text(state.hasKey ? "Saved" : "None").fontWeight(.semibold)
                        if let h = state.keyHint, state.hasKey { Sub("ends \(h.replacingOccurrences(of: "…", with: ""))") }
                        Spacer(minLength: 0)
                        if state.hasKey && !editing {
                            Button("Replace…") { editing = true }.buttonStyle(DarkButton())
                            Button("Remove") { Task { await remove() } }.buttonStyle(DarkButton())
                        }
                    }
                }
                PanelRow(label: "Monthly cap") {
                    HStack(spacing: 6) {
                        Text("$")
                        TextField("25", text: $capText).modifier(DarkField()).frame(width: 70)
                            .onSubmit { Task { await saveCap() } }
                        Sub("a month; Claude stops for the month when it's reached, and videos are made on the Macs as usual")
                    }
                }
                PanelRow(label: "This month", last: true) {
                    VStack(alignment: .leading, spacing: 5) {
                        Text("\(CloudState.money(state.spent)) of \(CloudState.money(state.cap))"
                             + (state.month.isEmpty ? "" : "  (\(state.month))"))
                        GeometryReader { g in
                            ZStack(alignment: .leading) {
                                Capsule().fill(Theme.line)
                                Capsule().fill(state.spent >= state.cap ? Theme.amber : Theme.accent)
                                    .frame(width: g.size.width * min(1, state.cap > 0 ? state.spent / state.cap : 1))
                            }
                        }
                        .frame(height: 5)
                        Sub("About \(CloudState.money(state.readUSD + state.planUSD)) for a video with one version, "
                            + "\(CloudState.money(state.readUSD + 5 * state.planUSD)) with five"
                            + (state.measured ? " (from recent videos)." : " (a first guess until a few are made)."))
                    }
                }
            }
            .disabled(!state.loaded)
            if editing || (!state.hasKey && state.loaded) {
                Text(state.hasKey ? "New API key" : "Anthropic API key").font(.system(size: 13, weight: .semibold))
                SecureField("sk-ant-…", text: $key).modifier(DarkField()).onSubmit { Task { await saveKey() } }
                if let problem { Text(problem).font(.system(size: 11.5)).foregroundStyle(Theme.red) }
                HStack {
                    Sub("From console.anthropic.com → API keys. Usage is billed to that Anthropic account. It's checked "
                        + "with Anthropic, then kept on the NAS so every Mac can use it; it isn't shown again.")
                    Spacer()
                    if editing { Button("Cancel") { editing = false; key = ""; problem = nil }.buttonStyle(DarkButton()) }
                    Button(working ? "Checking…" : "Save") { Task { await saveKey() } }
                        .buttonStyle(DarkButton(primary: true)).disabled(working || key.isEmpty)
                }
            }
            Sub("Claude is used only for videos you tick Claude on (Videos page). It reads the Prompt and picks and "
                + "orders the moments, from text only: the Title, Description and Prompt, and one line per candidate "
                + "moment (day, camera, length, score, what the shot shows, what's said). Never video, pictures, file "
                + "names or paths. If Claude can't be used, the video is made on the Mac as usual and its report says why.")
        }
        .task {
            await state.load(model.server)
            capText = String(format: "%g", state.cap)
        }
        .onDisappear {
            if state.loaded, capText != String(format: "%g", state.cap) { Task { await saveCap() } }
        }
    }

    private func saveKey() async {
        let k = key.filter { !$0.isWhitespace }
        guard k.hasPrefix("sk-ant-") else { problem = "Anthropic API keys start with sk-ant-."; return }
        working = true
        defer { working = false }
        if let p = await CloudState.check(k) { problem = p; return }
        if await state.save(model.server, ["key": k]) {
            key = ""
            problem = nil
            editing = false
        }
    }

    private func remove() async {
        await state.save(model.server, ["key": ""])
    }

    private func saveCap() async {
        guard let v = Double(capText.replacingOccurrences(of: "$", with: "").trimmingCharacters(in: .whitespaces)),
              v >= 0, v <= 1000 else {
            state.error = "The monthly cap is 0 to 1000 dollars."
            return
        }
        if await state.save(model.server, ["cap_usd": v]) { capText = String(format: "%g", state.cap) }
    }
}
