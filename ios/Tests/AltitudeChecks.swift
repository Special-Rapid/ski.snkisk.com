import Dispatch
import Foundation

private final class TestAltimeter: AltitudeSource, Sendable {
    let altitudeAccess: AltitudeAccess
    let started = DispatchSemaphore(value: 0)
    let stopped = DispatchSemaphore(value: 0)
    let callback = Box<(@Sendable (AltitudeReading?) -> Void)?>(nil)
    let stops = Box(0)

    init(_ access: AltitudeAccess = .authorized) { altitudeAccess = access }

    func startAltitude(_ receive: @escaping @Sendable (AltitudeReading?) -> Void) {
        precondition(altitudeAccess == .authorized && callback.snapshot() == nil)
        callback.access { $0 = receive }
        started.signal()
    }

    func send(_ t: Double, meters: Double = 0, pressure: Double = 101.325, delay: Double = 0.01) {
        callback.snapshot()?(AltitudeReading(measured: 100 + t, receipt: Fixture.time(t + delay),
                                             relativeMeters: meters, kilopascals: pressure))
    }

    func stopAltitude() {
        stops.access { $0 += 1 }
        stopped.signal()
    }

    func wait() { precondition(started.wait(timeout: .now() + 5) == .success) }
}

extension CaptureTests {
    @discardableResult
    private static func summary(_ test: Fixture, _ path: URL, _ status: AltitudeStatus,
                                _ count: Int) throws -> AltitudeSummary {
        let metadata = try JSONSerialization.jsonObject(
            with: Data(contentsOf: path.appendingPathComponent("metadata.json"))) as! [String: Any]
        let data = try Data(contentsOf: path.appendingPathComponent("altimeter.json"))
        let report = try JSONDecoder().decode(AltitudeSummary.self, from: data)
        precondition(report.schema == 1 && report.sessionID == metadata["session_id"] as? String)
        precondition(metadata["record_altimeter"] as? Bool == true)
        precondition(report.sensor == "altimeter" && report.units == ["m", "kPa"] && report.reference == "first_event")
        precondition(test.results.snapshot()[0].altitude == status && test.run.progress.altitude == status)
        precondition(report.status == status && report.timing.frames == count)
        if count == 0 { precondition(report.referenceElapsedNs == nil && report.firstRelativeMeters == nil) }
        return report
    }

    static func verifyAltitude(_ parent: URL) throws -> URL {
        let source = TestAltimeter()
        let travel = TestTravel()
        let test = try Fixture(parent, sensors: Set(RawSensor.allCases), altimeter: source, travel: travel)
        travel.wait()
        travel.fix(0.1, received: 0.25, speed: 4.01234567)
        source.wait()
        precondition(test.run.progress.altitude == .waiting)
        test.run.observe(DeviceReading(percent: 76, battery: .charging, heat: .fair, lowPower: true))
        for second in 1...7 {
            let t = Double(second)
            for sensor in RawSensor.allCases { test.source.raw(t - 0.05, sensor: sensor) }
            if second == 4 { source.send(t - 0.04) }
            test.send(t)
            test.run.checkDeadline()
        }
        precondition(test.run.progress.altitude == .receiving)
        precondition(test.run.mark())
        test.nextStopRead.access { fn in
            fn = { [clock = test.clock] in
                source.send(7.1, meters: -2.75, pressure: 101.356)
                clock.access { $0 = 7.2 }
            }
        }
        test.run.stop()
        source.send(7.3, meters: 100)
        let path = try test.expect(.stopped, 7)
        let report = try summary(test, path, .finished, 2)
        precondition(report.referenceElapsedNs == 3_960_000_000 && report.firstRelativeMeters == 0)
        precondition(report.timing.maxIntervalNs == 3_140_000_000 && report.timing.warnings == 0)
        precondition(report.timing.matches(frames: 2, warnings: 0, elapsedNs: 7_200_000_000, cadence: .altimeter))
        precondition(!report.timing.matches(frames: 2, warnings: 0, elapsedNs: 7_200_000_000))
        precondition(test.run.progress.sensors.count == 3 && test.run.progress.sensors.values.allSatisfy { $0 == .finished })
        precondition(source.stops.snapshot() == 1)
        let csv = try String(contentsOf: path.appendingPathComponent("altimeter.csv"), encoding: .utf8)
        let lines = csv.split(separator: "\n")
        precondition(lines.count == 3 && lines[2].contains(",ok,-2.75 101.356,"))
        let end = try JSONSerialization.jsonObject(
            with: Data(contentsOf: path.appendingPathComponent("end.json"))) as! [String: Any]
        precondition(end["elapsed_ns"] as? String == "7200000000")

        for access: AltitudeAccess in [.unavailable, .denied, .undecided, .restricted] {
            let input = TestAltimeter(access)
            let blocked = try Fixture(parent, altimeter: input)
            for _ in 0..<500 where blocked.run.progress.altitude == .waiting {
                Thread.sleep(forTimeInterval: 0.002)
            }
            blocked.send(0.05)
            blocked.run.stop()
            let directory = try blocked.expect(.stopped, 1)
            try summary(blocked, directory, access == .unavailable ? .unsupported : .notAuthorized, 0)
            precondition(input.callback.snapshot() == nil && input.stops.snapshot() == 0)
            precondition(!FileManager.default.fileExists(atPath: directory.appendingPathComponent("altimeter.csv").path))
        }
        let unopened = TestAltimeter()
        let early = try Fixture(parent, deferred: true, altimeter: unopened)
        early.advance(0.01)
        early.run.interrupt()
        try summary(early, early.expect(.interrupted, 0), .notStarted, 0)
        precondition(unopened.callback.snapshot() == nil)

        try verifyAltitudeTiming(parent)
        try verifyAltitudeFailures(parent)
        return path
    }

