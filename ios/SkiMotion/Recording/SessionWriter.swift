import Foundation

enum RecordingError: Error {
    case invalidTimestamp, invalidSample, invalidRate, invalidEnd, closed
}

/// An input from one processed device motion event, before unit conversion.
/// Keep the original Core Motion seconds in addition to canonical integer nanoseconds.
struct MotionFrame {
    let uptime: Double
    let receivedUptime: Double
    let receivedUTC: Date
    let attitude: [Double] // xyzw
    let rotationRate: [Double] // rad/s
    let gravity: [Double] // g
    let userAcceleration: [Double] // g
}

enum AttitudeDirection: String {
    case unknown
    case deviceToReference = "device_to_reference"
    case referenceToDevice = "reference_to_device"
}

enum SessionEnd: String {
    case stopped, interrupted, overloaded, error
    case timeLimit = "time_limit"
}

private enum Stream: String, CaseIterable {
    case attitude, gravity
    case rotationRate = "rotation-rate"
    case userAcceleration = "linear-acceleration"

    func values(in frame: MotionFrame) -> [Double] {
        switch self {
        case .attitude: return frame.attitude
        case .gravity: return frame.gravity
        case .rotationRate: return frame.rotationRate
        case .userAcceleration: return frame.userAcceleration
        }
    }
}

/// Use on a single serial queue. A failed write permanently invalidates the session.
/// An absent end marker always means the data may be incomplete.
final class SessionWriter {
    static func nanoseconds(_ uptime: Double) throws -> Int64 {
        guard uptime.isFinite, uptime >= 0,
              let ns = Int64(exactly: (uptime * 1_000_000_000).rounded()) else {
            throw RecordingError.invalidTimestamp
        }
        return ns
    }

    private struct Sink {
        let handle: FileHandle
        var buffer = Data()
    }

    let directory: URL
    private let id: String
    private let start: Int64
    private let formatter = ISO8601DateFormatter()
    private var files = [Stream: Sink]()
    private var anchor: (Int64, Date)
    private var shifts = 0
    private var previous: (measured: Int64, received: Int64)?
    private var latestEvent: Int64 = 0
    private var checkpoint: Int64
    private var closed = false
    private(set) var frameCount = 0
    private(set) var timingWarnings = 0

