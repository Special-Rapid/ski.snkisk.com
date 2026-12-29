import Dispatch
import Foundation

final class TestTravel: TravelSource, Sendable {
    private let started = DispatchSemaphore(value: 0)
    let stopped = DispatchSemaphore(value: 0)
    let callback = Box<(@Sendable (TravelEvent) -> Void)?>(nil)
    let stops = Box(0)

    func startTravel(_ receive: @escaping @Sendable (TravelEvent) -> Void) {
        precondition(callback.snapshot() == nil)
        callback.access { $0 = receive }
        started.signal()
    }

    func wait() { precondition(started.wait(timeout: .now() + 5) == .success) }

    func fix(_ t: Double, received: Double, shift: Double = 0, speed: Double = 0, speedError: Double = 0,
             course: Double = 0, courseError: Double = 0, horizontal: Double = 5) {
        let stamp = MotionTime(uptime: 100 + received, utc: Fixture.time(received + shift).utc)
        callback.snapshot()?(.fix(TravelFix(measured: Fixture.time(t).utc, receipt: stamp,
                                            speed: speed, speedAccuracy: speedError,
                                            course: course, courseAccuracy: courseError,
                                            horizontalAccuracy: horizontal, simulated: true, accessory: false)))
    }

    func stopTravel() {
        stops.access { $0 += 1 }
        stopped.signal()
    }
}

extension CaptureTests {
    @discardableResult
    private static func travelSummary(_ test: Fixture, _ path: URL, _ status: TravelStatus,
                                      _ count: Int) throws -> TravelSummary {
        let meta = try JSONSerialization.jsonObject(
            with: Data(contentsOf: path.appendingPathComponent("metadata.json"))) as! [String: Any]
        let summary = try JSONDecoder().decode(TravelSummary.self,
            from: Data(contentsOf: path.appendingPathComponent("travel.json")))
        precondition(meta["record_travel"] as? Bool == true && summary.sessionID == meta["session_id"] as? String)
        precondition(test.results.snapshot().first?.travel == status && test.run.progress.travel == status)
        precondition(summary.status == status && summary.rows == count && summary.source == "Core Location")
        return summary
    }

    static func verifyTravel(_ parent: URL) throws -> URL {
        let source = TestTravel()
        let test = try Fixture(parent, travel: source)
        source.wait()
        precondition(test.run.progress.travel == .waiting)
        source.fix(-0.1, received: 0.01)
        source.fix(0, received: 0.25)
        source.fix(0.25, received: 0.5, speedError: -1, course: 359.9)
        source.fix(0.5, received: 0.5, speed: 4, courseError: -1)
        source.fix(0.75, received: 1, speed: -1, course: 360)
        source.fix(1, received: 1, horizontal: -1)
        source.fix(1, received: 1.25)
        source.fix(0.125, received: 1.5)
        source.fix(2.25, received: 2)
        source.fix(1.25, received: 6.5)
        source.fix(1.5, received: 6.5)
        for i in 1...7 { test.send(Double(i)) }
        test.nextStopRead.access { operation in
            operation = { [clock = test.clock] in
                source.fix(7, received: 7.1)
                clock.access { $0 = 7.2 }
            }
        }
        test.run.stop()
        source.fix(7.5, received: 7.5)
        let path = try test.expect(.stopped, 7)
        let report = try travelSummary(test, path, .finished, 11)
        precondition(report.held == 4 && report.beforeStart == 1 && report.speeds == 4 && report.courses == 4)
        precondition(source.stops.snapshot() == 1)
        let content = try Data(contentsOf: path.appendingPathComponent("travel.jsonl"))
        let rows = try content.split(separator: 10).map { try JSONDecoder().decode(TravelSample.self, from: $0) }
        precondition(content.last == 10 && rows.count == 11)
        precondition(rows.map(\.sequence) == Array(1...11))
        precondition(rows.allSatisfy { $0.sessionID == report.sessionID && $0.simulated == true && $0.accessory == false })
        precondition(rows[0].estimatedNs == 0 && rows[0].receivedNs == 250_000_000)
        precondition(rows[0].speed == 0 && rows[0].speedValid && rows[0].course == 0 && rows[0].courseValid)
        precondition(!rows[1].speedValid && rows[1].courseValid && rows[2].speedValid && !rows[2].courseValid)
        precondition(rows[3...8].allSatisfy { !$0.speedValid && !$0.courseValid })
        precondition(rows[5...8].map(\.timing) == [.duplicate, .reversed, .future, .stale])
        precondition(rows[5...8].allSatisfy { $0.estimatedNs == nil })
        precondition(rows[9].estimatedNs == 1_500_000_000 && rows[10].receivedNs == 7_100_000_000)
        precondition(test.results.snapshot()[0].elapsed >= 7.1)
        try travelStops(parent)
        try travelDisk(parent)
        return path
    }

