import Foundation

private enum TestError: Error { case assertion(String) }

private func check(_ condition: Bool, _ message: String) throws {
    if !condition { throw TestError.assertion(message) }
}

private func expectFailure(_ body: () throws -> Void) throws {
    do { try body() } catch { return }
    throw TestError.assertion("Expected failure")
}

@main
struct RecordingTests {
    private static let utc = Date(timeIntervalSince1970: 1_700_000_000)
    private static let start = 111_111.0000000004

    static func main() throws {
        let parent = URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: true)
        let fm = FileManager.default
        func writer(_ rate: Int = 50) throws -> SessionWriter {
            try SessionWriter(parent: parent, uptime: start, utc: utc, requestedHz: rate,
                              attitudeDirection: .deviceToReference)
        }
        func frame(_ time: Double, receipt: Double? = nil, shift: Double = 0,
                   q: [Double] = [0, 0, 0, 1]) -> MotionFrame {
            let received = receipt ?? (time + 0.002)
            return MotionFrame(uptime: start + time, receivedUptime: start + received,
                               receivedUTC: utc.addingTimeInterval(received + shift),
                               attitude: q, rotationRate: [1, 2, 3], gravity: [0, 0, -1],
                               userAcceleration: [-0.5, 0, 0])
        }
        func hasEnd(_ log: SessionWriter) -> Bool {
            fm.fileExists(atPath: log.directory.appendingPathComponent("end.json").path)
        }
        func read(_ log: SessionWriter, _ name: String) throws -> String {
            try String(contentsOf: log.directory.appendingPathComponent(name), encoding: .utf8)
        }
        for t in [-1, Double.infinity, Double.nan, 1e30] {
            try expectFailure { _ = try SessionWriter.nanoseconds(t) }
        }
        try expectFailure { _ = try writer(80) }
        try check(try SessionWriter.nanoseconds(0.0000000006) == 1, "Nanosecond rounding")

        func timing(_ log: SessionWriter) throws -> FrameTiming {
            struct Marker: Decodable { let timing: FrameTiming }
            let decoder = JSONDecoder()
            decoder.keyDecodingStrategy = .convertFromSnakeCase
            let bytes = try Data(contentsOf: log.directory.appendingPathComponent("end.json"))
            return try decoder.decode(Marker.self, from: bytes).timing
        }

        let clean = try writer()
        let half = sqrt(0.5)
        try clean.record(frame(0.0200000004, q: [half, 0, 0, half]))
        try clean.record(frame(0.04, q: [0.5, 0.5, 0.5, 0.5]))
        try clean.record(frame(0.06, q: [-0.5, -0.5, -0.5, -0.5]))
        try check(!hasEnd(clean), "No premature completion")
        try clean.finish(.stopped, uptime: start + 0.08, utc: utc.addingTimeInterval(0.08))
        try check(clean.frameCount == 3 && clean.timingWarnings == 0, "Paired sample count")
        try check(hasEnd(clean), "Missing completion marker")
        let good = try timing(clean)
        try check(good.matches(frames: 3, warnings: 0, elapsedNs: 80_000_000), "Valid summary")
        try check(good.spanNs == 39_999_999 && good.measuredHz == 2e9 / 39_999_999 &&
                  good.maxIntervalNs == 20_000_000 && good.maxDelayNs == 2_000_000,
                  "Frequency and maximum latency")
        try check(!good.matches(frames: 2, warnings: 0, elapsedNs: 80_000_000), "Count mismatch")
        try check(!good.matches(frames: 3, warnings: 0, elapsedNs: 39_999_998), "Span exceeds duration")
        try expectFailure { try clean.finish(.stopped, uptime: start + 1, utc: utc) }
        try expectFailure { try clean.record(frame(0.08)) }

        let warnings = try writer(25)
        try warnings.record(frame(-0.1, receipt: 0))
        try warnings.record(frame(0.1, receipt: 0.2))
        try warnings.record(frame(0.1, receipt: 0.2))
        try warnings.record(frame(0.05, receipt: 0.1))
        try warnings.record(frame(0.5, receipt: 0.49, shift: 3))
        try warnings.finish(.interrupted, uptime: start + 1, utc: utc.addingTimeInterval(1))
        let csv = try read(warnings, "gravity.csv")
        for flag in ["before_start", "duplicate", "reversed", "receipt_reversed", "early_receipt", "gap"] {
            try check(csv.contains(flag), "Timing anomaly missing")
        }
        try check(warnings.timingWarnings == 4, "Count warning frames once")
        let flagged = try timing(warnings)
        try check(flagged.matches(frames: 5, warnings: 4, elapsedNs: 1_000_000_000), "Overlapping warnings")
        try check(flagged.beforeStart == 1 && flagged.reversals == 1 && flagged.duplicates == 1,
                  "Separate timing anomalies")
        try check(flagged.measuredHz == nil && flagged.gaps == 1 && flagged.maxIntervalNs == 450_000_000,
                  "No rate from reversed timestamps")
        try check(flagged.earlyReceipts == 1 && flagged.maxEarlyNs == 10_000_000 &&
                  flagged.maxDelayNs == 100_000_000 && flagged.receiptReversals == 1, "Signed delays")