    init(parent: URL, uptime: Double, utc: Date, requestedHz: Int,
         attitudeDirection: AttitudeDirection) throws {
        guard [25, 50, 100].contains(requestedHz) else { throw RecordingError.invalidRate }
        guard utc.timeIntervalSince1970.isFinite else { throw RecordingError.invalidTimestamp }
        start = try Self.nanoseconds(uptime)
        anchor = (start, utc)
        checkpoint = start
        id = UUID().uuidString.lowercased()
        directory = parent.appendingPathComponent("ski-session-" + id, isDirectory: true)
        formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: false)
        do {
            try writeJSON("metadata.json", [
                "schema": 1, "source": "iOS Core Motion", "session_id": id,
                "clock": "systemUptime", "start_ns": String(start),
                "start_utc": formatter.string(from: utc), "requested_hz": requestedHz,
                "attitude_frame": "xArbitraryZVertical", "attitude_direction": attitudeDirection.rawValue
            ])
            let header = "session_id,stream_id,sequence,native_timestamp_ns,session_elapsed_ns,"
                + "received_elapsed_ns,received_utc,accuracy,status,values_native,native_time_s\n"
            for stream in Stream.allCases {
                let url = directory.appendingPathComponent(stream.rawValue + ".csv")
                try Data(header.utf8).write(to: url, options: .withoutOverwriting)
                let handle = try FileHandle(forWritingTo: url)
                files[stream] = Sink(handle: handle)
                try handle.seekToEnd()
            }
            try writeJSON("sensor-capabilities.json", Dictionary(
                uniqueKeysWithValues: Stream.allCases.map { ($0.rawValue, "active") }
            ))
            let headerRow = "session_elapsed_ns,received_utc,shift_ms\n0,\(formatter.string(from: utc)),0\n"
            try Data(headerRow.utf8).write(to: directory.appendingPathComponent("time-anchors.csv"),
                                           options: .withoutOverwriting)
        } catch {
            discardOpenHandles()
            throw error
        }
    }

    private func writeJSON(_ file: String, _ data: [String: Any]) throws {
        let content = try JSONSerialization.data(withJSONObject: data, options: [.sortedKeys])
        try content.write(to: directory.appendingPathComponent(file), options: .atomic)
    }

    private func observeClock(_ now: Int64, _ utc: Date) throws {
        guard utc.timeIntervalSince1970.isFinite else { throw RecordingError.invalidTimestamp }
        let difference = utc.timeIntervalSince(anchor.1) - Double(now - anchor.0) / 1e9
        guard let ms = Int64(exactly: (difference * 1000).rounded()) else {
            throw RecordingError.invalidTimestamp
        }
        guard ms < -1000 || ms > 1000 else { return }
        let row = "\(now - start),\(formatter.string(from: utc)),\(ms)\n"
        let handle = try FileHandle(forWritingTo: directory.appendingPathComponent("time-anchors.csv"))
        do {
            try handle.seekToEnd()
            try handle.write(contentsOf: Data(row.utf8))
            try handle.close()
        } catch {
            try? handle.close()
            throw error
        }
        shifts += 1
        anchor = (now, utc)
    }

    private func status(measured: Int64, received: Int64) -> String {
        var issues = [String]()
        if measured < start { issues.append("before_start") }
        if received < start { issues.append("receipt_before_start") }
        if received < measured { issues.append("early_receipt") }
        if let last = previous {
            if measured < last.measured { issues.append("reversed") }
            if measured == last.measured { issues.append("duplicate") }
            if received < last.received { issues.append("receipt_reversed") }
            if measured - last.measured > 250_000_000 { issues.append("gap") }
        }
        return issues.isEmpty ? "ok" : issues.joined(separator: "|")
    }

    func record(_ frame: MotionFrame) throws {
        guard !closed else { throw RecordingError.closed }
        do {
            let measured = try Self.nanoseconds(frame.uptime)
            let received = try Self.nanoseconds(frame.receivedUptime)
            for stream in Stream.allCases {
                let values = stream.values(in: frame)
                guard values.count == (stream == .attitude ? 4 : 3),
                      values.allSatisfy({ $0.isFinite && abs($0) <= 1e12 }) else {
                    throw RecordingError.invalidSample
                }
            }
            let norm = sqrt(frame.attitude.reduce(0) { $0 + $1 * $1 })
            guard abs(norm - 1) <= 0.001 else { throw RecordingError.invalidSample }
            try observeClock(received, frame.receivedUTC)
            let utc = formatter.string(from: frame.receivedUTC)
            let flag = status(measured: measured, received: received)
            let common = ",\(frameCount + 1),\(measured),\(measured - start),\(received - start),\(utc),,\(flag),"
            for stream in Stream.allCases {
                let raw = stream.values(in: frame).map { String($0) }.joined(separator: " ")
                let row = id + "," + stream.rawValue + common + raw + ",\(frame.uptime)\n"
                guard files[stream] != nil else { throw RecordingError.closed }
                files[stream]?.buffer.append(contentsOf: row.utf8)
            }
            if flag != "ok" { timingWarnings += 1 }
            frameCount += 1
            previous = (measured, received)
            latestEvent = max(latestEvent, received, measured)
            if received - checkpoint >= 1_000_000_000 || frameCount.isMultiple(of: 128) {
                try flush()
                checkpoint = received
            }
        } catch {
            // Preserve prior valid frames when possible. Never publish a clean end after failure.
            try? flush()
            discardOpenHandles()
            throw error
        }
    }

    private func flush() throws {
        for stream in Stream.allCases {
            guard let sink = files[stream] else { throw RecordingError.closed }
            if !sink.buffer.isEmpty {
                // Do not retry a partially written buffer.
                files[stream]?.buffer = Data()
                try sink.handle.write(contentsOf: sink.buffer)
            }
        }
    }

    func finish(_ reason: SessionEnd, uptime: Double, utc: Date) throws {
        guard !closed else { throw RecordingError.closed }
        do {
            if frameCount == 0 && (reason == .stopped || reason == .timeLimit) {
                throw RecordingError.invalidEnd
            }
            let end = try Self.nanoseconds(uptime)
            guard end > start, end >= latestEvent else { throw RecordingError.invalidEnd }
            try flush()
            for stream in Stream.allCases {
                guard let sink = files[stream] else { throw RecordingError.closed }
                try sink.handle.synchronize()
                try sink.handle.close()
                files.removeValue(forKey: stream)
            }
            try observeClock(end, utc)
            try writeJSON("end.json", [
                "reason": reason.rawValue, "elapsed_ns": String(end - start),
                "end_utc": formatter.string(from: utc), "samples": frameCount * Stream.allCases.count,
                "frames": frameCount, "clock_shifts": shifts, "timing_warnings": timingWarnings
            ])
            closed = true
        } catch {
            try? flush()
            discardOpenHandles()
            throw error
        }
    }

    private func discardOpenHandles() {
        for sink in files.values { try? sink.handle.close() }
        files.removeAll()
        closed = true
    }

    deinit { discardOpenHandles() }
}