    private static func travelStops(_ parent: URL) throws {
        let events: [(TravelEvent, TravelStatus)] = [(.denied, .notAuthorized), (.reducedAccuracy, .reducedAccuracy),
                                                      (.unavailable, .unavailable), (.failure, .sensorError)]
        for (event, status) in events {
            let source = TestTravel()
            let test = try Fixture(parent, travel: source)
            source.wait()
            source.fix(0.125, received: 0.25)
            source.callback.snapshot()?(event)
            source.fix(0.5, received: 0.5)
            test.send(1)
            test.run.stop()
            try travelSummary(test, test.expect(.stopped, 1), status, 1)
            precondition(source.stops.snapshot() == 1)
        }

        for shift in [-0.251, 0.251, 0.25] {
            let source = TestTravel()
            let test = try Fixture(parent, travel: source)
            source.wait()
            source.fix(0, received: 0)
            source.fix(0.5, received: 0.5, shift: shift)
            source.fix(0.75, received: 0.75)
            test.send(1)
            test.run.interrupt()
            let shifted = abs(shift) > 0.25
            try travelSummary(test, test.expect(.interrupted, 1), shifted ? .clockChanged : .finished, shifted ? 1 : 3)
        }

        let bad = TestTravel()
        let invalid = try Fixture(parent, travel: bad)
        bad.wait()
        bad.fix(1, received: 1, speed: .nan)
        invalid.send(1)
        invalid.run.stop()
        try travelSummary(invalid, invalid.expect(.stopped, 1), .sensorError, 0)

        let deferred = TestTravel()
        let cancelled = try Fixture(parent, deferred: true, travel: deferred)
        cancelled.advance(0.125)
        cancelled.run.interrupt()
        try travelSummary(cancelled, cancelled.expect(.interrupted, 0), .notStarted, 0)
        precondition(deferred.callback.snapshot() == nil && deferred.stops.snapshot() == 0)

        let instant = TestTravel()
        let empty = try Fixture(parent, deferred: true, travel: instant)
        empty.run.interrupt()
        try travelSummary(empty, empty.expect(.error, 0, finalized: false), .notStarted, 0)
        precondition(instant.callback.snapshot() == nil && instant.stops.snapshot() == 0)

        let rejected = TestTravel()
        let idle = try Fixture(parent, travel: rejected)
        rejected.wait()
        rejected.callback.snapshot()?(.denied)
        idle.send(0.1)
        idle.run.stop()
        let idlePath = try idle.expect(.stopped, 1)
        try travelSummary(idle, idlePath, .notAuthorized, 0)
        precondition(!FileManager.default.fileExists(atPath: idlePath.appendingPathComponent("travel.jsonl").path))

        let silent = TestTravel()
        let waiting = try Fixture(parent, travel: silent)
        silent.wait()
        for i in 1...31 { waiting.send(Double(i)) }
        waiting.run.checkDeadline()
        precondition(waiting.run.progress.travel == .silent)
        silent.fix(31.25, received: 31.5)
        waiting.send(32)
        waiting.run.stop()
        try travelSummary(waiting, waiting.expect(.stopped, 32), .finished, 1)

        let calls = Box(0)
        let lowInput = TestTravel()
        let low = try Fixture(parent, storage: RecordingStorage { _ in
            calls.access { $0 += 1; return $0 == 1 ? RecordingStorage.startBytes : SensorCapture.reserveBytes - 1 }
        }, travel: lowInput)
        lowInput.wait()
        lowInput.fix(0.1, received: 0.125)
        for i in 1...5 { low.send(Double(i)) }
        low.run.checkDeadline()
        precondition(lowInput.stopped.wait(timeout: .now() + 5) == .success)
        low.send(5.1)
        low.run.stop()
        let underReserve = try travelSummary(low, low.expect(.stopped, 6), .lowStorage, 1)
        precondition(underReserve.exportStatus == .interrupted && underReserve.canExport)
    }

    private static func travelDisk(_ parent: URL) throws {
        let manager = FileManager.default
        let folder = parent.appendingPathComponent("travel-failure")
        try manager.createDirectory(at: folder, withIntermediateDirectories: false)
        let input = TestTravel()
        let failed = try Fixture(folder, travel: input)
        input.wait()
        let records = try manager.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil)
        let file = records[0].appendingPathComponent("travel.jsonl")
        try Data("existing".utf8).write(to: file)
        input.fix(0.1, received: 0.2)
        failed.send(0.2)
        failed.run.stop()
        try travelSummary(failed, failed.expect(.stopped, 1), .writeFailed, 0)
        let value = try Data(contentsOf: file)
        precondition(value == Data("existing".utf8))

        let saved = TestTravel()
        let previous = try Fixture(folder, travel: saved)
        saved.wait()
        let second = try manager.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil)
        let report = second.first { $0 != records[0] }!.appendingPathComponent("travel.json")
        try Data("existing".utf8).write(to: report)
        previous.send(0.5)
        previous.run.stop()
        try previous.expect(.stopped, 1)
        let existing = try Data(contentsOf: report)
        precondition(previous.run.progress.travel == .writeFailed && existing == Data("existing".utf8))

        let writer = try SessionWriter(parent: parent, uptime: 100, utc: Fixture.time(0).utc,
                                       requestedHz: 50, attitudeDirection: .unknown, recordTravel: true)
        let controls = DispatchQueue(label: "test.travel-control")
        let target = DispatchQueue(label: "test.travel-disk")
        let busy = TestTravel()
        let feed = TravelCapture(source: busy, writer: writer, initial: Fixture.time(0),
                                 controls: controls, target: target, limit: 2)
        target.suspend()
        controls.sync { feed.begin(at: 100) }
        for i in 1...5 { busy.fix(Double(i), received: Double(i)) }
        precondition(busy.stopped.wait(timeout: .now() + 5) == .success)
        let done = DispatchSemaphore(value: 0)
        feed.drained { done.signal() }
        target.resume()
        precondition(done.wait(timeout: .now() + 5) == .success)
        try writer.finish(.interrupted, uptime: 106, utc: Fixture.time(6).utc)
        let result = try JSONDecoder().decode(TravelSummary.self,
            from: Data(contentsOf: writer.directory.appendingPathComponent("travel.json")))
        precondition(feed.status == .overloaded && result.status == .overloaded && result.rows == 2)
        precondition(result.speeds == 2 && busy.stops.snapshot() == 1)
    }
}