        let boundary = try writer()
        try boundary.record(frame(0, receipt: -0.01))
        try boundary.record(frame(0.25, receipt: 0.245))
        try boundary.finish(.stopped, uptime: start + 0.30, utc: utc.addingTimeInterval(0.30))
        let early = try timing(boundary)
        try check(early.matches(frames: 2, warnings: 2, elapsedNs: 300_000_000), "All early")
        try check(early.maxDelayNs == nil && early.receiptBeforeStart == 1 && early.earlyReceipts == 2,
                  "No fabricated zero delay")
        try check(early.gaps == 0 && early.measuredHz == 4, "250 ms is not a gap")
        let crossed = try writer()
        try crossed.record(frame(-0.7, receipt: 0))
        try crossed.record(frame(0.01, receipt: -0.9))
        try crossed.finish(.interrupted, uptime: start + 0.08, utc: utc.addingTimeInterval(0.08))
        let outside = try timing(crossed)
        try check(outside.matches(frames: 2, warnings: 2, elapsedNs: 80_000_000),
                  "Pre-start values can exceed the elapsed recording time")
        try check(outside.maxDelayNs == 700_000_000 && outside.maxEarlyNs == 910_000_000,
                  "Pre-start durations preserved")

        // Cross all orderings around the start and the gap threshold for two complete frames.
        let stamps: [Int64] = [0, 1, 2, 250_000_001, 250_000_002]
        let pairs = stamps.flatMap { m in stamps.map { r in (measured: m, received: r) } }
        for a in pairs {
            for b in pairs {
                var combined = FrameTiming()
                _ = combined.append(measured: a.measured, received: a.received, start: 1,
                                    first: nil, previous: nil)
                _ = combined.append(measured: b.measured, received: b.received, start: 1,
                                    first: a.measured, previous: a)
                try check(combined.matches(frames: 2, warnings: combined.warnings, elapsedNs: 250_000_001),
                          "Rejected a possible timing pair")
                for c in pairs {
                    var triple = combined
                    _ = triple.append(measured: c.measured, received: c.received, start: 1,
                                      first: a.measured, previous: b)
                    try check(triple.matches(frames: 3, warnings: triple.warnings, elapsedNs: 250_000_001),
                              "Rejected a possible timing triple")
                }
            }
        }

        let noFrames = try writer()
        try noFrames.finish(.error, uptime: start + 1, utc: utc.addingTimeInterval(1))
        let zero = try timing(noFrames)
        try check(zero.matches(frames: 0, warnings: 0, elapsedNs: 1_000_000_000), "Empty summary")
        try check(zero.measuredHz == nil && zero.maxIntervalNs == nil && zero.maxDelayNs == nil,
                  "No values inferred without measurements")
        try check(try read(warnings, "time-anchors.csv").split(separator: "\n").count == 4, "Clock steps")

        for q in [[0.0, 0, 0, 0], [Double.nan, 0, 0, 1], [1.0, 2, 3]] {
            let invalid = try writer()
            try invalid.record(frame(0.1))
            try expectFailure { try invalid.record(frame(0.2, q: q)) }
            try expectFailure { try invalid.finish(.stopped, uptime: start + 1, utc: utc) }
            try check(!hasEnd(invalid), "Failure cannot become a clean stop")
            try check(try read(invalid, "gravity.csv").split(separator: "\n").count == 2, "Lost previous frame")
        }

        let empty = try writer()
        try expectFailure { try empty.finish(.stopped, uptime: start + 1, utc: utc) }
        try check(!hasEnd(empty), "Empty capture cannot be reported as complete")

        let interrupted = try writer()
        try interrupted.record(frame(0.1))
        try expectFailure { try interrupted.finish(.stopped, uptime: start + 0.099, utc: utc) }
        try check(!hasEnd(interrupted), "Invalid terminal time must fail")

        let badTarget = try writer()
        try badTarget.record(frame(0.1))
        let blocked = badTarget.directory.appendingPathComponent("end.json")
        try fm.createDirectory(at: blocked, withIntermediateDirectories: false)
        try expectFailure { try badTarget.finish(.stopped, uptime: start + 0.5, utc: utc) }
        try expectFailure { try badTarget.record(frame(0.2)) }
        try check((try? Data(contentsOf: blocked)) == nil, "Failed marker cannot indicate success")

        let many = try writer(100)
        for sample in 1...1200 { try many.record(frame(Double(sample) / 100)) }
        let checkpoint = try read(many, "rotation-rate.csv")
        try check(checkpoint.split(separator: "\n").count >= 1101, "Periodic flush")
        try many.finish(.timeLimit, uptime: start + 12.1, utc: utc.addingTimeInterval(12.1))
        try check(try read(many, "attitude.csv").split(separator: "\n").count == 1201, "Flush on close")
        print(clean.directory.lastPathComponent)
    }
}
