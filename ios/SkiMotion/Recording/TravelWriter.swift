import Foundation

/// Values selected at the callback. No coordinate, place name or platform object crosses this boundary.
struct TravelFix: Sendable {
    let measured: Date
    let receipt: MotionTime
    let speed, speedAccuracy, course, courseAccuracy, horizontalAccuracy: Double
    let simulated, accessory: Bool?
}

enum TravelStatus: String, Codable, Sendable {
    case waiting, receiving, finished, notStarted, silent
    case notAuthorized, reducedAccuracy, unavailable, sensorError
    case overloaded, lowStorage, writeFailed, clockChanged, limitReached
}

enum TravelEvent: Sendable {
    case fix(TravelFix)
    case denied, reducedAccuracy, unavailable, failure
}

protocol TravelSource: AnyObject, Sendable {
    func startTravel(_ receive: @escaping @Sendable (TravelEvent) -> Void)
    func stopTravel()
}

struct TravelSample: Codable, Sendable {
    enum Timing: String, Codable { case estimated, future, stale, duplicate, reversed }
    let sessionID: String
    let sequence: Int
    let measuredUTC, receivedUTC: Double
    let receivedNs: Int64
    let timing: Timing
    let estimatedNs: Int64?
    let speed, speedAccuracy, course, courseAccuracy, horizontalAccuracy: Double
    let speedValid, courseValid: Bool
    let simulated, accessory: Bool?
}

struct TravelSummary: Codable, Sendable {
    static let rowLimit = 100_000
    let schema: Int
    let sessionID: String
    let source: String
    let status: TravelStatus
    let rows, beforeStart, held, speeds, courses: Int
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
    private var latest: (date: Double, estimate: Int64)?
    private var rows = 0, beforeStart = 0, held = 0, speeds = 0, courses = 0
    private(set) var failure: TravelStatus?

    init(_ writer: SessionWriter, initial: MotionTime) {
        directory = writer.directory
        session = writer.id
        start = writer.start
        startUTC = initial.utc.timeIntervalSince1970
    }

    private func classify(_ measured: Double, received: Double, offset: Int64) -> (TravelSample.Timing, Int64?) {
        let age = received - measured
        guard age >= 0 else { return (.future, nil) }
        guard age <= 5 else { return (.stale, nil) }
        let estimate = offset - Int64((age * 1e9).rounded())
        guard estimate >= 0 else { return (.stale, nil) }
        if let latest {
            if measured == latest.date || estimate == latest.estimate { return (.duplicate, nil) }
            if measured < latest.date || estimate < latest.estimate { return (.reversed, nil) }
        }
        latest = (measured, estimate)
        return (.estimated, estimate)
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
        let (timing, estimate) = classify(measured, received: received, offset: offset)
        let validFix = estimate != nil && fix.horizontalAccuracy >= 0
        let speedValid = validFix && fix.speed >= 0 && fix.speedAccuracy >= 0
        let courseValid = validFix && (0..<360).contains(fix.course) && fix.courseAccuracy >= 0
        let row = TravelSample(sessionID: session, sequence: rows + 1,
                               measuredUTC: measured, receivedUTC: received, receivedNs: offset,
                               timing: timing, estimatedNs: estimate, speed: fix.speed,
                               speedAccuracy: fix.speedAccuracy, course: fix.course,
                               courseAccuracy: fix.courseAccuracy, horizontalAccuracy: fix.horizontalAccuracy,
                               speedValid: speedValid, courseValid: courseValid,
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
            if estimate == nil { held += 1 }
            if speedValid { speeds += 1 }
            if courseValid { courses += 1 }
            return speedValid || courseValid ? fix.receipt.uptime : nil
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
        let summary = TravelSummary(schema: 1, sessionID: session, source: "Core Location", status: status,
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
