import Dispatch
import Foundation

private final class Box<Value>: @unchecked Sendable {
    private let lock = NSLock()
    private var value: Value
    init(_ initial: Value) { value = initial }
    func access<T>(_ body: (inout Value) -> T) -> T {
        lock.lock()
        defer { lock.unlock() }
        return body(&value)
    }
}

private final class SyntheticSource: MotionSource, @unchecked Sendable {
    let available: Bool
    let started = DispatchSemaphore(value: 0)
    let stops = Box(0)
    let stopped = DispatchSemaphore(value: 0)
    let rate = Box(0)
    let delivery = Box<(@Sendable (MotionFrame?) -> Void)?>(nil)

    init(available: Bool = true) { self.available = available }

    func start(hz: Int, receive: @escaping @Sendable (MotionFrame?) -> Void) {
        rate.access { $0 = hz }
        delivery.access { $0 = receive }
        started.signal()
    }

    func send(_ frame: MotionFrame?) {
        // Deliberately retain the callback after stop to simulate queued delivery.
        delivery.access { $0 }?(frame)
    }
    func stop() {
        stops.access { $0 += 1 }
        stopped.signal()
    }
}

private final class Fixture: Sendable {
    let source = SyntheticSource()
    let clock = Box(0.0)
    let results = Box<[CaptureResult]>([])
    let finished = DispatchSemaphore(value: 0)
    let target = DispatchQueue(label: "test.write-target")
    let run: MotionCapture

    static func time(_ seconds: Double) -> MotionTime {
        MotionTime(uptime: 100 + seconds, utc: Date(timeIntervalSince1970: 1_700_000_000 + seconds))
    }

    init(_ parent: URL, limit: Int = 512, storage: RecordingStorage = .device) throws {
        run = try MotionCapture(parent: parent, requestedHz: 25, source: source,
                                limit: limit, target: target, storage: storage, now: { [clock] in
            Self.time(clock.access { $0 })
        }, completion: { [results, finished] result in
            results.access { $0.append(result) }
            finished.signal()
        })
        precondition(source.started.wait(timeout: .now() + 5) == .success)
        precondition(source.rate.access { $0 } == 25)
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
    func expect(_ reason: SessionEnd, _ count: Int, finalized: Bool = true) throws -> URL {
        precondition(finished.wait(timeout: .now() + 10) == .success, "No capture completion")
        precondition(!run.progress.accepting && run.progress.pending == 0)
        run.stop()
        source.send(nil)
        let all = results.access { $0 }
        precondition(all.count == 1 && source.stops.access { $0 } == 1)
        let result = all[0]
        precondition(result.reason == reason && result.frames == count && result.finalized == finalized)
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
            precondition(!RecordingStorage { _ in value }.below(floor, at: parent))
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
        }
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

        try verifyStorage(parent)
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
        for i in 1...4800 { deadline.send(Double(i) * 1.5) }
        try deadline.expect(.timeLimit, 4799)
        print(playable.lastPathComponent)
    }
}
