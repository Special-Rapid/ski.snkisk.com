import Foundation
import ZIPFoundation

public enum ArchiveFailure: Error {
    case incompleteSession, inconsistentData, invalidDestination
}

/// Projects a completed, private Core Motion session to elapsed times only.
/// Call off the main thread. The caller owns the returned temporary file.
public enum SessionArchive {
    static let channels = ["attitude", "gravity", "linear-acceleration", "rotation-rate"]
    private static let neutralDate = Date(timeIntervalSince1970: 946_728_000)

    private struct Metadata: Decodable {
        let schema, requested_hz: Int
        let session_id, source, clock, start_ns, attitude_frame, attitude_direction: String
    }

    private struct End: Decodable {
        let reason, elapsed_ns: String
        let frames, samples, timing_warnings: Int
    }

    public enum Sensor: String, Sendable {
        case accelerometer, gyroscope, magnetometer, altimeter

        fileprivate var summary: String { self == .accelerometer ? "acceleration" : rawValue }
        fileprivate var unit: String? {
            switch self {
            case .accelerometer: "g"
            case .gyroscope: "rad/s"
            case .magnetometer: "uT"
            case .altimeter: nil
            }
        }
    }

    /// Decode each flag independently. A malformed choice cannot opt in or hide a different sensor.
    public struct SensorChoice: Decodable, Sendable {
        private enum Flag: String, CodingKey {
            case acceleration = "record_acceleration", gyroscope = "record_gyroscope", magnetometer = "record_magnetometer"
            case altimeter = "record_altimeter"
        }
        private let selected: Set<Sensor>

        public init(from decoder: Decoder) throws {
            let flags = try decoder.container(keyedBy: Flag.self)
            var sensors = Set<Sensor>()
            if (try? flags.decode(Bool.self, forKey: .acceleration)) == true { sensors.insert(.accelerometer) }
            if (try? flags.decode(Bool.self, forKey: .gyroscope)) == true { sensors.insert(.gyroscope) }
            if (try? flags.decode(Bool.self, forKey: .magnetometer)) == true { sensors.insert(.magnetometer) }
            if (try? flags.decode(Bool.self, forKey: .altimeter)) == true { sensors.insert(.altimeter) }
            selected = sensors
        }

        public func includes(_ sensor: Sensor) -> Bool { selected.contains(sensor) }
    }

    private struct SensorEnd: Decodable {
        let schema, requestedHz: Int
        let sessionID, status: String
        let timing: Counts
        let sensor, unit: String?

        struct Counts: Decodable {
            let frames, warnings: Int
        }

        func matches(_ channel: Sensor) -> Bool {
            if channel == .accelerometer { return sensor == nil && unit == nil }
            return sensor == channel.rawValue && unit == channel.unit
        }
    }

    private struct AltimeterEnd: Decodable {
        let schema: Int
        let sessionID, status, sensor, reference: String
        let units: [String]
        let referenceElapsedNs: Int64
        let firstRelativeMeters: Double
        let timing: SensorEnd.Counts
    }

    public static func write(session: URL, in parent: URL,
                             cancelled: () -> Bool = { Task.isCancelled }) throws -> URL {
        try project(session: session, in: parent, sensor: nil, cancelled: cancelled)
    }

    /// The caller must hold exclusive access from confirmation through sharing.
    /// Ordinary four-channel and single-sensor exports never read the interval log.
    public static func writeReported(session: URL, in parent: URL, confirmed: IntervalLog,
                                     cancelled: () -> Bool = { Task.isCancelled }) throws -> URL {
        try project(session: session, in: parent, sensor: nil, reports: confirmed, cancelled: cancelled)
    }

    /// An explicit, separate export. It never joins independent streams by row number.
    public static func writeAcceleration(session: URL, in parent: URL,
                                         cancelled: () -> Bool = { Task.isCancelled }) throws -> URL {
        try writeSensor(.accelerometer, session: session, in: parent, cancelled: cancelled)
    }

