// Draws the mock-up app's icon (1024 px PNG): mountains on a Sherpa-green tile, over a film strip.
// Usage: swift icon.swift <out.png>

import AppKit

let size = 1024
guard CommandLine.arguments.count > 1,
      let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: size, pixelsHigh: size, bitsPerSample: 8,
                                 samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
                                 bytesPerRow: 0, bitsPerPixel: 0) else {
    print("usage: swift icon.swift <out.png>")
    exit(1)
}
NSGraphicsContext.saveGraphicsState()
NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)

let tile = NSBezierPath(roundedRect: NSRect(x: 100, y: 100, width: 824, height: 824), xRadius: 185, yRadius: 185)
NSGradient(starting: NSColor(red: 0.30, green: 0.58, blue: 0.48, alpha: 1),
           ending: NSColor(red: 0.11, green: 0.28, blue: 0.23, alpha: 1))!.draw(in: tile, angle: -90)

NSColor(red: 1, green: 0.80, blue: 0.40, alpha: 1).setFill()
NSBezierPath(ovalIn: NSRect(x: 640, y: 660, width: 120, height: 120)).fill()

let back = NSBezierPath()
back.move(to: NSPoint(x: 420, y: 330)); back.line(to: NSPoint(x: 640, y: 690)); back.line(to: NSPoint(x: 830, y: 330)); back.close()
NSColor(white: 1, alpha: 0.6).setFill(); back.fill()

let front = NSBezierPath()
front.move(to: NSPoint(x: 194, y: 330)); front.line(to: NSPoint(x: 430, y: 720)); front.line(to: NSPoint(x: 660, y: 330)); front.close()
NSColor(white: 1, alpha: 0.96).setFill(); front.fill()

NSColor(white: 0, alpha: 0.35).setFill()
NSBezierPath(roundedRect: NSRect(x: 194, y: 240, width: 636, height: 90), xRadius: 14, yRadius: 14).fill()
NSColor(white: 1, alpha: 0.8).setFill()
for i in 0..<9 { NSBezierPath(roundedRect: NSRect(x: 222 + i * 68, y: 270, width: 34, height: 30), xRadius: 6, yRadius: 6).fill() }

NSGraphicsContext.restoreGraphicsState()
try! rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: CommandLine.arguments[1]))
