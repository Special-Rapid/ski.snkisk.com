import Foundation

/// Independent Core Motion streams. Preserve the established accelerometer file names.
enum RawSensor: String, CaseIterable, Codable, Sendable {
    case accelerometer, gyroscope, magnetometer

    var summaryName: String { self == .accelerometer ? "acceleration" : rawValue }
    var selectionKey: String { "record_" + summaryName }
    var unit: String {
        switch self {
        case .accelerometer: "g"
        case .gyroscope: "rad/s"
        case .magnetometer: "uT"
        }
    }
}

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

/// Self-reported placement uses the Android recording vocabulary. No location is inferred.
struct Placement: Sendable, Equatable {
    enum Position: String, CaseIterable, Sendable { case unknown, chest, waist, thigh, backpack }
    enum TopEdge: String, CaseIterable, Sendable { case unknown, up, down, left, right }
    enum Attachment: String, CaseIterable, Sendable { case unknown, fixed, loose }

    var position: Position = .unknown
    var topEdge: TopEdge = .unknown
    var attachment: Attachment = .unknown

    var fields: [String: String] {
        ["source": "self_reported", "position": position.rawValue,
         "top_edge": topEdge.rawValue, "attachment": attachment.rawValue]
    }

    init(position: Position = .unknown, topEdge: TopEdge = .unknown, attachment: Attachment = .unknown) {
        self.position = position
        self.topEdge = topEdge
        self.attachment = attachment
    }

    init?(fields: [String: String]?) {
        guard let fields, fields["source"] == "self_reported",
              let position = Position(rawValue: fields["position"] ?? ""),
              let edge = TopEdge(rawValue: fields["top_edge"] ?? ""),
              let attachment = Attachment(rawValue: fields["attachment"] ?? "") else { return nil }
        self.init(position: position, topEdge: edge, attachment: attachment)
    }
}

/// Stored only in local metadata. A missing field is never filled from a later build.
struct RecordingApp: Equatable, Sendable {
    let version: String?
    let build: String?

    init(version: String?, build: String?) {
        func numeric(_ text: String?, parts: ClosedRange<Int>) -> String? {
            guard let text, (1...32).contains(text.utf8.count) else { return nil }
            let numbers = text.split(separator: ".", omittingEmptySubsequences: false)
            guard parts.contains(numbers.count),
                  numbers.allSatisfy({ !$0.isEmpty && $0.utf8.allSatisfy { (48...57).contains($0) } })
            else { return nil }
            return text
        }
        self.version = numeric(version, parts: 3...3)
        self.build = numeric(build, parts: 1...3)
    }

    static var current: RecordingApp {
        RecordingApp(version: Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String,
                     build: Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String)
    }
}

enum SessionEnd: String {
    case stopped, interrupted, overloaded, error
    case timeLimit = "time_limit"
    case lowStorage = "low_storage"

    // Keep the shared and legacy reason generic. Only local history reads the detail.
    var markerReason: String { self == .lowStorage ? Self.interrupted.rawValue : rawValue }
    var stopDetail: String? { self == .lowStorage ? rawValue : nil }
}

/// One timestamp pair covers all four values from the same device motion callback.
/// This summary is local to the phone. The share projection has its own end marker.
struct FrameTiming: Codable, Sendable {
    private(set) var frames = 0
    private(set) var warnings = 0
    private(set) var beforeStart = 0
    private(set) var receiptBeforeStart = 0
    private(set) var reversals = 0
    private(set) var duplicates = 0
    private(set) var receiptReversals = 0
    private(set) var gaps = 0
    private(set) var earlyReceipts = 0
    private(set) var spanNs: Int64?
    private(set) var maxIntervalNs: Int64?
    private(set) var maxDelayNs: Int64?
    private(set) var maxEarlyNs: Int64?

    enum Cadence: Int64 {
        case motion = 250_000_000
        case altimeter = 10_000_000_000
    }

    var measuredHz: Double? {
        guard let spanNs, spanNs > 0, frames > 1, beforeStart == 0,
              reversals == 0, duplicates == 0 else { return nil }
        return Double(frames - 1) * 1e9 / Double(spanNs)
    }

    mutating func append(measured: Int64, received: Int64, start: Int64, first: Int64?,
                         previous: (measured: Int64, received: Int64)?, cadence: Cadence = .motion) -> String {
        var issues = [String]()
        if measured < start {
            beforeStart += 1
            issues.append("before_start")
        }
        if received < start {
            receiptBeforeStart += 1
            issues.append("receipt_before_start")
        }
        if received < measured {
            earlyReceipts += 1
            maxEarlyNs = max(maxEarlyNs ?? 0, measured - received)
            issues.append("early_receipt")
        } else {
            maxDelayNs = max(maxDelayNs ?? 0, received - measured)
        }
        if let last = previous, let first {
            let interval = measured - last.measured
            if interval < 0 {
                reversals += 1
                issues.append("reversed")
            } else if interval == 0 {
                duplicates += 1
                issues.append("duplicate")
            } else {
                maxIntervalNs = max(maxIntervalNs ?? 0, interval)
            }
            if received < last.received {
                receiptReversals += 1
                issues.append("receipt_reversed")
            }
            if interval > cadence.rawValue {
                gaps += 1
                issues.append("gap")
            }
            if reversals == 0 && duplicates == 0 { spanNs = measured - first }
            else { spanNs = nil }
        }
        frames += 1
        if !issues.isEmpty { warnings += 1 }
        return issues.isEmpty ? "ok" : issues.joined(separator: "|")
    }

