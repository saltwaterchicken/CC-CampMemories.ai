// About CC CampMemories.ai: the logo, the version and build, who it's licensed to, Capture Camp Media's details,
// and the credits and licences for what the app carries (FFmpeg under the LGPL, uv). Our own small window, made to
// look like the standard Mac About box, so the logo can hide something: five clicks on it call `About.secret`.

import AppKit
import SwiftUI

@MainActor
enum About {
    static let company = "Capture Camp Media"
    static let website = URL(string: "https://www.capturecampmedia.com")!
    static let email = "capturecampmedia@icloud.com"
    static let copyright = "© 2026 Capture Camp Media"
    static let aboutName = "CampMemories.ai by Capture Camp"

    /// What five clicks on the logo open. Nothing yet: the hidden game comes later.
    static var secret: (@MainActor () -> Void)?

    /// "0.1.0 (608f97a)": the version people see, and the commit it was built from.
    static var version: String {
        let shown = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "development build"
        return Paths.build == "development" ? shown : "\(shown) (\(Paths.build))"
    }

    /// The FFmpeg version the app carries ("9.1"), as the build wrote it.
    static var ffmpegVersion: String? {
        let f = Paths.resources.appending(path: "worker/ffmpeg-version")
        return (try? String(contentsOf: f, encoding: .utf8))?.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    static var licenses: URL { Paths.resources.appending(path: "licenses") }

    private static var window: NSWindow?

    static func show(model: AppModel) {
        if window == nil {
            let w = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 340, height: 480),
                             styleMask: [.titled, .closable], backing: .buffered, defer: false)
            w.title = ""
            w.titlebarAppearsTransparent = true
            w.isReleasedWhenClosed = false
            w.level = .floating          // a menu bar app has no Dock icon to bring it back, so it stays on top
            let v = NSHostingView(rootView: AboutView(model: model))
            w.contentView = v
            w.setContentSize(v.fittingSize)
            w.center()
            window = w
        }
        NSApp.activate(ignoringOtherApps: true)
        window?.makeKeyAndOrderFront(nil)
    }
}

struct AboutView: View {
    @ObservedObject var model: AppModel
    @State private var clicks: [Date] = []

    var body: some View {
        VStack(spacing: 6) {
            Image(nsImage: NSApp.applicationIconImage)
                .resizable()
                .frame(width: 96, height: 96)
                .contentShape(Rectangle())
                .onTapGesture { logoClicked() }
                .accessibilityLabel("CampMemories.ai logo")
            Text(About.aboutName).font(.system(size: 14, weight: .bold))
            Text("Version \(About.version)").font(.caption).foregroundStyle(.secondary).textSelection(.enabled)
            Text(model.licence.summary).font(.caption).foregroundStyle(.secondary).textSelection(.enabled)
                .padding(.bottom, 6)

            Text(About.company).font(.caption.bold())
            Link(About.website.host() ?? About.website.absoluteString, destination: About.website).font(.caption)
            Link(About.email, destination: URL(string: "mailto:\(About.email)")!).font(.caption)
            Text(About.copyright).font(.caption).foregroundStyle(.secondary)

            Divider().padding(.vertical, 8)

            VStack(spacing: 4) {
                Text("Acknowledgements").font(.caption.bold())
                Text("Uses FFmpeg \(About.ffmpegVersion ?? "") (ffmpeg.org), built from its unchanged source and "
                     + "licensed under the GNU LGPL, version 2.1 or later. FFmpeg is a trademark of Fabrice Bellard.")
                HStack(spacing: 12) {
                    Link("FFmpeg source", destination: URL(string: "https://ffmpeg.org/releases/ffmpeg-\(About.ffmpegVersion ?? "9.1").tar.xz")!)
                    Link("How it's built", destination: URL(string: "https://github.com/saltwaterchicken/CC-CampMemories.ai/blob/prototype-season-pool/mac-app/ffmpeg/build-ffmpeg.sh")!)
                }
                .foregroundStyle(Color.accentColor)
                Text("Uses uv by Astral, licensed under MIT or Apache 2.0.").padding(.top, 4)
                Button("Show the licences") { NSWorkspace.shared.open(About.licenses) }
                    .controlSize(.small)
                    .padding(.top, 4)
            }
            .font(.caption)
            .foregroundStyle(.secondary)
            .multilineTextAlignment(.center)
        }
        .padding(.horizontal, 24)
        .padding(.bottom, 20)
        .frame(width: 340)
        .fixedSize(horizontal: false, vertical: true)
    }

    /// Five clicks on the logo within three seconds open the hidden thing (when there is one).
    private func logoClicked() {
        let now = Date()
        clicks = clicks.filter { now.timeIntervalSince($0) < 3 } + [now]
        if clicks.count >= 5 {
            clicks = []
            About.secret?()
        }
    }
}