    /// Export just the chosen channel with its own sample clock and native units.
    public static func writeSensor(_ sensor: Sensor, session: URL, in parent: URL,
                                   cancelled: () -> Bool = { Task.isCancelled }) throws -> URL {
        try project(session: session, in: parent, sensor: sensor, cancelled: cancelled)
    }

    public enum RecoveryBoundary: String, Sendable {
        case availableEnd = "available_end"
        case unequalLengths = "unequal_lengths"
        case partialRow = "partial_row"
        case inconsistentRow = "inconsistent_row"
    }

    public struct Recovery: Sendable {
        public let url: URL
        public let frames: Int
        public let excluded: Int
        public let lastNs: Int64
        public let warnings: Int
        public let boundary: RecoveryBoundary
    }

    private static func header(_ original: URL) throws -> (Metadata, Int64) {
        let fields = try load(Metadata.self, "metadata", from: original)
        let capabilities = try load([String: String].self, "sensor-capabilities", from: original)
        guard fields.schema == 1, fields.clock == "systemUptime",
              fields.source == "iOS Core Motion", UUID(uuidString: fields.session_id) != nil,
              original.lastPathComponent == "ski-session-" + fields.session_id,
              let start = Int64(fields.start_ns), start >= 0,
              [25, 50, 100].contains(fields.requested_hz),
              fields.attitude_frame == "xArbitraryZVertical",
              ["device_to_reference", "reference_to_device", "unknown"].contains(fields.attitude_direction),
              channels.allSatisfy({ capabilities[$0] == "active" }) else {
            throw ArchiveFailure.inconsistentData
        }
        return (fields, start)
    }

    /// Only absence is eligible. An unreadable or malformed marker must not
    /// turn an ordinary session into a recovery candidate.
    public static func canAttemptRecovery(_ session: URL) -> Bool {
        do {
            let entries = try FileManager.default.contentsOfDirectory(atPath: session.path)
            guard !entries.contains(where: { $0.lowercased() == "end.json" }) else { return false }
            let files = channels.map { $0 + ".csv" } + ["metadata.json", "sensor-capabilities.json"]
            for name in files {
                let path = session.appendingPathComponent(name).path
                let attributes = try FileManager.default.attributesOfItem(atPath: path)
                guard attributes[.type] as? FileAttributeType == .typeRegular else { return false }
            }
            return true
        } catch {
            return false
        }
    }

    /// Caller must exclude recording, deletion and other changes for the duration.
    /// A recovery never creates an end marker, even for four equally long files.
    public static func recover(session: URL, in parent: URL,
                               cancelled: () -> Bool = { Task.isCancelled }) throws -> Recovery {
        let fm = FileManager.default
        let root = parent.resolvingSymlinksInPath().standardizedFileURL
        let original = session.resolvingSymlinksInPath().standardizedFileURL
        guard root.path != original.path, !root.path.hasPrefix(original.path + "/") else {
            throw ArchiveFailure.invalidDestination
        }
        func check() throws {
            if cancelled() { throw CancellationError() }
        }
        try check()
        guard canAttemptRecovery(original) else { throw ArchiveFailure.incompleteSession }
        let (fields, start) = try header(original)
        let token = UUID().uuidString
        let work = root.appendingPathComponent(".recover-" + token, isDirectory: true)
        try fm.createDirectory(at: work, withIntermediateDirectories: false)
        defer { try? fm.removeItem(at: work) }
        let staged = work.appendingPathComponent("prefix.zip")
        let destination = root.appendingPathComponent("SkiMotion-Recovery-" + token + ".zip")
        let prefix = try RelativeRows.recover(session: original, work: work, id: fields.session_id,
                                              start: start, check: check)
        try writeJSON("metadata", in: work, fields: [
            "schema": 7, "session_id": prefix.id, "source": fields.source,
            "clock": "sessionElapsed", "start_ns": "0", "requested_hz": fields.requested_hz,
            "attitude_frame": fields.attitude_frame, "attitude_direction": fields.attitude_direction
        ])
        try writeJSON("recovery", in: work, fields: [
            "reason": "missing_end", "boundary": prefix.boundary.rawValue,
            "frames": prefix.frames, "samples": prefix.frames * channels.count,
            "last_observed_ns": String(prefix.lastNs), "excluded_before_start": prefix.excluded,
            "timing_warnings": prefix.warnings
        ])
        let members = channels.map { $0 + ".csv" } + ["metadata.json", "recovery.json"]
        try pack(members: members, in: work, to: staged, check: check)
        try check()
        guard canAttemptRecovery(original) else { throw ArchiveFailure.inconsistentData }
        try fm.moveItem(at: staged, to: destination)
        return Recovery(url: destination, frames: prefix.frames, excluded: prefix.excluded,
                        lastNs: prefix.lastNs, warnings: prefix.warnings, boundary: prefix.boundary)
    }

