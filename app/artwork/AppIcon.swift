// Render the editable launcher SVG into one opaque square for the iPhone asset catalog.
import AppKit
import ImageIO
import UniformTypeIdentifiers

let arguments = CommandLine.arguments
guard arguments.count == 3,
      let source = NSImage(contentsOf: URL(fileURLWithPath: arguments[1])),
      let space = CGColorSpace(name: CGColorSpace.sRGB),
      let context = CGContext(data: nil, width: 1024, height: 1024, bitsPerComponent: 8,
                              bytesPerRow: 0, space: space,
                              bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue)
else { exit(1) }

let bounds = CGRect(x: 0, y: 0, width: 1024, height: 1024)
NSGraphicsContext.saveGraphicsState()
NSGraphicsContext.current = NSGraphicsContext(cgContext: context, flipped: false)
source.draw(in: bounds)
NSGraphicsContext.restoreGraphicsState()

// The center 72 units are the iPhone crop. Android treats a centered 66-unit
// circle in the full 108-unit viewport as safe under launcher masks.
guard let data = context.data else { exit(1) }
let pixels = data.assumingMemoryBound(to: UInt8.self)
var painted = 0
for y in 0..<1024 {
    for x in 0..<1024 {
        let i = y * context.bytesPerRow + x * 4
        if (0...2).allSatisfy({ pixels[i + $0] == pixels[$0] }) { continue }
        painted += 1
        let radius = hypot(Double(x) - 511.5, Double(y) - 511.5)
        guard radius <= 1024 * 33 / 72 else {
            print("The launcher foreground extends beyond the adaptive icon safe zone.")
            exit(1)
        }
    }
}
guard painted > 1024 * 1024 / 8 else { exit(1) }

let file = URL(fileURLWithPath: arguments[2])
guard let image = context.makeImage(),
      let target = CGImageDestinationCreateWithURL(file as CFURL, UTType.png.identifier as CFString, 1, nil)
else { exit(1) }
CGImageDestinationAddImage(target, image, nil)
guard CGImageDestinationFinalize(target) else { exit(1) }
