import Foundation
import SkiMotionArchive

// Exercise the same library used by the phone without exposing local paths in failures.
let arguments = CommandLine.arguments
let extra = arguments.last == "--acceleration"
let count = arguments.count - (extra ? 1 : 0)
guard (3...4).contains(count) else { exit(2) }
let session = URL(fileURLWithPath: arguments[1], isDirectory: true)
let output = URL(fileURLWithPath: arguments[2], isDirectory: true)
let cancelAt = count == 4 ? Int(arguments[3]) : nil
var step = 0
do {
    let export = extra ? SessionArchive.writeAcceleration : SessionArchive.write
    let archive = try export(session, output) {
        step += 1
        return step == cancelAt
    }
    print(archive.lastPathComponent)
} catch is CancellationError {
    exit(3)
} catch {
    exit(1)
}