    private static func project(session: URL, in parent: URL, sensor: Sensor?, reports: IntervalLog? = nil,
                                cancelled: () -> Bool) throws -> URL {
        let fm = FileManager.default
        let root = parent.resolvingSymlinksInPath().standardizedFileURL
        let original = session.resolvingSymlinksInPath().standardizedFileURL
        guard root.path != original.path, !root.path.hasPrefix(original.path + "/") else {
            throw ArchiveFailure.invalidDestination
        }
        func check() throws {
            if cancelled() { throw CancellationError() }
        }
        try check()
        let (fields, start) = try header(original)
        let end = try load(End.self, "end", from: original)
        guard ["stopped", "time_limit", "interrupted", "overloaded", "error"].contains(end.reason),
              let duration = Int64(end.elapsed_ns), duration > 0,
              end.frames > 0, end.frames <= Int.max / channels.count,
              end.samples == end.frames * channels.count,
              (0...end.frames).contains(end.timing_warnings) else {
            throw ArchiveFailure.inconsistentData
        }

        if let reports {
            guard sensor == nil, ["stopped", "time_limit"].contains(end.reason),
                  duration <= 10_800_000_000_000, end.frames <= 2_000_000, reports.durationNs == duration,
                  reports.sessionID == fields.session_id, try IntervalLog.read(in: original) == reports,
                  try !reports.entries().isEmpty else { throw ArchiveFailure.inconsistentData }
        }

        var reference: RelativeRows.AltitudeReference?
        let selected: [String]
        let frames, warnings: Int
        let prefix: String
        var metadata: [String: Any] = [
            "source": fields.source, "clock": "sessionElapsed", "start_ns": "0",
            "requested_hz": fields.requested_hz
        ]
        if let sensor {
            let choice = try load(SensorChoice.self, "metadata", from: original)
            guard choice.includes(sensor), sensor == .accelerometer || duration <= 10_800_000_000_000,
                  ["stopped", "time_limit"].contains(end.reason) else {
                throw ArchiveFailure.incompleteSession
            }
            prefix = "SkiMotion-" + sensor.summary.capitalized + "-"
            selected = [sensor.rawValue]
            metadata["stream"] = sensor.rawValue
            let timing: SensorEnd.Counts
            if sensor == .altimeter {
                let extra = try load(AltimeterEnd.self, sensor.summary, from: original)
                guard extra.schema == 1, extra.status == "finished", extra.sessionID == fields.session_id,
                      extra.sensor == sensor.rawValue, extra.units == ["m", "kPa"],
                      extra.reference == "first_event", (0...duration).contains(extra.referenceElapsedNs) else {
                    throw ArchiveFailure.incompleteSession
                }
                reference = .init(elapsed: extra.referenceElapsedNs, meters: extra.firstRelativeMeters)
                timing = extra.timing
                metadata["schema"] = 6
                metadata.removeValue(forKey: "requested_hz")
                metadata["units"] = extra.units
                metadata["reference"] = extra.reference
                metadata["reference_elapsed_ns"] = String(extra.referenceElapsedNs)
            } else {
                let extra = try load(SensorEnd.self, sensor.summary, from: original)
                guard extra.matches(sensor), extra.schema == 1, extra.status == "finished",
                      extra.sessionID == fields.session_id, extra.requestedHz == fields.requested_hz else {
                    throw ArchiveFailure.incompleteSession
                }
                timing = extra.timing
                metadata["schema"] = sensor == .accelerometer ? 3 : 5
                metadata["unit"] = sensor.unit
            }
            guard (1...2_000_000).contains(timing.frames), (0...timing.frames).contains(timing.warnings) else {
                throw ArchiveFailure.incompleteSession
            }
            frames = timing.frames
            warnings = timing.warnings
        } else {
            frames = end.frames
            warnings = end.timing_warnings
            prefix = reports == nil ? "SkiMotion-" : "SkiMotion-Reported-"
            selected = channels
            metadata["schema"] = reports == nil ? 2 : 8
            if let reports { metadata["reported_intervals"] = try reports.entries().count }
            metadata["attitude_frame"] = fields.attitude_frame
            metadata["attitude_direction"] = fields.attitude_direction
        }

        let token = UUID().uuidString
        let work = root.appendingPathComponent(".export-" + token, isDirectory: true)
        try fm.createDirectory(at: work, withIntermediateDirectories: false)
        defer { try? fm.removeItem(at: work) }
        let staged = work.appendingPathComponent("session.zip")
        let destination = root.appendingPathComponent(prefix + token + ".zip")
        let output = try RelativeRows.convert(session: original, work: work, id: fields.session_id,
                                              start: start, duration: duration, frames: frames,
                                              channels: selected, reference: reference, check: check)
        guard output.frames > 0 else { throw ArchiveFailure.incompleteSession }
        if sensor != nil && warnings != output.warnings { throw ArchiveFailure.inconsistentData }
        metadata["session_id"] = output.id
        try writeJSON("metadata", in: work, fields: metadata)
        var terminal: [String: Any] = [
            "reason": end.reason, "elapsed_ns": String(duration), "frames": output.frames,
            "samples": output.frames * selected.count, "excluded_before_start": frames - output.frames,
            "timing_warnings": warnings
        ]
        if sensor != nil { terminal["stream_status"] = "finished" }
        try writeJSON("end", in: work, fields: terminal)
        try writeJSON("sensor-capabilities", in: work,
                      fields: Dictionary(uniqueKeysWithValues: selected.map { ($0, "active") }))

        var members = selected.map { $0 + ".csv" } + ["metadata.json", "end.json", "sensor-capabilities.json"]
        if let reports {
            try writeJSON("reported-intervals", in: work, fields: reports.projection(id: output.id))
            members.append("reported-intervals.json")
        }
        try pack(members: members, in: work, to: staged, check: check)
        if let reports {
            guard try IntervalLog.read(in: original) == reports else { throw ArchiveFailure.inconsistentData }
        }
        try check()
        try fm.moveItem(at: staged, to: destination)
        return destination
    }

