import Foundation
import SkiMotionArchive

// Exercise the same library used by the phone without exposing local paths in failures.
let arguments = CommandLine.arguments
let choices: [String: SessionArchive.Sensor] = [
    "--acceleration": .accelerometer, "--gyroscope": .gyroscope, "--magnetometer": .magnetometer,
    "--altimeter": .altimeter
]
let extra = arguments.last.flatMap { choices[$0] }
let recovery = arguments.last == "--recovery"
let reported = arguments.last == "--reported"
let travel = arguments.last == "--travel"
let count = arguments.count - (extra == nil && !recovery && !reported && !travel ? 0 : 1)
guard (3...4).contains(count) else { exit(2) }
let session = URL(fileURLWithPath: arguments[1], isDirectory: true)
let output = URL(fileURLWithPath: arguments[2], isDirectory: true)
let cancelAt = count == 4 ? Int(arguments[3]) : nil
guard count == 3 || cancelAt != nil else { exit(2) }
var step = 0
do {
    let cancelled = {
        step += 1
        return step == cancelAt
    }
    let archive: URL
    if travel {
        let file = session.appendingPathComponent("travel.json")
        let summary = try JSONDecoder().decode(TravelSummary.self, from: Data(contentsOf: file))
        archive = try SessionArchive.writeTravel(session: session, in: output, confirmed: summary, cancelled: cancelled)
    } else if reported {
        let log = try IntervalLog.read(in: session)
        archive = try SessionArchive.writeReported(session: session, in: output, confirmed: log, cancelled: cancelled)
    } else if recovery {
        archive = try SessionArchive.recover(session: session, in: output, cancelled: cancelled).url
    } else if let extra {
        archive = try SessionArchive.writeSensor(extra, session: session, in: output, cancelled: cancelled)
    } else {
        archive = try SessionArchive.write(session: session, in: output, cancelled: cancelled)
    }
    print(archive.lastPathComponent)
} catch is CancellationError {
    exit(3)
} catch {
    exit(1)
}
