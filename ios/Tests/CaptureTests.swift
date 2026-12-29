import Dispatch
import Foundation

final class Box<Value>: @unchecked Sendable {
    private let lock = NSLock()
    private var value: Value
    init(_ initial: Value) { value = initial }
    // Reading a stored callback through an inout accessor can rewrap the
    // function on every invocation in optimized builds.
    func snapshot() -> Value { lock.withLock { value } }

    func access<T>(_ body: (inout Value) -> T) -> T {
        lock.lock()
        defer { lock.unlock() }
        return body(&value)
    }
}

final class SyntheticSource: MotionSource, SensorSource, @unchecked Sendable {
    let available: Bool
    let started = DispatchSemaphore(value: 0)
    let stops = Box(0)
    let stopped = DispatchSemaphore(value: 0)
    let rate = Box(0)
    let duringStart = Box<(@Sendable () -> Void)?>(nil)
    let duringAccelerationStart = Box<(@Sendable () -> Void)?>(nil)
    let delivery = Box<(@Sendable (MotionFrame?) -> Void)?>(nil)

    func supports(_ sensor: RawSensor) -> Bool { sensor != .accelerometer || accelerationAvailable }
    let accelerationAvailable: Bool
    let accelerationStarted = DispatchSemaphore(value: 0)
    let accelerationStopped = DispatchSemaphore(value: 0)
    let accelerationRate = Box(0)
    let accelerationStops = Box(0)
    typealias Delivery = @Sendable (SensorReading?) -> Void
    let feeds = Box<[RawSensor: Delivery]>([:])
    let feedStops = Box<[RawSensor: Int]>([:])
    let sensorStarted = DispatchSemaphore(value: 0)
    let sensorStopped = DispatchSemaphore(value: 0)
    let onStart = Box<(@Sendable (RawSensor) -> Void)?>(nil)

    init(available: Bool = true, accelerationAvailable: Bool = true) {
        self.available = available
        self.accelerationAvailable = accelerationAvailable
    }

    func startSensor(_ sensor: RawSensor, hz: Int, receive: @escaping @Sendable (SensorReading?) -> Void) {
        feeds.access { $0[sensor] = receive }
        onStart.snapshot()?(sensor)
        if sensor == .accelerometer {
            accelerationRate.access { $0 = hz }
            duringAccelerationStart.snapshot()?()
            accelerationStarted.signal()
        }
        sensorStarted.signal()
    }

    func raw(_ t: Double, x: Double = 0.25, delay: Double = 0.001, sensor: RawSensor = .accelerometer) {
        feeds.snapshot()[sensor]?(SensorReading(
            measured: 100 + t, receipt: Fixture.time(t + delay), x: x, y: -0.5, z: -1))
    }

    func stopSensor(_ sensor: RawSensor) {
        feedStops.access { $0[sensor, default: 0] += 1 }
        if sensor == .accelerometer {
            accelerationStops.access { $0 += 1 }
            accelerationStopped.signal()
        }
        sensorStopped.signal()
    }

    func start(hz: Int, receive: @escaping @Sendable (MotionFrame?) -> Void) {
        rate.access { $0 = hz }
        delivery.access { $0 = receive }
        duringStart.snapshot()?()
        started.signal()
    }

    func send(_ frame: MotionFrame?) {
        // Deliberately retain the callback after stop to simulate queued delivery.
        delivery.snapshot()?(frame)
    }
    func stop() {
        stops.access { $0 += 1 }
        stopped.signal()
    }
}

final class Fixture: Sendable {
    let source: SyntheticSource
    let clock = Box(0.0)
    let nextStopRead = Box<(@Sendable () -> Void)?>(nil)
    let results = Box<[CaptureResult]>([])
    let finished = DispatchSemaphore(value: 0)
    let target = DispatchQueue(label: "test.write-target")
    let run: MotionCapture

    static func time(_ seconds: Double) -> MotionTime {
        MotionTime(uptime: 100 + seconds, utc: Date(timeIntervalSince1970: 1_700_000_000 + seconds))
    }