    private static func load<T: Decodable>(_ type: T.Type, _ name: String, from dir: URL) throws -> T {
        let file = try FileHandle(forReadingFrom: dir.appendingPathComponent(name + ".json"))
        defer { try? file.close() }
        guard let data = try file.read(upToCount: 65537), data.count <= 65536 else {
            throw ArchiveFailure.incompleteSession
        }
        return try JSONDecoder().decode(type, from: data)
    }

    private static func writeJSON(_ name: String, in dir: URL, fields: [String: Any]) throws {
        let data = try JSONSerialization.data(withJSONObject: fields, options: .sortedKeys)
        try data.write(to: dir.appendingPathComponent(name + ".json"), options: .withoutOverwriting)
    }

    private static func pack(members: [String], in work: URL, to staged: URL,
                             check: () throws -> Void) throws {
        let archive = try Archive(url: staged, accessMode: .create)
        for name in members {
            try check()
            let file = try FileHandle(forReadingFrom: work.appendingPathComponent(name))
            defer { try? file.close() }
            guard let length = Int64(exactly: try file.seekToEnd()), length > 0 else {
                throw ArchiveFailure.inconsistentData
            }
            try archive.addEntry(with: name, type: .file, uncompressedSize: length,
                                 modificationDate: neutralDate, compressionMethod: .deflate,
                                 bufferSize: 65536) { position, size in
                try check()
                return try archivePool {
                    try file.seek(toOffset: UInt64(position))
                    let needed = min(size, Int(length - position))
                    let chunk = try file.read(upToCount: needed) ?? Data()
                    guard chunk.count == needed else { throw ArchiveFailure.incompleteSession }
                    return chunk
                }
            }
        }
    }
}

