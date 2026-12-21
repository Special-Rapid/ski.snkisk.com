import Dispatch
import Foundation

extension CaptureTests {
    private static func check(_ fixture: Fixture, _ path: URL,
                              _ expected: [RawSensor: (SensorStatus, Int)]) throws {
        let states = expected.mapValues { $0.0 }
        precondition(fixture.results.access { $0[0].sensors } == states)
        precondition(fixture.run.progress.sensors == states)
        let meta = try JSONSerialization.jsonObject(
            with: Data(contentsOf: path.appendingPathComponent("metadata.json"))) as! [String: Any]
        for sensor in RawSensor.allCases {
            let file = path.appendingPathComponent(sensor.rawValue + ".csv")
            let summary = path.appendingPathComponent(sensor.summaryName + ".json")
            let started = fixture.source.feeds.access { $0[sensor] != nil }
            let stops = fixture.source.feedStops.access { $0[sensor] ?? 0 }
            precondition(stops == (started ? 1 : 0))
            guard let (state, count) = expected[sensor] else {
                precondition(!started && meta[sensor.selectionKey] == nil)
                precondition(!FileManager.default.fileExists(atPath: file.path))
                precondition(!FileManager.default.fileExists(atPath: summary.path))
                continue
            }
            precondition(meta[sensor.selectionKey] as? Bool == true)
            let stored = try JSONDecoder().decode(SensorSummary.self, from: Data(contentsOf: summary))
            precondition(stored.schema == 1 && stored.sessionID == meta["session_id"] as? String)
            precondition(stored.sensor == (sensor == .accelerometer ? nil : sensor))
            precondition(stored.unit == (sensor == .accelerometer ? nil : sensor.unit))
            precondition(stored.status == state && stored.requestedHz == 25 && stored.timing.frames == count)
            if count > 0 {
                let rows = try String(contentsOf: file, encoding: .utf8).split(separator: "\n").dropFirst()
                precondition(rows.count == count)
                for (i, row) in rows.enumerated() {
                    let fields = row.split(separator: ",", omittingEmptySubsequences: false)
                    precondition(fields.count == 11 && fields[0] == stored.sessionID)
                    precondition(fields[1] == sensor.rawValue && fields[2] == String(i + 1))
                    precondition(Int64(fields[3])! - 100_000_000_000 == Int64(fields[4]))
                }
            }
        }
    }

    // Simulate two seconds of pressure on storage without wall-clock sleeps. At
    // the default cap each input still admits its entire burst independently.
    private static func verifyBacklog(_ parent: URL, hz: Int, count: Int) throws {
        let all = RawSensor.allCases
        let writer = try SessionWriter(parent: parent, uptime: 100, utc: Fixture.time(0).utc,
                                       requestedHz: hz, attitudeDirection: .unknown, sensors: Set(all))
        let controls = DispatchQueue(label: "test.burst-controls")
        let target = DispatchQueue(label: "test.burst-disk")
        let source = SyntheticSource()
        let feeds = all.map {
            SensorCapture(sensor: $0, writer: writer, hz: hz, source: source, controls: controls, target: target)
        }
        target.suspend()
        controls.sync {
            for feed in feeds { feed.begin(now: { Fixture.time(0) }) }
        }
        for i in 1...count {
            for sensor in all { source.raw(Double(i) / Double(hz), sensor: sensor) }
        }
        let end = Fixture.time(Double(count + 1) / Double(hz))
        _ = SensorCapture.finishRecording(feeds, trigger: end, now: { end })
        for sensor in all { source.raw(5, sensor: sensor) }
        controls.sync {}
        try writer.finish(.interrupted, uptime: end.uptime, utc: end.utc)
        let terminal: SensorStatus = count > 256 ? .overloaded : .finished
        let written = min(count, 256)
        let group = DispatchGroup()
        for feed in feeds {
            precondition(feed.status == terminal)
            group.enter()
            feed.drained { status in
                precondition(status == terminal)
                group.leave()
            }
        }
        target.resume()
        precondition(group.wait(timeout: .now() + 10) == .success)
        for sensor in all {
            precondition(source.feedStops.snapshot()[sensor] == 1)
            let report = try JSONDecoder().decode(SensorSummary.self,
                from: Data(contentsOf: writer.directory.appendingPathComponent(sensor.summaryName + ".json")))
            precondition(report.requestedHz == hz && report.status == terminal)
            precondition(report.timing.frames == written && report.timing.warnings == 0)
            let path = writer.directory.appendingPathComponent(sensor.rawValue + ".csv")
            let lines = try String(contentsOf: path, encoding: .utf8).split(separator: "\n")
            precondition(lines.count == written + 1)
            for (i, row) in lines.dropFirst().enumerated() {
                precondition(row.split(separator: ",")[2] == String(i + 1))
            }
        }
    }