    // The optional details are a cache. Bind them to this session so a damaged or
    // misplaced summary can be ignored without reading every CSV during history load.
    func check(session: String, elapsedNs: Int64, shifts: Int) -> String {
        let counts = [frames, warnings, beforeStart, receiptBeforeStart, reversals,
                      duplicates, receiptReversals, gaps, earlyReceipts, shifts]
        let durations: [Int64] = [elapsedNs, spanNs ?? -1, maxIntervalNs ?? -1, maxDelayNs ?? -1, maxEarlyNs ?? -1]
        // CRC-32/ISO-HDLC over the UUID and fixed-width little-endian integers.
        // Durations are nonnegative. -1 denotes a missing value in version 1.
        var bytes = Array(session.utf8)
        for number in counts.map({ Int64($0) }) + durations {
            withUnsafeBytes(of: number.littleEndian) { bytes.append(contentsOf: $0) }
        }
        var crc = UInt32.max
        for byte in bytes {
            crc ^= UInt32(byte)
            for _ in 0..<8 {
                crc = (crc >> 1) ^ (crc & 1 == 0 ? 0 : 0xedb88320)
            }
        }
        return "v1-" + String(~crc, radix: 16)
    }

    func matches(frames expected: Int, warnings flagged: Int, elapsedNs: Int64,
                 cadence: Cadence = .motion) -> Bool {
        guard (0...(Int.max / 4)).contains(expected) else { return false }
        let pairs = max(0, expected - 1)
        // A pre-start receipt always has a pre-start measurement or an early receipt.
        // Conversely a pre-start measurement received after start must have positive delay.
        let causes = [beforeStart, earlyReceipts, reversals, duplicates, receiptReversals, gaps]
        guard frames == expected, warnings == flagged, (0...frames).contains(warnings),
              (0...warnings).contains(receiptBeforeStart), causes.allSatisfy({ (0...warnings).contains($0) }),
              receiptBeforeStart <= beforeStart + earlyReceipts,
              beforeStart + earlyReceipts - receiptBeforeStart <= warnings,
              beforeStart <= receiptBeforeStart || (maxDelayNs ?? 0) > 0,
              reversals + duplicates + gaps <= min(pairs, warnings), receiptReversals <= pairs,
              // Pairwise flags can occupy only the frames after the first one.
              warnings <= beforeStart + earlyReceipts + min(pairs, reversals + duplicates + gaps + receiptReversals),
              (maxDelayNs != nil) == (frames > earlyReceipts), (maxDelayNs ?? 0) >= 0,
              (maxEarlyNs != nil) == (earlyReceipts > 0), (maxEarlyNs ?? 1) > 0,
              beforeStart > 0 || (maxIntervalNs ?? 0) <= elapsedNs,
              beforeStart > 0 || (maxDelayNs ?? 0) <= elapsedNs,
              receiptBeforeStart > 0 || (maxEarlyNs ?? 0) <= elapsedNs,
              (maxIntervalNs != nil) == (pairs > reversals + duplicates), (maxIntervalNs ?? 1) > 0,
              ((maxIntervalNs ?? 0) > cadence.rawValue) == (gaps > 0),
              (spanNs != nil) == (pairs > 0 && duplicates == 0 && reversals == 0) else { return false }
        if let spanNs, let maxIntervalNs {
            guard beforeStart > 0 || spanNs <= elapsedNs,
                  fits(span: spanNs, largest: maxIntervalNs, intervals: pairs, cadence: cadence) else { return false }
        }
        return fitsReceiptOrder(pairs: pairs, cadence: cadence)
    }

