import AppKit
import CoreGraphics
import Foundation

guard CommandLine.arguments.count >= 2 else {
    fputs("Usage: generate_icon <output.iconset>\n", stderr)
    exit(1)
}

let outputDir = URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: true)
try FileManager.default.createDirectory(at: outputDir, withIntermediateDirectories: true)

func renderIcon(pixelSize: Int) -> NSBitmapImageRep {
    let s = CGFloat(pixelSize)
    guard let rep = NSBitmapImageRep(
        bitmapDataPlanes: nil,
        pixelsWide: pixelSize,
        pixelsHigh: pixelSize,
        bitsPerSample: 8,
        samplesPerPixel: 4,
        hasAlpha: true,
        isPlanar: false,
        colorSpaceName: .deviceRGB,
        bytesPerRow: 0,
        bitsPerPixel: 0
    ) else {
        fatalError("Failed to create bitmap rep for size \(pixelSize)")
    }

    NSGraphicsContext.saveGraphicsState()
    guard let ctx = NSGraphicsContext(bitmapImageRep: rep) else {
        fatalError("Failed to create graphics context")
    }
    NSGraphicsContext.current = ctx
    let cg = ctx.cgContext
    cg.setAllowsAntialiasing(true)
    cg.setShouldAntialias(true)

    // macOS squircle inset matching standard app icon grid
    let pad = s * 0.09
    let rect = CGRect(x: pad, y: pad, width: s - pad * 2, height: s - pad * 2)
    let radius = rect.width * 0.225
    let squircle = CGPath(roundedRect: rect, cornerWidth: radius, cornerHeight: radius, transform: nil)

    // Soft outer drop shadow
    cg.saveGState()
    cg.setShadow(offset: CGSize(width: 0, height: -s * 0.018), blur: s * 0.045,
                 color: NSColor(calibratedWhite: 0.0, alpha: 0.30).cgColor)
    cg.addPath(squircle)
    cg.setFillColor(NSColor(calibratedRed: 0.07, green: 0.11, blue: 0.22, alpha: 1.0).cgColor)
    cg.fillPath()
    cg.restoreGState()

    // Clip to squircle and draw rich gradient
    cg.saveGState()
    cg.addPath(squircle)
    cg.clip()

    let colorSpace = CGColorSpaceCreateDeviceRGB()
    let bgColors = [
        NSColor(calibratedRed: 0.06, green: 0.10, blue: 0.24, alpha: 1.0).cgColor,
        NSColor(calibratedRed: 0.12, green: 0.24, blue: 0.50, alpha: 1.0).cgColor,
        NSColor(calibratedRed: 0.05, green: 0.62, blue: 0.78, alpha: 1.0).cgColor,
    ] as CFArray
    if let bgGrad = CGGradient(colorsSpace: colorSpace, colors: bgColors, locations: [0.0, 0.55, 1.0]) {
        cg.drawLinearGradient(
            bgGrad,
            start: CGPoint(x: rect.minX, y: rect.minY),
            end: CGPoint(x: rect.maxX, y: rect.maxY),
            options: []
        )
    }

    // Subtle radial glow at top-right
    let glowColors = [
        NSColor(calibratedRed: 0.40, green: 0.90, blue: 1.0, alpha: 0.35).cgColor,
        NSColor(calibratedRed: 0.40, green: 0.90, blue: 1.0, alpha: 0.0).cgColor,
    ] as CFArray
    if let glow = CGGradient(colorsSpace: colorSpace, colors: glowColors, locations: [0.0, 1.0]) {
        let center = CGPoint(x: rect.midX + rect.width * 0.24, y: rect.midY + rect.height * 0.26)
        cg.drawRadialGradient(glow, startCenter: center, startRadius: 0, endCenter: center, endRadius: rect.width * 0.55, options: [])
    }

    // Orbit ring (representing dual-account cycle)
    let center = CGPoint(x: s * 0.5, y: s * 0.5)
    let orbitR = rect.width * 0.33
    let lineW = max(2.0, s * 0.055)
    cg.setLineCap(.round)
    cg.setLineJoin(.round)
    cg.setLineWidth(lineW)

    // Upper arc + arrow (unified path, crisp opaque white)
    let upPath = CGMutablePath()
    upPath.addArc(center: center, radius: orbitR, startAngle: 0.28, endAngle: CGFloat.pi - 0.12, clockwise: false)
    let ah = s * 0.095
    let upEndAngle = CGFloat.pi - 0.12
    let upEnd = CGPoint(x: center.x + orbitR * cos(upEndAngle), y: center.y + orbitR * sin(upEndAngle))
    upPath.move(to: CGPoint(x: upEnd.x - ah * 0.35, y: upEnd.y + ah * 0.85))
    upPath.addLine(to: upEnd)
    upPath.addLine(to: CGPoint(x: upEnd.x + ah * 0.85, y: upEnd.y + ah * 0.25))
    cg.setStrokeColor(NSColor.white.cgColor)
    cg.addPath(upPath)
    cg.strokePath()

    // Lower arc + arrow (unified path, crisp opaque ice-cyan)
    let loPath = CGMutablePath()
    loPath.addArc(center: center, radius: orbitR, startAngle: CGFloat.pi + 0.28, endAngle: CGFloat.pi * 2 - 0.12, clockwise: false)
    let loEndAngle = CGFloat.pi * 2 - 0.12
    let loEnd = CGPoint(x: center.x + orbitR * cos(loEndAngle), y: center.y + orbitR * sin(loEndAngle))
    loPath.move(to: CGPoint(x: loEnd.x + ah * 0.35, y: loEnd.y - ah * 0.85))
    loPath.addLine(to: loEnd)
    loPath.addLine(to: CGPoint(x: loEnd.x - ah * 0.85, y: loEnd.y - ah * 0.25))
    cg.setStrokeColor(NSColor(calibratedRed: 0.72, green: 0.96, blue: 1.0, alpha: 1.0).cgColor)
    cg.addPath(loPath)
    cg.strokePath()

    // Center lightning bolt (amber-gold to warm white)
    let bolt = CGMutablePath()
    let bw = rect.width * 0.23
    let bh = rect.height * 0.42
    bolt.move(to: CGPoint(x: center.x + bw * 0.18, y: center.y + bh * 0.50))
    bolt.addLine(to: CGPoint(x: center.x - bw * 0.52, y: center.y - bh * 0.04))
    bolt.addLine(to: CGPoint(x: center.x - bw * 0.02, y: center.y - bh * 0.04))
    bolt.addLine(to: CGPoint(x: center.x - bw * 0.20, y: center.y - bh * 0.50))
    bolt.addLine(to: CGPoint(x: center.x + bw * 0.52, y: center.y + bh * 0.06))
    bolt.addLine(to: CGPoint(x: center.x + bw * 0.04, y: center.y + bh * 0.06))
    bolt.closeSubpath()

    cg.saveGState()
    cg.setShadow(offset: CGSize(width: 0, height: -s * 0.01), blur: s * 0.03,
                 color: NSColor(calibratedRed: 1.0, green: 0.72, blue: 0.12, alpha: 0.55).cgColor)
    cg.addPath(bolt)
    cg.clip()
    let boltColors = [
        NSColor(calibratedRed: 1.0, green: 0.96, blue: 0.74, alpha: 1.0).cgColor,
        NSColor(calibratedRed: 1.0, green: 0.74, blue: 0.18, alpha: 1.0).cgColor,
    ] as CFArray
    if let boltGrad = CGGradient(colorsSpace: colorSpace, colors: boltColors, locations: [0.0, 1.0]) {
        cg.drawLinearGradient(
            boltGrad,
            start: CGPoint(x: center.x, y: center.y + bh * 0.5),
            end: CGPoint(x: center.x, y: center.y - bh * 0.5),
            options: []
        )
    }
    cg.restoreGState()

    // Crisp inner rim highlight
    cg.addPath(squircle)
    cg.setLineWidth(max(1.0, s * 0.012))
    cg.setStrokeColor(NSColor(calibratedWhite: 1.0, alpha: 0.28).cgColor)
    cg.strokePath()

    cg.restoreGState()
    NSGraphicsContext.restoreGraphicsState()
    return rep
}

let specs: [(String, Int)] = [
    ("icon_16x16.png", 16),
    ("icon_16x16@2x.png", 32),
    ("icon_32x32.png", 32),
    ("icon_32x32@2x.png", 64),
    ("icon_128x128.png", 128),
    ("icon_128x128@2x.png", 256),
    ("icon_256x256.png", 256),
    ("icon_256x256@2x.png", 512),
    ("icon_512x512.png", 512),
    ("icon_512x512@2x.png", 1024),
]

for (filename, px) in specs {
    let rep = renderIcon(pixelSize: px)
    guard let png = rep.representation(using: .png, properties: [:]) else {
        fatalError("Failed to encode PNG for \(filename)")
    }
    try png.write(to: outputDir.appendingPathComponent(filename))
}
print("Generated iconset at \(outputDir.path)")
