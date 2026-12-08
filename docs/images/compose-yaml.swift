// Draws docs/images/compose-yaml.png: the middle of nas-agent/compose.yaml as an editor shows it, with the lines
// to change highlighted and numbered, and the example values filled in. It reads the real file, so run it again
// after compose.yaml changes:   swift docs/images/compose-yaml.swift   (from the repository folder)

import AppKit

let repo = URL(fileURLWithPath: FileManager.default.currentDirectoryPath)
let text = try! String(contentsOf: repo.appending(path: "nas-agent/compose.yaml"), encoding: .utf8)
var lines = text.components(separatedBy: "\n")

// Which lines to mark (found by their content, not their number), the example value to show, and the label.
struct Mark { let find: String; let replace: (String, String)?; let label: String }
let marks: [Mark] = [
    Mark(find: "TZ: ", replace: nil, label: "Your time zone, e.g. America/New_York"),
    Mark(find: "CAMPMEMORIES_MAC_ADDRESS:", replace: ("\"\"", "\"a1:b2:c3:d4:e5:f6\""),
         label: "Only if the Mac may sleep: its Ethernet MAC address, between the quotes. Otherwise leave \"\""),
    Mark(find: "CAMPMEMORIES_WAKE_AT:", replace: nil, label: "When to wake it (only used with 2)"),
    Mark(find: "- /volume1/Footage:/footage/Footage", replace: nil,
         label: "Your footage share's exact name, in BOTH places"),
]
let first = lines.firstIndex { $0.hasPrefix("    environment:") }!
let last = lines.firstIndex { $0.contains("/volume1/docker/campmemories:/data") }!
var marked: [Int: Int] = [:]   // line index -> mark number
for (n, m) in marks.enumerated() {
    guard let i = lines.firstIndex(where: { $0.contains(m.find) }) else { fatalError("not found: \(m.find)") }
    marked[i] = n
    if let (a, b) = m.replace { lines[i] = lines[i].replacingOccurrences(of: a, with: b) }
}

let scale: CGFloat = 2
let font = NSFont.monospacedSystemFont(ofSize: 13, weight: .regular)
let bold = NSFont.monospacedSystemFont(ofSize: 13, weight: .semibold)
let lineH: CGFloat = 21
let gutter: CGFloat = 46, badgeW: CGFloat = 30, pad: CGFloat = 16
let shown = Array(first...last)
let codeW = shown.map { (lines[$0] as NSString).size(withAttributes: [.font: font]).width }.max()! + 24
let legendH = CGFloat(marks.count) * 26 + 22
let width = pad + badgeW + gutter + codeW + pad
let height = pad + CGFloat(shown.count) * lineH + pad + legendH + pad

let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: Int(width * scale), pixelsHigh: Int(height * scale),
                           bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
                           colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
rep.size = NSSize(width: width, height: height)
NSGraphicsContext.saveGraphicsState()
let ctx = NSGraphicsContext(bitmapImageRep: rep)!
NSGraphicsContext.current = ctx
// Draw top-down.
ctx.cgContext.translateBy(x: 0, y: height)
ctx.cgContext.scaleBy(x: 1, y: -1)
let flipped = NSGraphicsContext(cgContext: ctx.cgContext, flipped: true)
NSGraphicsContext.current = flipped

NSColor.white.setFill()
NSRect(x: 0, y: 0, width: width, height: height).fill()
let editor = NSRect(x: pad + badgeW, y: pad, width: gutter + codeW, height: CGFloat(shown.count) * lineH)
NSColor(white: 0.975, alpha: 1).setFill()
NSBezierPath(roundedRect: editor.insetBy(dx: -6, dy: -6), xRadius: 8, yRadius: 8).fill()
NSColor(white: 0.85, alpha: 1).setStroke()
NSBezierPath(roundedRect: editor.insetBy(dx: -6, dy: -6), xRadius: 8, yRadius: 8).stroke()

let accent = NSColor(red: 0.93, green: 0.45, blue: 0.10, alpha: 1)
let highlight = NSColor(red: 1.0, green: 0.93, blue: 0.62, alpha: 1)

func badge(_ n: Int, at p: NSPoint) {
    accent.setFill()
    NSBezierPath(ovalIn: NSRect(x: p.x, y: p.y, width: 20, height: 20)).fill()
    let s = NSAttributedString(string: "\(n + 1)", attributes: [.font: NSFont.boldSystemFont(ofSize: 12),
                                                                 .foregroundColor: NSColor.white])
    s.draw(at: NSPoint(x: p.x + 10 - s.size().width / 2, y: p.y + 10 - s.size().height / 2))
}

for (row, i) in shown.enumerated() {
    let y = pad + CGFloat(row) * lineH
    let line = lines[i]
    if let n = marked[i] {
        highlight.setFill()
        NSRect(x: editor.minX, y: y, width: editor.width, height: lineH).fill()
        badge(n, at: NSPoint(x: pad + 2, y: y + 0.5))
    }
    let num = NSAttributedString(string: "\(i + 1)", attributes: [.font: font, .foregroundColor: NSColor(white: 0.6, alpha: 1)])
    num.draw(at: NSPoint(x: editor.minX + gutter - 12 - num.size().width, y: y + 2))
    // Notes (after #) in grey, the rest in dark ink; marked lines bold.
    let hash = line.firstIndex(of: "#")
    let code = hash.map { String(line[..<$0]) } ?? line
    let note = hash.map { String(line[$0...]) } ?? ""
    let s = NSMutableAttributedString(string: code, attributes: [
        .font: marked[i] != nil ? bold : font, .foregroundColor: NSColor(red: 0.10, green: 0.16, blue: 0.30, alpha: 1)])
    s.append(NSAttributedString(string: note, attributes: [.font: font, .foregroundColor: NSColor(white: 0.55, alpha: 1)]))
    s.draw(at: NSPoint(x: editor.minX + gutter, y: y + 2))
}

var ly = editor.maxY + pad + 14
for (n, m) in marks.enumerated() {
    badge(n, at: NSPoint(x: pad + 2, y: ly))
    NSAttributedString(string: m.label, attributes: [.font: NSFont.systemFont(ofSize: 14),
                                                     .foregroundColor: NSColor.black])
        .draw(at: NSPoint(x: pad + badgeW + 4, y: ly + 1))
    ly += 26
}

NSGraphicsContext.restoreGraphicsState()
let out = repo.appending(path: "docs/images/compose-yaml.png")
try! rep.representation(using: .png, properties: [:])!.write(to: out)
print("Wrote \(out.path)")
