import Foundation

public enum TravelStatus: String, Codable, Sendable {
    case waiting, receiving, finished, notStarted, silent
    case notAuthorized, reducedAccuracy, unavailable, sensorError
    case overloaded, lowStorage, writeFailed, clockChanged, limitReached
}

public struct TravelSample: Codable, Sendable, Equatable {
    public enum Timing: String, Codable, Sendable { case estimated, future, stale, duplicate, reversed }
    public let sessionID: String
    public let sequence: Int
    public let measuredUTC, receivedUTC: Double
    public let receivedNs: Int64
    public let timing: Timing
    public let estimatedNs: Int64?
    public let speed, speedAccuracy, course, courseAccuracy, horizontalAccuracy: Double
    public let speedValid, courseValid: Bool
    public let simulated, accessory: Bool?
}

public struct TravelSummary: Codable, Sendable, Equatable {
    public static let rowLimit = 100_000
    public let schema: Int
    public let sessionID: String
    public let source: String
    public let status: TravelStatus
    public let rows, beforeStart, held, speeds, courses: Int

    public init(sessionID: String, status: TravelStatus, rows: Int, beforeStart: Int,
                held: Int, speeds: Int, courses: Int) {
        self.schema = 1
        self.sessionID = sessionID
        self.source = "Core Location"
        self.status = status
        self.rows = rows
        self.beforeStart = beforeStart
        self.held = held
        self.speeds = speeds
        self.courses = courses
    }

    public func consistent(with id: String) -> Bool {
        schema == 1 && sessionID == id && source == "Core Location"
            && (0...Self.rowLimit).contains(rows) && beforeStart >= 0 && (0...rows).contains(held)
            && (status != .limitReached || rows == Self.rowLimit)
            && (0...(rows - held)).contains(speeds) && (0...(rows - held)).contains(courses)
            && ![.waiting, .receiving].contains(status)
            && (status != .finished || speeds + courses > 0)
            && (status != .notStarted || rows == 0)
    }

    public enum ExportStatus: String, Sendable {
        case finished, silent, interrupted, limitReached
    }

    /// Neither the archive nor the share prompt should reveal why an input
    /// stopped due to device conditions. Keep those details in local history.
    public var exportStatus: ExportStatus? {
        guard rows > 0, consistent(with: sessionID) else { return nil }
        switch status {
        case .finished: return .finished
        case .silent: return .silent
        case .limitReached: return .limitReached
        case .notAuthorized, .reducedAccuracy, .unavailable, .sensorError,
             .overloaded, .lowStorage, .clockChanged:
            return .interrupted
        case .waiting, .receiving, .notStarted, .writeFailed:
            return nil
        }
    }

    public var canExport: Bool { exportStatus != nil }
}

/// The recorder and the exporter must agree on every private observation,
/// including simultaneous receipts and independently unavailable fields.
public struct TravelTimeline {
    private var latest: (date: Double, estimate: Int64)?

    public init() {}

    private mutating func classify(_ measured: Double, received: Double, offset: Int64) -> (TravelSample.Timing, Int64?) {
        let age = received - measured
        guard age >= 0 else { return (.future, nil) }
        guard age <= 5 else { return (.stale, nil) }
        let delay = Int64((age * 1e9).rounded())
        guard offset >= delay else { return (.stale, nil) }
        let estimate = offset - delay
        if let latest {
            if measured == latest.date || estimate == latest.estimate { return (.duplicate, nil) }
            if measured < latest.date || estimate < latest.estimate { return (.reversed, nil) }
        }
        latest = (measured, estimate)
        return (.estimated, estimate)
    }

    public mutating func sample(session: String, sequence: Int, measured: Double, received: Double,
                                offset: Int64, speed: Double, speedAccuracy: Double, course: Double,
                                courseAccuracy: Double, horizontalAccuracy: Double,
                                simulated: Bool?, accessory: Bool?) -> TravelSample {
        let (timing, estimate) = classify(measured, received: received, offset: offset)
        let valid = estimate != nil && horizontalAccuracy >= 0
        return TravelSample(sessionID: session, sequence: sequence,
                            measuredUTC: measured, receivedUTC: received, receivedNs: offset,
                            timing: timing, estimatedNs: estimate, speed: speed,
                            speedAccuracy: speedAccuracy, course: course, courseAccuracy: courseAccuracy,
                            horizontalAccuracy: horizontalAccuracy,
                            speedValid: valid && speed >= 0 && speedAccuracy >= 0,
                            courseValid: valid && (0..<360).contains(course) && courseAccuracy >= 0,
                            simulated: simulated, accessory: accessory)
    }
}