    init(_ parent: URL, limit: Int = 512, storage: RecordingStorage = .device,
         acceleration: Bool = false, supported: Bool = true, deferred: Bool = false,
         sensors: Set<RawSensor> = [], altimeter: AltitudeSource? = nil,
         travel: TravelSource? = nil) throws {
        source = SyntheticSource(accelerationAvailable: supported)
        run = try MotionCapture(parent: parent, requestedHz: 25, source: source,
                                limit: limit, target: target, deferStart: deferred,
                                sensors: acceleration ? [.accelerometer] : sensors, altimeter: altimeter,
                                travelSource: travel, storage: storage, now: { [clock, nextStopRead] in
            let stamp = Self.time(clock.access { $0 })
            if Thread.isMainThread {
                nextStopRead.access { operation in
                    defer { operation = nil }
                    return operation
                }?()
            }
            return stamp
        }, completion: { [results, finished] result in
            results.access { $0.append(result) }
            finished.signal()
        })
        if !deferred {
            waitForStart(extra: acceleration && supported)
            for sensor in sensors where source.supports(sensor) {
                precondition(source.sensorStarted.wait(timeout: .now() + 5) == .success)
            }
        }
    }

    func waitForStart(extra: Bool) {
        precondition(source.started.wait(timeout: .now() + 5) == .success)
        precondition(source.rate.access { $0 } == 25)
        if extra {
            precondition(source.accelerationStarted.wait(timeout: .now() + 5) == .success)
            precondition(source.accelerationRate.access { $0 } == 25)
        }
    }

    func advance(_ t: Double) { clock.access { $0 = t } }

    func send(_ t: Double, valid: Bool = true) {
        advance(t)
        let receipt = Self.time(t)
        source.send(MotionFrame(uptime: receipt.uptime - 0.002, receivedUptime: receipt.uptime,
                                receivedUTC: receipt.utc, attitude: valid ? [0, 0, 0, 1] : [],
                                rotationRate: [1, 0, 0], gravity: [0, 0, -1],
                                userAcceleration: [0, 0, 0]))
    }

    @discardableResult
    func expect(_ reason: SessionEnd, _ count: Int, finalized: Bool = true,
                file: StaticString = #fileID, line: UInt = #line) throws -> URL {
        precondition(finished.wait(timeout: .now() + 10) == .success, "No capture completion")
        precondition(!run.progress.accepting && run.progress.pending == 0)
        run.stop()
        source.send(nil)
        let all = results.access { $0 }
        precondition(all.count == 1 && source.stops.access { $0 } == 1)
        let result = all[0]
        precondition(result.reason == reason && result.frames == count && result.finalized == finalized,
                     "Expected \(reason) with \(count) frames, got \(result.reason) with \(result.frames) frames",
                     file: file, line: line)
        let marker = result.directory.appendingPathComponent("end.json")
        precondition(FileManager.default.fileExists(atPath: marker.path) == finalized)
        if finalized {
            let json = try JSONSerialization.jsonObject(with: Data(contentsOf: marker)) as! [String: Any]
            let low = reason == .lowStorage
            precondition(json["reason"] as? String == (low ? "interrupted" : reason.rawValue))
            precondition(json["stop_detail"] as? String == (low ? "low_storage" : nil))
            precondition(json["samples"] as? Int == count * 4)
            for name in ["attitude", "rotation-rate", "gravity", "linear-acceleration"] {
                let url = result.directory.appendingPathComponent(name + ".csv")
                let csv = try String(contentsOf: url, encoding: .utf8)
                precondition(csv.split(separator: "\n").count == count + 1)
            }
        }
        return result.directory
    }
}