    static func verifySensors(_ parent: URL) throws -> URL {
        for hz in [50, 100] { try verifyBacklog(parent, hz: hz, count: 2 * hz) }
        for count in [256, 257] { try verifyBacklog(parent, hz: 100, count: count) }
        let all = Set(RawSensor.allCases)
        let normal = try Fixture(parent, sensors: all)
        normal.send(0.01)
        DispatchQueue.concurrentPerform(iterations: 3) { index in
            let sensor = RawSensor.allCases[index]
            for n in 1...(index + 2) {
                normal.source.raw(Double(n) / 100, x: Double(index + 1), sensor: sensor)
            }
        }
        normal.send(0.05)
        normal.nextStopRead.access { action in
            action = { [source = normal.source, clock = normal.clock] in
                for sensor in RawSensor.allCases { source.raw(0.06, sensor: sensor) }
                clock.access { $0 = 0.062 }
            }
        }
        normal.run.stop()
        for sensor in all { normal.source.raw(0.08, sensor: sensor) }
        normal.run.interrupt()
        let path = try normal.expect(.stopped, 2)
        try check(normal, path, [.accelerometer: (.finished, 3), .gyroscope: (.finished, 4),
                                 .magnetometer: (.finished, 5)])
        let end = try JSONSerialization.jsonObject(
            with: Data(contentsOf: path.appendingPathComponent("end.json"))) as! [String: Any]
        precondition(end["elapsed_ns"] as? String == "62000000")
        for (i, sensor) in RawSensor.allCases.enumerated() {
            let file = path.appendingPathComponent(sensor.rawValue + ".csv")
            let lines = try String(contentsOf: file, encoding: .utf8).split(separator: "\n")
            precondition(lines[1].contains(",10000000,11000000,") && lines[1].contains(",\(i + 1).0 -0.5 -1.0,"))
            precondition(lines.last!.contains(",60000000,61000000,"))
        }

        let selected = try Fixture(parent, sensors: [.magnetometer])
        selected.source.raw(0.01, sensor: .magnetometer)
        selected.send(0.1)
        selected.run.stop()
        try check(selected, selected.expect(.stopped, 1), [.magnetometer: (.finished, 1)])
        // A retained callback must stay safe to invoke after admission closes.
        for _ in 0..<150_000 { selected.source.send(nil) }
        precondition(selected.results.snapshot().count == 1)

        // Stop from inside the synchronous start callback of the second extra feed.
        let cancelled = try Fixture(parent, deferred: true, sensors: all)
        cancelled.source.onStart.access { hook in
            hook = { [weak cancelled] sensor in
                guard let cancelled else { return }
                cancelled.source.raw(0.01, sensor: sensor)
                if sensor == .gyroscope {
                    cancelled.send(0.02)
                    cancelled.run.stop()
                }
            }
        }
        cancelled.run.begin()
        try check(cancelled, cancelled.expect(.stopped, 1),
                  [.accelerometer: (.finished, 1), .gyroscope: (.finished, 1), .magnetometer: (.notStarted, 0)])

        // The first stream is unavailable. Others retain their own status and clocks.
        let errors = try Fixture(parent, supported: false, sensors: all)
        errors.source.feeds.snapshot()[.gyroscope]?(nil)
        errors.source.raw(0.01, sensor: .magnetometer)
        errors.send(0.1)
        errors.run.stop()
        try check(errors, errors.expect(.stopped, 1),
                  [.accelerometer: (.unsupported, 0), .gyroscope: (.sensorError, 0), .magnetometer: (.finished, 1)])

        let quiet = try Fixture(parent, sensors: all)
        for second in 1...2 {
            quiet.send(Double(second))
            quiet.source.raw(Double(second) - 0.05)
            quiet.source.raw(Double(second) - 0.1, sensor: .gyroscope)
        }
        quiet.run.checkDeadline()
        precondition(quiet.run.progress.sensors[.magnetometer] == .silent)
        quiet.source.raw(2.1, sensor: .magnetometer)
        quiet.send(2.2)
        quiet.run.stop()
        try check(quiet, quiet.expect(.stopped, 3),
                  [.accelerometer: (.finished, 2), .gyroscope: (.finished, 2), .magnetometer: (.silent, 0)])

        let scratch = parent.appendingPathComponent("write-failure")
        let manager = FileManager.default
        try manager.createDirectory(at: scratch, withIntermediateDirectories: false)
        let failure = try Fixture(scratch, sensors: all)
        let sessions = try manager.contentsOfDirectory(at: scratch, includingPropertiesForKeys: nil)
        precondition(sessions.count == 1)
        try manager.createDirectory(at: sessions[0].appendingPathComponent("gyroscope.csv"),
                                    withIntermediateDirectories: false)
        for sensor in all { failure.source.raw(0.01, sensor: sensor) }
        failure.send(0.1)
        failure.run.stop()
        try check(failure, failure.expect(.stopped, 1),
                  [.accelerometer: (.finished, 1), .gyroscope: (.writeFailed, 0), .magnetometer: (.finished, 1)])

        let calls = Box(0)
        let low = try Fixture(parent, storage: RecordingStorage { _ in
            calls.access { $0 += 1; return $0 == 1 ? RecordingStorage.startBytes : SensorCapture.reserveBytes - 1 }
        }, sensors: all)
        for second in 1...5 {
            for sensor in all { low.source.raw(Double(second) - 0.01, sensor: sensor) }
            low.send(Double(second))
        }
        low.run.checkDeadline()
        for _ in all { precondition(low.source.sensorStopped.wait(timeout: .now() + 5) == .success) }
        low.send(5.5)
        low.run.stop()
        try check(low, low.expect(.stopped, 6), Dictionary(uniqueKeysWithValues: all.map { ($0, (.lowStorage, 5)) }))
        return path
    }
}