    private static func verifyAltitudeTiming(_ parent: URL) throws {
        let input = TestAltimeter()
        let test = try Fixture(parent, altimeter: input)
        input.wait()
        input.send(0.25)
        input.send(0.25)
        input.send(0.2)
        for i in 1...11 { test.send(Double(i)) }
        input.send(10.9, delay: -0.01)
        test.run.stop()
        let path = try test.expect(.stopped, 11)
        let timing = try summary(test, path, .finished, 4).timing
        precondition(timing.gaps == 1 && timing.duplicates == 1 && timing.earlyReceipts == 1)
        precondition(timing.reversals == 1 && timing.receiptReversals == 1 && timing.warnings == 3)
        precondition(timing.matches(frames: 4, warnings: 3, elapsedNs: 11_000_000_000, cadence: .altimeter))

        for initial in [true, false] {
            let silent = TestAltimeter()
            let quiet = try Fixture(parent, altimeter: silent)
            silent.wait()
            if !initial { silent.send(0.1) }
            for i in 1...16 { quiet.send(Double(i)) }
            if initial { quiet.run.checkDeadline() }
            else { silent.send(16) }
            precondition(silent.stopped.wait(timeout: .now() + 5) == .success)
            quiet.send(16.1)
            quiet.run.stop()
            try summary(quiet, quiet.expect(.stopped, 17), .silent, initial ? 0 : 1)
        }
    }

    private static func verifyAltitudeFailures(_ parent: URL) throws {
        for pressure: Double? in [nil, .nan, -.infinity, 0, -1] {
            let source = TestAltimeter()
            let fail = try Fixture(parent, altimeter: source)
            source.wait()
            if let pressure { source.send(0.1, pressure: pressure) }
            else { source.callback.snapshot()?(nil) }
            source.send(0.15)
            fail.send(0.2)
            fail.run.stop()
            try summary(fail, fail.expect(.stopped, 1), .sensorError, 0)
        }
        let manager = FileManager.default
        let folder = parent.appendingPathComponent("altitude-failure")
        try manager.createDirectory(at: folder, withIntermediateDirectories: false)
        let input = TestAltimeter()
        let failed = try Fixture(folder, altimeter: input)
        input.wait()
        let records = try manager.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil)
        try manager.createDirectory(at: records[0].appendingPathComponent("altimeter.csv"),
                                    withIntermediateDirectories: false)
        input.send(0.1)
        failed.send(0.2)
        failed.run.stop()
        try summary(failed, failed.expect(.stopped, 1), .writeFailed, 0)

        let calls = Box(0)
        let lowInput = TestAltimeter()
        let low = try Fixture(parent, storage: RecordingStorage { _ in
            calls.access { $0 += 1; return $0 == 1 ? RecordingStorage.startBytes : SensorCapture.reserveBytes - 1 }
        }, altimeter: lowInput)
        lowInput.wait()
        lowInput.send(0.1)
        for i in 1...5 { low.send(Double(i)) }
        low.run.checkDeadline()
        precondition(lowInput.stopped.wait(timeout: .now() + 5) == .success)
        low.send(5.1)
        low.run.stop()
        try summary(low, low.expect(.stopped, 6), .lowStorage, 1)

        let writer = try SessionWriter(parent: parent, uptime: 100, utc: Fixture.time(0).utc,
                                       requestedHz: 50, attitudeDirection: .unknown, recordAltitude: true)
        let controls = DispatchQueue(label: "test.altitude-control")
        let target = DispatchQueue(label: "test.altitude-disk")
        let busy = TestAltimeter()
        let feed = AltitudeCapture(source: busy, writer: writer, controls: controls, target: target, limit: 2)
        target.suspend()
        controls.sync { feed.begin(now: { Fixture.time(0) }) }
        for i in 1...5 { busy.send(Double(i)) }
        precondition(busy.stopped.wait(timeout: .now() + 5) == .success)
        let done = DispatchSemaphore(value: 0)
        feed.drained { done.signal() }
        target.resume()
        precondition(done.wait(timeout: .now() + 5) == .success)
        try writer.finish(.interrupted, uptime: 106, utc: Fixture.time(6).utc)
        let result = try JSONDecoder().decode(AltitudeSummary.self,
            from: Data(contentsOf: writer.directory.appendingPathComponent("altimeter.json")))
        precondition(feed.status == .overloaded && result.status == .overloaded && result.timing.frames == 2)
    }
}
