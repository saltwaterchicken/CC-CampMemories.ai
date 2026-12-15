// Licence keys, the same as the other CC apps (CC Media Sherpa, CC Frame Puller): a small JSON payload (email,
// issued, expires) signed with an Ed25519 private key that never leaves the developer's Mac. The app holds only the
// public key, so it tells a real key from a made-up or edited one with no network. One key works for every CC app.
// Keys are made with the licensing tool kept with CC Media Sherpa. The key is kept on the NAS for every Mac
// (`licence_key` in /api/settings); each Mac checks it here. Nothing is locked yet when there's no valid key.

import CryptoKit
import Foundation

struct License: Equatable, Sendable {
    let email: String
    let issued: Date
    /// The last day the key works, through to midnight at its end.
    let expires: Date

    static let prefix = "CI1-"
    /// The public half of the CC apps' signing key (raw 32 bytes, base64). It can only check keys, not make them.
    static let publicKey = "33iAPEf7BbV7e01LWg+WO/Jc1CP1fTDJNX3O92IYWIY="
    /// How far behind the latest date seen the clock may be before it counts as turned back.
    static let clockAllowance: TimeInterval = 2 * 24 * 3600
    /// From this many days before the end, a reminder to renew shows.
    static let reminderDays = 14

    enum Status: Equatable, Sendable {
        case valid(License)
        case expired(License)
        case clockTurnedBack(License, lastSeen: Date)
        case invalid(String)
        case missing

        var license: License? {
            switch self {
            case let .valid(l), let .expired(l), let .clockTurnedBack(l, _): l
            case .invalid, .missing: nil
            }
        }

        var isValid: Bool { if case .valid = self { true } else { false } }

        /// One line for About and the menu.
        var summary: String {
            switch self {
            case let .valid(l): "Licensed to \(l.email)"
            case .missing: "Not licensed yet"
            case .expired: "Licence ran out"
            case .clockTurnedBack: "Licence: check the Mac's clock"
            case .invalid: "Licence key not valid"
            }
        }

        /// What's wrong, in plain words; nil when valid.
        var problem: String? {
            switch self {
            case .valid: nil
            case .missing: "Enter your licence key: the same key as CC Media Sherpa and CC Frame Puller."
            case let .invalid(reason): reason
            case let .expired(l): "This key ran out on \(License.format(l.expires)). Ask for a new key to renew."
            case let .clockTurnedBack(_, lastSeen):
                "The Mac's clock is set earlier than \(License.format(lastSeen)), a date CampMemories.ai has already "
                    + "seen. Set the right date and time in System Settings › General › Date & Time."
            }
        }
    }

    var end: Date { Calendar.current.date(byAdding: .day, value: 1, to: expires) ?? expires }

    func daysLeft(at now: Date) -> Int {
        let c = Calendar.current
        return max(0, c.dateComponents([.day], from: c.startOfDay(for: now), to: end).day ?? 0)
    }

    /// Checks a pasted key. Spaces and line breaks anywhere are ignored, as email apps break long lines.
    static func check(_ key: String?, now: Date = Date(), lastSeen: Date? = nil, publicKey: String = License.publicKey) -> Status {
        guard let key else { return .missing }
        let cleaned = key.filter { !$0.isWhitespace }
        guard !cleaned.isEmpty else { return .missing }
        guard cleaned.uppercased().hasPrefix(prefix) else {
            return .invalid("That isn't a licence key: keys start with \(prefix).")
        }
        let parts = cleaned.dropFirst(prefix.count).split(separator: ".", omittingEmptySubsequences: false)
        guard parts.count == 2, let payload = b64url(parts[0]), let signature = b64url(parts[1]) else {
            return .invalid("That key is incomplete. Copy the whole key from the email, from \(prefix) to the end.")
        }
        guard let keyData = Data(base64Encoded: publicKey),
              let verifier = try? Curve25519.Signing.PublicKey(rawRepresentation: keyData),
              verifier.isValidSignature(signature, for: payload) else {
            return .invalid("That key isn't valid. Copy it again from the email, or ask for a new one.")
        }
        guard let fields = try? JSONDecoder().decode(Payload.self, from: payload), fields.v == 1,
              let issued = day(fields.issued), let expires = day(fields.expires) else {
            return .invalid("That key is from a newer version. Update the app, or ask for a new key.")
        }
        let license = License(email: fields.email, issued: issued, expires: expires)
        if let lastSeen, now < lastSeen.addingTimeInterval(-clockAllowance) {
            return .clockTurnedBack(license, lastSeen: lastSeen)
        }
        return now >= license.end ? .expired(license) : .valid(license)
    }

    struct Payload: Codable, Equatable, Sendable {
        var email: String
        var issued: String
        var expires: String
        var v: Int
    }

    static func format(_ date: Date) -> String { date.formatted(date: .long, time: .omitted) }

    static func day(_ text: String) -> Date? {
        let p = text.split(separator: "-").compactMap { Int($0) }
        guard p.count == 3 else { return nil }
        return Calendar.current.date(from: DateComponents(year: p[0], month: p[1], day: p[2]))
    }

    static func b64url(_ text: Substring) -> Data? {
        var s = text.replacingOccurrences(of: "-", with: "+").replacingOccurrences(of: "_", with: "/")
        s += String(repeating: "=", count: (4 - s.count % 4) % 4)
        return Data(base64Encoded: s)
    }

    /// The latest date this Mac has seen, kept so a clock turned back is caught. It never moves backward.
    static func lastSeen(now: Date = Date()) -> Date? {
        let d = UserDefaults.standard
        let seen = d.object(forKey: "licenceLastSeen") as? Date
        d.set(max(seen ?? now, now), forKey: "licenceLastSeen")
        return seen
    }
}
