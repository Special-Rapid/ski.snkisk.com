import Foundation
#if canImport(SkiMotionArchive)
import SkiMotionArchive
#endif

/// Values selected at the callback. No coordinate, place name or platform object crosses this boundary.
struct TravelFix: Sendable {
    let measured: Date
    let receipt: MotionTime
    let speed, speedAccuracy, course, courseAccuracy, horizontalAccuracy: Double
    let simulated, accessory: Bool?
}

enum TravelEvent: Sendable {
    case fix(TravelFix)
    case denied, reducedAccuracy, unavailable, failure
}

protocol TravelSource: AnyObject, Sendable {
    func startTravel(_ receive: @escaping @Sendable (TravelEvent) -> Void)
    func stopTravel()
}

/// A location timestamp is a wall-clock date. Estimate elapsed time at receipt only
/// while that clock still agrees with the monotonic session clock.
final class TravelWriter {
    private let session: String
    private let directory: URL
    private let start: Int64
    private let startUTC: Double
    private let encoder = JSONEncoder()
    private var handle: FileHandle?
    private var lastReceipt: Int64 = 0
    private var lastSave: Int64 = 0
    private var timeline = TravelTimeline()
    private var rows = 0, beforeStart = 0, held = 0, speeds = 0, courses = 0
    private(set) var failure: TravelStatus?

    init(_ writer: SessionWriter, initial: MotionTime) {
        directory = writer.directory
        session = writer.id
        start = writer.start
        startUTC = initial.utc.timeIntervalSince1970
    }

    /// Returns the receipt time of a fresh, usable observation for the live indicator.
    func append(_ fix: TravelFix) -> Double? {
        guard failure == nil else { return nil }
        let measured = fix.measured.timeIntervalSince1970
        let received = fix.receipt.utc.timeIntervalSince1970
        guard [measured, received, startUTC, fix.speed, fix.speedAccuracy, fix.course,
               fix.courseAccuracy, fix.horizontalAccuracy].allSatisfy(\.isFinite),
              let uptime = try? SessionWriter.nanoseconds(fix.receipt.uptime),
              uptime >= start, uptime - start >= lastReceipt else {
            failure = .sensorError
            return nil
        }
        let offset = uptime - start
        guard abs(received - startUTC - Double(offset) / 1e9) <= 0.25 else {
            failure = .clockChanged
            return nil
        }
        lastReceipt = offset
        guard measured >= startUTC else { beforeStart += 1; return nil }
        guard rows < TravelSummary.rowLimit else { failure = .limitReached; return nil }
        let row = timeline.sample(session: session, sequence: rows + 1,
                                  measured: measured, received: received, offset: offset,
                                  speed: fix.speed, speedAccuracy: fix.speedAccuracy, course: fix.course,
                                  courseAccuracy: fix.courseAccuracy, horizontalAccuracy: fix.horizontalAccuracy,
                                  simulated: fix.simulated, accessory: fix.accessory)
        do {
            if handle == nil {
                let file = directory.appendingPathComponent("travel.jsonl")
                try Data().write(to: file, options: .withoutOverwriting)
                handle = try FileHandle(forWritingTo: file)
            }
            var bytes = try encoder.encode(row)
            bytes.append(10)
            try handle?.write(contentsOf: bytes)
            if offset - lastSave >= 1_000_000_000 {
                try handle?.synchronize()
                lastSave = offset
            }
            rows += 1
            if row.estimatedNs == nil { held += 1 }
            if row.speedValid { speeds += 1 }
            if row.courseValid { courses += 1 }
            return row.speedValid || row.courseValid ? fix.receipt.uptime : nil
        } catch {
            failure = .writeFailed
            return nil
        }
    }

    func finish(_ state: TravelStatus) -> TravelStatus {
        do {
            try handle?.synchronize()
            try handle?.close()
        } catch {
            failure = .writeFailed
        }
        let status = failure ?? state
        let summary = TravelSummary(sessionID: session, status: status,
                                    rows: rows, beforeStart: beforeStart, held: held, speeds: speeds, courses: courses)
        do {
            let url = directory.appendingPathComponent("travel.json")
            guard !FileManager.default.fileExists(atPath: url.path) else { return .writeFailed }
            try encoder.encode(summary).write(to: url, options: .atomic)
            return status
        } catch {
            return .writeFailed
        }
    }
}