@main
struct CaptureTests {
    private static func verifyMarkers(_ parent: URL) throws {
        let folder = parent.appendingPathComponent("marker-fixtures", isDirectory: true)
        let fm = FileManager.default
        try fm.createDirectory(at: folder, withIntermediateDirectories: false)
        let test = try Fixture(folder, deferred: true)
        precondition(!test.run.mark())
        test.run.begin()
        test.waitForStart(extra: false)
        precondition(!test.run.mark())
        test.send(0.1)
        test.target.suspend()
        test.advance(0.125)
        precondition(test.run.mark() && !test.run.mark())
        test.send(0.25)
        precondition(test.run.progress.markers.pending)
        test.run.stop()
        precondition(!test.run.mark())
        test.target.resume()
        let path = try test.expect(.stopped, 2)
        let id = String(path.lastPathComponent.dropFirst("ski-session-".count))
        let file = path.appendingPathComponent(SessionMarkers.filename)
        let initial = try Data(contentsOf: file)
        precondition(test.run.progress.markers == MarkerProgress(count: 1, latestNs: 125_000_000))
        precondition(SessionMarkers.load(in: path, id: id, duration: 125_000_000) == [125_000_000])
        precondition(SessionMarkers.load(in: path, id: id, duration: 124_999_999) == nil)
        for values in [[], ["01"], ["-1"], ["1", "1"], ["2", "1"], ["1.5"], ["7200000000000"],
                       (0...128).map { String($0) }] {
            try JSONSerialization.data(withJSONObject: ["schema": 1, "session_id": id, "elapsed_ns": values])
                .write(to: file)
            precondition(SessionMarkers.load(in: path, id: id, duration: SessionMarkers.limitNs) == nil)
        }
        try initial.write(to: file)

        let retry = try Fixture(folder)
        retry.send(0.1)
        precondition(retry.run.mark())
        let dirs = try fm.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil)
        let other = dirs.first { $0.lastPathComponent != path.lastPathComponent }!
        let otherFile = other.appendingPathComponent(SessionMarkers.filename)
        // Wait for the private marker queue even when it has not reached its target yet.
        func flush() {
            for _ in 0..<5000 {
                if !retry.run.progress.markers.pending { break }
                Thread.sleep(forTimeInterval: 0.001)
            }
            precondition(!retry.run.progress.markers.pending)
        }
        flush()
        precondition(retry.run.progress.markers.count == 1 && !retry.run.mark())
        retry.advance(0.399_999_999)
        precondition(!retry.run.progress.canMark && !retry.run.mark())
        let saved = try Data(contentsOf: otherFile)
        try initial.write(to: otherFile)
        retry.send(0.4)
        precondition(retry.run.progress.canMark && retry.run.mark())
        flush()
        let untouched = try Data(contentsOf: otherFile)
        precondition(retry.run.progress.markers.failed && untouched == initial)
        try saved.write(to: otherFile)
        for index in 2...128 {
            retry.send(Double(index) * 0.3)
            precondition(retry.run.mark())
            flush()
        }
        retry.send(38.7)
        precondition(!retry.run.mark() && retry.run.progress.markers.count == 128)
        retry.run.stop()
        let full = try retry.expect(.stopped, 130)
        let fullId = String(full.lastPathComponent.dropFirst("ski-session-".count))
        precondition(SessionMarkers.load(in: full, id: fullId, duration: 38_700_000_000)?.last == 38_400_000_000)