    private func fitsReceiptOrder(pairs: Int, cadence: Cadence) -> Bool {
        // For receipts to reverse, the measurement interval must be strictly
        // smaller than the possible change in signed delivery delay.
        let (range, overflow) = (maxDelayNs ?? 0).addingReportingOverflow(maxEarlyNs ?? 0)
        if overflow { return true }
        let spread = range - (maxDelayNs == nil && earlyReceipts > 0 ? 1 : 0)
        if spread == 0 { return receiptReversals == reversals }
        let rising = pairs - reversals - duplicates
        let required = receiptReversals - reversals - duplicates
        guard required > 0, let largest = maxIntervalNs else { return true }
        guard spread > 1, largest < spread || required < rising,
              spread > cadence.rawValue + 1 || required <= rising - gaps else { return false }
        guard let spanNs else { return true }
        // A run of reversed receipts loses at least one ns per step.
        if required == pairs { return spanNs <= spread - Int64(pairs) }
        let (unrestricted, large) = Int64(pairs - required).multipliedReportingOverflow(by: largest)
        if large || unrestricted >= spanNs { return true }
        return (spanNs - unrestricted - 1) / (spread - 1) < Int64(required)
    }

    private func fits(span: Int64, largest: Int64, intervals: Int, cadence: Cadence) -> Bool {
        guard span >= largest else { return false }
        // Account for one actual maximum. Every other interval contributes at least
        // 1 ns, plus the threshold when it is a gap. Divide before multiplying large counts.
        let remaining = span - largest
        let others = Int64(intervals - 1)
        let long = Int64(max(0, gaps - 1))
        guard remaining >= others, (remaining - others) / cadence.rawValue >= long else { return false }

        // Short intervals cannot exceed the threshold. A mathematical upper
        // bound above Int64.max covers every representable remaining duration.
        let (shortLimit, overflow) = (others - long).multipliedReportingOverflow(by: min(largest, cadence.rawValue))
        if overflow || remaining <= shortLimit { return true }
        return (remaining - shortLimit - 1) / largest < long
    }
}

private struct EndMarker: Encodable {
    let reason, elapsedNs, endUtc: String
    let stopDetail: String?
    let samples, frames, clockShifts, timingWarnings: Int
    let timing: FrameTiming
    let timingCheck: String
    let device: DeviceSummary?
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
    let id: String
    let start: Int64
    private let formatter = ISO8601DateFormatter()
    private var files = [Stream: Sink]()
    private var anchor: (Int64, Date)
    private var shifts = 0
    private var previous: (measured: Int64, received: Int64)?
    private var latestEvent: Int64 = 0
    private var checkpoint: Int64
    private var closed = false
    private var firstMeasurement: Int64?
    private var timing = FrameTiming()
    var frameCount: Int { timing.frames }
    var timingWarnings: Int { timing.warnings }

    init(parent: URL, uptime: Double, utc: Date, requestedHz: Int,
         attitudeDirection: AttitudeDirection, placement: Placement? = nil, app: RecordingApp? = nil,
         sensors: Set<RawSensor> = [], recordAltitude: Bool = false, recordTravel: Bool = false) throws {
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
            var metadata: [String: Any] = [
                "schema": 1, "source": "iOS Core Motion", "session_id": id,
                "clock": "systemUptime", "start_ns": String(start),
                "start_utc": formatter.string(from: utc), "requested_hz": requestedHz,
                "attitude_frame": "xArbitraryZVertical", "attitude_direction": attitudeDirection.rawValue
            ]
            for sensor in sensors { metadata[sensor.selectionKey] = true }
            if recordTravel { metadata["record_travel"] = true }
            if recordAltitude { metadata["record_altimeter"] = true }
            metadata["placement"] = placement?.fields
            metadata["app_version"] = app?.version
            metadata["app_build"] = app?.build
            try writeJSON("metadata.json", metadata)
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
            var next = timing
            let flag = next.append(measured: measured, received: received, start: start,
                                   first: firstMeasurement, previous: previous)
            let common = ",\(frameCount + 1),\(measured),\(measured - start),\(received - start),\(utc),,\(flag),"
            for stream in Stream.allCases {
                let raw = stream.values(in: frame).map { String($0) }.joined(separator: " ")
                let row = id + "," + stream.rawValue + common + raw + ",\(frame.uptime)\n"
                guard files[stream] != nil else { throw RecordingError.closed }
                files[stream]?.buffer.append(contentsOf: row.utf8)
            }
            if firstMeasurement == nil { firstMeasurement = measured }
            timing = next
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

    func finish(_ reason: SessionEnd, uptime: Double, utc: Date, device: DeviceSummary? = nil) throws {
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
            let marker = EndMarker(reason: reason.markerReason, elapsedNs: String(end - start),
                                   endUtc: formatter.string(from: utc), stopDetail: reason.stopDetail,
                                   samples: frameCount * Stream.allCases.count,
                                   frames: frameCount, clockShifts: shifts, timingWarnings: timingWarnings,
                                   timing: timing,
                                   timingCheck: timing.check(session: id, elapsedNs: end - start, shifts: shifts),
                                   device: device?.finished(elapsed: end - start))
            let encoder = JSONEncoder()
            encoder.outputFormatting = [.sortedKeys]
            encoder.keyEncodingStrategy = .convertToSnakeCase
            try encoder.encode(marker).write(to: directory.appendingPathComponent("end.json"), options: .atomic)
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