extension SessionArchive {
    private struct TravelSelection: Decodable {
        let start_utc: String
        let record_travel: Bool
    }

    /// Speed and course only. No UTC timestamps, positions, motion channels or
    /// identifiers shared with other exports of this recording.
    public static func writeTravel(session: URL, in parent: URL, confirmed: TravelSummary,
                                   cancelled: () -> Bool = { Task.isCancelled }) throws -> URL {
        let fm = FileManager.default
        let root = parent.resolvingSymlinksInPath().standardizedFileURL
        let source = session.resolvingSymlinksInPath().standardizedFileURL
        guard root.path != source.path, !root.path.hasPrefix(source.path + "/") else {
            throw ArchiveFailure.invalidDestination
        }
        func check() throws {
            if cancelled() { throw CancellationError() }
        }
        try check()
        let (fields, _) = try header(source)
        let end = try load(End.self, "end", from: source)
        let selection = try load(TravelSelection.self, "metadata", from: source)
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        guard selection.record_travel, let start = formatter.date(from: selection.start_utc),
              ["stopped", "time_limit"].contains(end.reason),
              let duration = Int64(end.elapsed_ns), (1...10_800_000_000_000).contains(duration),
              (1...2_000_000).contains(end.frames), end.samples == end.frames * channels.count,
              (0...end.frames).contains(end.timing_warnings),
              let exportStatus = confirmed.exportStatus, confirmed.sessionID == fields.session_id,
              try load(TravelSummary.self, "travel", from: source) == confirmed else {
            throw ArchiveFailure.incompleteSession
        }

        let token = UUID().uuidString
        let work = root.appendingPathComponent(".export-" + token, isDirectory: true)
        try fm.createDirectory(at: work, withIntermediateDirectories: false)
        defer { try? fm.removeItem(at: work) }
        let staged = work.appendingPathComponent("session.zip")
        let destination = root.appendingPathComponent("SkiMotion-Travel-" + token + ".zip")
        let id = UUID().uuidString.lowercased()
        try TravelProjection.convert(session: source, work: work, summary: confirmed, id: id,
                                     startUTC: start.timeIntervalSince1970, duration: duration, check: check)
        try writeJSON("metadata", in: work, fields: [
            "schema": 9, "source": "iOS Core Location", "clock": "sessionElapsed",
            "session_id": id, "start_ns": "0"
        ])
        try writeJSON("end", in: work, fields: [
            "reason": end.reason, "elapsed_ns": String(duration), "samples": confirmed.rows,
            "travel_status": exportStatus.rawValue, "held": confirmed.held,
            "valid_speed": confirmed.speeds, "valid_course": confirmed.courses
        ])
        try pack(members: ["metadata.json", "end.json", "travel.csv"], in: work, to: staged, check: check)
        try check()
        guard try load(TravelSummary.self, "travel", from: source) == confirmed else {
            throw ArchiveFailure.inconsistentData
        }
        try fm.moveItem(at: staged, to: destination)
        return destination
    }
}