        let quiet = try Fixture(folder)
        quiet.send(0.25)
        quiet.advance(2.25)
        precondition(!quiet.run.mark())
        quiet.run.stop()
        try quiet.expect(.error, 1)
    }

    private static func verifyDevice(_ parent: URL) throws {
        let steady = DeviceReading(percent: 77, battery: .unplugged, heat: .nominal, lowPower: false)
        let hot = DeviceReading(percent: 71, battery: .charging, heat: .serious, lowPower: true)
        let missing = DeviceReading(percent: nil, battery: .unknown, heat: .unknown, lowPower: false)
        var capacity = DeviceSpace()
        for value: Int64? in [nil, -1, 3145728, 5242880, 4500000, nil] { capacity.update(value) }
        precondition(capacity.valid && capacity.missed && capacity.minimumMib == 3 && capacity.latestMib == nil)
        let test = try Fixture(parent, storage: RecordingStorage { _ in nil }, deferred: true)
        test.run.observe(steady)
        precondition(test.run.progress.device == nil)
        test.run.begin()
        test.waitForStart(extra: false)
        test.run.observe(steady)
        for second in 1...62 {
            test.send(Double(second))
            test.run.observe(second == 61 ? hot : steady)
        }
        precondition(test.run.progress.device?.observations == 4)
        test.advance(62.1)
        test.run.observe(missing)
        test.advance(62.2)
        test.run.observe(steady)
        test.advance(62.3)
        test.run.observe(steady, final: true)
        test.run.stop()
        test.advance(63)
        test.run.observe(hot)
        let directory = try test.expect(.stopped, 62)
        struct End: Decodable { let device: DeviceSummary }
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let status = try decoder.decode(End.self, from: Data(contentsOf: directory.appendingPathComponent("end.json"))).device
        let id = String(directory.lastPathComponent.dropFirst("ski-session-".count))
        precondition(status.valid(session: id, elapsed: 62_300_000_000) && status == test.run.progress.device)
        precondition(status.first == steady && status.last == steady && status.observations == 7)
        precondition(status.maxGapNs == 60_000_000_000 && status.minimumPercent == 71 && status.usedLowPower)
        precondition(status.pluggedIn && status.peak == .serious && status.missing && status.space.missed)
        precondition(!status.valid(session: id, elapsed: 62_300_000_001) && !status.valid(session: "", elapsed: status.elapsedNs))
        precondition(status.finished(elapsed: 1) == nil)
        // Simulate two hours of polling with a missed minute and an automatic stop.
        var long = DeviceSummary(session: id, reading: steady, offset: 0, space: capacity)
        for second in 1..<7200 where !(120..<180).contains(second) {
            long.observe(steady, offset: Int64(second) * 1_000_000_000, final: false)
        }
        let timed = long.finished(elapsed: 7_200_000_000_000)!
        precondition(timed.valid(session: id, elapsed: 7_200_000_000_000))
        precondition(timed.maxGapNs == 120_000_000_000 && timed.lastNs == 7_140_000_000_000 && timed.observations == 119)
        let timeout = try Fixture(parent)
        timeout.run.observe(missing)
        timeout.advance(2.5)
        timeout.run.checkDeadline()
        let stopped = try timeout.expect(.error, 0)
        let end = try decoder.decode(End.self, from: Data(contentsOf: stopped.appendingPathComponent("end.json")))
        precondition(end.device.maxGapNs == 2_500_000_000 && end.device.observations == 1)
    }

    private static func verifyStorage(_ parent: URL) throws {
        let start = RecordingStorage.startBytes
        let floor = RecordingStorage.recordingBytes
        let manager = FileManager.default
        let before = try manager.contentsOfDirectory(atPath: parent.path)
        let unavailable = SyntheticSource()
        do {
            _ = try MotionCapture(parent: parent, requestedHz: 50, source: unavailable,
                                  storage: RecordingStorage { path in
                precondition(path == parent)
                return start - 1
            }) { _ in preconditionFailure("A blocked start cannot complete") }
            preconditionFailure("Started with insufficient space")
        } catch CaptureError.lowStorage {}
        let after = try manager.contentsOfDirectory(atPath: parent.path)
        precondition(Set(after) == Set(before) && unavailable.rate.access { $0 } == 0)
        for value: Int64? in [nil, -1, floor, floor + 1] {
            let available = try RecordingStorage { _ in value }.checkedCapacity(floor, at: parent)
            precondition(available == value.flatMap { $0 < 0 ? nil : $0 })
        }
        let unknown = try Fixture(parent, storage: RecordingStorage { _ in nil })
        unknown.send(0.05)
        unknown.run.stop()
        try unknown.expect(.stopped, 1)

        // Hold an in-flight query while frames, stop and the watchdog compete.
        for action in ["storage", "manual", "silence", "failedWrite"] {
            let calls = Box(0)
            let querying = DispatchSemaphore(value: 0)
            let resume = DispatchSemaphore(value: 0)
            let storage = RecordingStorage { url in
                precondition(url == parent)
                let count = calls.access { $0 += 1; return $0 }
                if count == 1 { return start }
                querying.signal()
                precondition(resume.wait(timeout: .now() + 8) == .success)
                return floor - 1
            }
            let fixture = try Fixture(parent, storage: storage)
            fixture.run.observe(DeviceReading(percent: 49, battery: .unplugged, heat: .fair, lowPower: false))
            fixture.target.suspend()
            for second in 1...4 {
                fixture.send(Double(second))
                fixture.run.checkDeadline()
            }
            precondition(calls.access { $0 } == 1)
            fixture.send(5)
            fixture.run.checkDeadline()
            precondition(querying.wait(timeout: .now() + 5) == .success)
            fixture.run.checkDeadline()
            fixture.send(5.1, valid: action != "failedWrite")
            precondition(fixture.run.progress.pending == 6)
            if action == "manual" { fixture.run.stop() }
            if action == "silence" {
                fixture.advance(7.2)
                fixture.run.checkDeadline()
            }
            let waiting = action == "manual" || action == "silence"
            if !waiting { resume.signal() }
            precondition(fixture.source.stopped.wait(timeout: .now() + 5) == .success)
            precondition(!fixture.run.progress.accepting && calls.access { $0 } == 2)
            fixture.send(7.3)
            fixture.target.resume()
            switch action {
            case "manual": try fixture.expect(.stopped, 6)
            case "silence": try fixture.expect(.error, 6)
            case "failedWrite": try fixture.expect(.error, 5, finalized: false)
            default: try fixture.expect(.lowStorage, 6)
            }
            if waiting { resume.signal() }
            let minimum = fixture.run.progress.device?.space.minimumMib
            precondition(minimum == (waiting ? 128 : 63))
        }
    }

    private static func verifyDeliveryClocks(_ parent: URL) throws {
        let late = try Fixture(parent, acceleration: true, deferred: true)
        late.advance(3)
        late.run.checkDeadline()
        precondition(late.run.progress.accepting && late.run.progress.elapsed == 3)
        late.run.begin()
        late.waitForStart(extra: true)
        late.advance(4.999)
        late.run.checkDeadline()
        precondition(late.run.progress.accepting && late.run.progress.acceleration == .waiting)
        late.send(4.999)
        late.source.raw(4.999, delay: 0)
        late.advance(5.1)
        late.run.stop()
        _ = try late.expect(.stopped, 1)
        let result = late.results.access { $0[0] }
        precondition(result.acceleration == .finished && abs(result.elapsed - 5.1) < 0.000001)

        let missing = try Fixture(parent, deferred: true)
        missing.advance(3)
        missing.run.begin()
        missing.waitForStart(extra: false)
        missing.advance(5)
        missing.run.checkDeadline()
        try missing.expect(.error, 0)

        // Processed delivery can start synchronously and delay the independent request.
        for wait in [1.999, 2.0] {
            let staggered = try Fixture(parent, acceleration: true, deferred: true)
            staggered.advance(3)
            staggered.source.duringStart.access { action in
                action = { [weak staggered] in staggered?.send(4) }
            }
            staggered.run.begin()
            staggered.waitForStart(extra: true)
            staggered.send(5.5)
            staggered.advance(4 + wait)
            staggered.run.checkDeadline()
            precondition(staggered.run.progress.acceleration == (wait < 2 ? .waiting : .silent))
            staggered.source.raw(4 + wait, delay: 0)
            staggered.advance(6.1)
            staggered.run.stop()
            try staggered.expect(.stopped, 2)
            precondition(staggered.results.access { $0[0].acceleration } == (wait < 2 ? .finished : .silent))
        }

        let synchronous = try Fixture(parent, acceleration: true, deferred: true)
        synchronous.advance(3)
        synchronous.source.duringAccelerationStart.access { action in
            action = { [weak synchronous] in synchronous?.source.raw(3.5, delay: 0) }
        }
        synchronous.run.begin()
        synchronous.waitForStart(extra: true)
        synchronous.send(4.5)
        synchronous.advance(5.25)
        synchronous.run.checkDeadline()
        precondition(synchronous.run.progress.acceleration == .receiving)
        synchronous.run.stop()
        try synchronous.expect(.stopped, 1)
        precondition(synchronous.results.access { $0[0].acceleration } == .finished)

        let cancelled = try Fixture(parent, acceleration: true, deferred: true)
        cancelled.advance(3)
        cancelled.run.interrupt()
        cancelled.run.begin()
        try cancelled.expect(.interrupted, 0)
        precondition(cancelled.source.rate.access { $0 } == 0 && cancelled.source.accelerationRate.access { $0 } == 0)
        precondition(cancelled.results.access { $0[0].acceleration } == .notStarted)
        precondition(cancelled.source.accelerationStops.access { $0 } == 0)
    }

    private static func verifyAcceleration(_ parent: URL) throws -> URL {
        let manager = FileManager.default
        func check(_ test: Fixture, _ status: SensorStatus, _ frames: Int, _ extra: Int,
                   reason: SessionEnd = .stopped) throws -> URL {
            test.run.stop()
            test.source.raw(7)
            let path = try test.expect(reason, frames)
            let result = test.results.access { $0[0] }
            precondition(result.acceleration == status && test.run.progress.acceleration == status)
            precondition(test.source.accelerationStops.access { $0 } == (status == .unsupported ? 0 : 1))
            let meta = try JSONSerialization.jsonObject(
                with: Data(contentsOf: path.appendingPathComponent("metadata.json"))) as! [String: Any]
            precondition(meta["record_acceleration"] as? Bool == true)
            let summary = try JSONDecoder().decode(SensorSummary.self,
                from: Data(contentsOf: path.appendingPathComponent("acceleration.json")))
            precondition(summary.schema == 1 && summary.sessionID == meta["session_id"] as? String)
            precondition(summary.status == status && summary.timing.frames == extra && summary.requestedHz == 25)
            return path
        }

        let normal = try Fixture(parent, acceleration: true)
        precondition(normal.run.progress.acceleration == .waiting)
        normal.source.raw(0.01)
        precondition(normal.run.progress.acceleration == .receiving)
        normal.source.raw(0.03)
        normal.send(0.042)
        normal.source.raw(0.05)
        normal.send(0.082)
        let saved = try check(normal, .finished, 2, 3)
        normal.source.raw(0.10)
        let rows = try String(contentsOf: saved.appendingPathComponent("accelerometer.csv"), encoding: .utf8)
            .split(separator: "\n").dropFirst().map { $0.split(separator: ",", omittingEmptySubsequences: false) }
        precondition(rows.count == 3 && rows.allSatisfy { $0.count == 11 })
        precondition(rows.map { $0[2] } == ["1", "2", "3"])
        precondition(rows.map { $0[4] } == ["10000000", "30000000", "50000000"])
        precondition(rows.map { $0[5] } == ["11000000", "31000000", "51000000"])
        precondition(rows[0][9] == "0.25 -0.5 -1.0")

        // Reproduce a receipt between the initial stop request and the closing
        // of the second feed. The final end must cover every accepted receipt.
        let race = try Fixture(parent, acceleration: true)
        race.send(0.05)
        race.source.raw(0.04)
        race.nextStopRead.access { task in
            task = { [source = race.source, clock = race.clock] in
                source.raw(0.06)
                clock.access { $0 = 0.062 }
            }
        }
        let racePath = try check(race, .finished, 1, 2)
        let marker = try JSONSerialization.jsonObject(
            with: Data(contentsOf: racePath.appendingPathComponent("end.json"))) as! [String: Any]
        precondition(marker["elapsed_ns"] as? String == "62000000")
        let last = try String(contentsOf: racePath.appendingPathComponent("accelerometer.csv"), encoding: .utf8)
            .split(separator: "\n").last!.split(separator: ",", omittingEmptySubsequences: false)
        precondition(last[5] == "61000000")

        let unavailable = try Fixture(parent, acceleration: true, supported: false)
        unavailable.send(0.05)
        _ = try check(unavailable, .unsupported, 1, 0)
        for mode in ["invalid", "error", "gap", "silent", "interrupt", "warning", "failed"] {
            let test = try Fixture(parent, acceleration: true)
            if mode == "failed" {
                let path = try manager.contentsOfDirectory(at: parent, includingPropertiesForKeys: nil)
                    .filter { $0.lastPathComponent.hasPrefix("ski-session-")
                        && !manager.fileExists(atPath: $0.appendingPathComponent("end.json").path) }
                precondition(path.count == 1)
                try manager.createDirectory(at: path[0].appendingPathComponent("accelerometer.csv"),
                                            withIntermediateDirectories: false)
            }
            if mode != "silent" { test.source.raw(0.02) }
            test.send(0.03)
            switch mode {
            case "invalid": test.source.raw(0.04, x: .nan)
            case "error": test.source.feeds.snapshot()[.accelerometer]?(nil)
            case "gap": test.source.raw(2.1)
            case "warning": test.source.raw(0.02)
            case "interrupt": test.run.interrupt()
            default: break
            }
            test.send(1)
            test.send(2)
            test.run.checkDeadline()
            if mode == "interrupt" {
                _ = try check(test, .finished, 1, 1, reason: .interrupted)
            } else if mode == "warning" {
                let path = try check(test, .finished, 3, 2)
                let summary = try JSONDecoder().decode(SensorSummary.self,
                    from: Data(contentsOf: path.appendingPathComponent("acceleration.json")))
                precondition(summary.timing.duplicates == 1)
            } else if mode == "failed" {
                _ = try check(test, .writeFailed, 3, 0)
            } else {
                let expected: SensorStatus = mode == "gap" || mode == "silent" ? .silent : .sensorError
                _ = try check(test, expected, 3, mode == "silent" ? 0 : 1)
            }
        }

        let calls = Box(0)
        let low = try Fixture(parent, storage: RecordingStorage { _ in
            calls.access { $0 += 1; return $0 == 1 ? RecordingStorage.startBytes : SensorCapture.reserveBytes - 1 }
        }, acceleration: true)
        for second in 1...5 {
            low.source.raw(Double(second) - 0.01)
            low.send(Double(second))
        }
        low.run.checkDeadline()
        precondition(low.source.accelerationStopped.wait(timeout: .now() + 5) == .success)
        precondition(low.run.progress.accepting)
        low.send(5.5)
        _ = try check(low, .lowStorage, 6, 5)

        let target = DispatchQueue(label: "test.auxiliary-suspended")
        let controls = DispatchQueue(label: "test.auxiliary-controls")
        let writer = try SessionWriter(parent: parent, uptime: 100, utc: Fixture.time(0).utc,
                                       requestedHz: 50, attitudeDirection: .unknown, sensors: [.accelerometer])
        let source = SyntheticSource()
        let aux = SensorCapture(sensor: .accelerometer, writer: writer, hz: 50, source: source, controls: controls, target: target, limit: 2)
        target.suspend()
        controls.sync { aux.begin(now: { Fixture.time(0) }) }
        for t in 1...20 { source.raw(Double(t) / 50) }
        precondition(source.accelerationStopped.wait(timeout: .now() + 5) == .success)
        precondition(aux.status == .overloaded)
        aux.end(.finished)
        let done = DispatchSemaphore(value: 0)
        aux.drained { status in
            precondition(status == .overloaded)
            done.signal()
        }
        try writer.finish(.interrupted, uptime: 101, utc: Fixture.time(1).utc)
        target.resume()
        precondition(done.wait(timeout: .now() + 5) == .success)
        let summary = try JSONDecoder().decode(SensorSummary.self,
            from: Data(contentsOf: writer.directory.appendingPathComponent("acceleration.json")))
        precondition(summary.timing.frames == 2 && summary.status == .overloaded)
        precondition(source.accelerationStops.access { $0 } == 1)
        return saved
    }

    static func main() throws {
        let parent = URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: true)
        do {
            _ = try MotionCapture(parent: parent, requestedHz: 50,
                                  source: SyntheticSource(available: false)) { _ in }
            preconditionFailure("Unavailable source started")
        } catch CaptureError.unavailable {}
        do {
            _ = try MotionCapture(parent: parent, requestedHz: 17, source: SyntheticSource()) { _ in }
            preconditionFailure("Invalid request started")
        } catch RecordingError.invalidRate {}

        let extra = parent.appendingPathComponent("acceleration-tests", isDirectory: true)
        try FileManager.default.createDirectory(at: extra, withIntermediateDirectories: false)
        let acceleration = try verifyAcceleration(extra)
        let sensors = try verifySensors(parent)
        let altitude = try verifyAltitude(parent)
        let travel = try verifyTravel(parent)
        try verifyDeliveryClocks(parent)
        try verifyStorage(parent)
        try verifyDevice(parent)
        try verifyMarkers(parent)
        let clean = try Fixture(parent)
        clean.target.suspend()
        clean.send(0.042)
        clean.send(0.082)
        precondition(clean.run.progress.accepted == 2 && clean.run.progress.pending == 2)
        clean.advance(0.1)
        clean.run.stop()
        clean.run.interrupt()
        clean.send(0.2)
        precondition(clean.source.stopped.wait(timeout: .now() + 5) == .success)
        precondition(clean.run.progress.pending == 2)
        clean.target.resume()
        let playable = try clean.expect(.stopped, 2)
        precondition(clean.source.accelerationRate.access { $0 } == 0 && clean.run.progress.acceleration == nil)
        precondition(clean.run.progress.altitude == nil && clean.run.progress.travel == nil)
        for name in ["accelerometer.csv", "acceleration.json", "altimeter.csv", "altimeter.json", "travel.json", "travel.jsonl"] {
            precondition(!FileManager.default.fileExists(atPath: playable.appendingPathComponent(name).path))
        }

        let newer = try Fixture(parent)
        clean.send(0.3)
        newer.send(0.04)
        newer.advance(0.06)
        newer.run.interrupt()
        newer.run.stop()
        try newer.expect(.interrupted, 1)

        let overload = try Fixture(parent, limit: 2)
        overload.target.suspend()
        for i in 1...20 { overload.send(Double(i) / 25) }
        precondition(overload.run.progress.pending == 2 && !overload.run.progress.accepting)
        overload.target.resume()
        try overload.expect(.overloaded, 2)

        let missing = try Fixture(parent)
        missing.advance(2)
        missing.run.checkDeadline()
        try missing.expect(.error, 0)

        let gap = try Fixture(parent)
        gap.send(0.04)
        gap.send(2.05)
        try gap.expect(.error, 1)

        let error = try Fixture(parent)
        error.advance(0.01)
        error.source.send(nil)
        try error.expect(.error, 0)

        let empty = try Fixture(parent)
        empty.advance(0.1)
        empty.run.stop()
        try empty.expect(.error, 0)

        let invalid = try Fixture(parent)
        invalid.target.suspend()
        invalid.send(0.04)
        invalid.send(0.08, valid: false)
        invalid.run.stop()
        invalid.target.resume()
        try invalid.expect(.error, 1, finalized: false)

        let deadline = try Fixture(parent, limit: 5000)
        for i in 1...4799 { deadline.send(Double(i) * 1.5) }
        deadline.advance(7199.999)
        precondition(deadline.run.mark())
        deadline.advance(7200)
        precondition(!deadline.run.mark())
        deadline.run.checkDeadline()
        try deadline.expect(.timeLimit, 4799)
        precondition(deadline.run.progress.markers.latestNs == 7_199_999_000_000)
        print(playable.lastPathComponent)
        print(extra.lastPathComponent + "/" + acceleration.lastPathComponent)
        print(sensors.lastPathComponent)
        print(altitude.lastPathComponent)
        print(travel.lastPathComponent)
    }
}
