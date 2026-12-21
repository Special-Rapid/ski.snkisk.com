import Dispatch
import Foundation

struct SensorReading: Sendable {
    let measured: Double
    let receipt: MotionTime
    let x, y, z: Double
}

protocol SensorSource: AnyObject, Sendable {
    func supports(_ sensor: RawSensor) -> Bool
    func startSensor(_ sensor: RawSensor, hz: Int, receive: @escaping @Sendable (SensorReading?) -> Void)
    func stopSensor(_ sensor: RawSensor)
}

enum SensorStatus: String, Codable, Sendable {
    case waiting, receiving, finished, notStarted, unsupported, silent, sensorError, overloaded, lowStorage, writeFailed
}

struct SensorSummary: Codable, Sendable {
    let schema: Int
    let sessionID: String
    let requestedHz: Int
    let status: SensorStatus
    let timing: FrameTiming
    // Legacy acceleration summaries have no channel tag.
    let sensor: RawSensor?
    let unit: String?
}

/// One independent CSV. Only the auxiliary queue accesses the file and timing counters.
private final class SensorWriter {
    private let sensor: RawSensor
    private let directory: URL
    private let id: String
    private let hz: Int
    private let start: Int64
    private let formatter = ISO8601DateFormatter()
    private var handle: FileHandle?
    private var pending = Data()
    private var first: Int64?
    private var previous: (measured: Int64, received: Int64)?
    private var checkpoint: Int64
    private var timing = FrameTiming()
    private var writeFailed = false

    init(sensor: RawSensor, writer: SessionWriter, hz: Int) {
        self.sensor = sensor
        directory = writer.directory
        id = writer.id
        self.hz = hz
        start = writer.start
        checkpoint = writer.start
        formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
    }

    private func open() throws {
        let path = directory.appendingPathComponent(sensor.rawValue + ".csv")
        let header = "session_id,stream_id,sequence,native_timestamp_ns,session_elapsed_ns,received_elapsed_ns,"
            + "received_utc,accuracy,status,values_native,native_time_s\n"
        try Data(header.utf8).write(to: path, options: .withoutOverwriting)
        handle = try FileHandle(forWritingTo: path)
        try handle?.seekToEnd()
    }

    func append(_ reading: SensorReading) -> Bool {
        guard !writeFailed else { return false }
        do {
            if handle == nil { try open() }
            let measured = try SessionWriter.nanoseconds(reading.measured)
            let received = try SessionWriter.nanoseconds(reading.receipt.uptime)
            let flag = timing.append(measured: measured, received: received, start: start,
                                     first: first, previous: previous)
            if first == nil { first = measured }
            previous = (measured, received)
            let time = formatter.string(from: reading.receipt.utc)
            let row = "\(id),\(sensor.rawValue),\(timing.frames),\(measured),\(measured - start),\(received - start),"
                + "\(time),,\(flag),\(reading.x) \(reading.y) \(reading.z),\(reading.measured)\n"
            pending.append(contentsOf: row.utf8)
            if received - checkpoint >= 1_000_000_000 || timing.frames % 128 == 0 {
                try flush()
                checkpoint = received
            }
            return true
        } catch {
            writeFailed = true
            return false
        }
    }

    private func flush() throws {
        guard !pending.isEmpty, let handle else { return }
        try handle.write(contentsOf: pending)
        pending.removeAll(keepingCapacity: true)
    }

    func finish(_ status: SensorStatus) -> SensorStatus {
        do {
            defer {
                try? handle?.close()
                handle = nil
            }
            if !writeFailed {
                try flush()
                try handle?.synchronize()
                try handle?.close()
                handle = nil
            }
            let state = writeFailed ? .writeFailed : status
            let summary = SensorSummary(schema: 1, sessionID: id, requestedHz: hz, status: state,
                                        timing: writeFailed ? FrameTiming() : timing,
                                        sensor: sensor == .accelerometer ? nil : sensor,
                                        unit: sensor == .accelerometer ? nil : sensor.unit)
            try JSONEncoder().encode(summary).write(
                to: directory.appendingPathComponent(sensor.summaryName + ".json"), options: .atomic)
            return state
        } catch {
            return .writeFailed
        }
    }
}

/// The same control queue starts and stops all Core Motion feeds. Each has
/// separate admission, delivery and disk queues, and its own silence deadline.
final class SensorCapture: @unchecked Sendable {
    let sensor: RawSensor
    static let reserveBytes: Int64 = 96 * 1024 * 1024
    private let controls: DispatchQueue
    private let disk: DispatchQueue
    private let source: SensorSource?
    private let writer: SensorWriter
    private let hz: Int
    private let limit: Int
    private let lock = NSLock()
    private var lastReceipt: Double?
    private var state = SensorStatus.waiting
    private var pending = 0
    private var received = false

    init(sensor: RawSensor, writer: SessionWriter, hz: Int, source: MotionSource, controls: DispatchQueue,
         target: DispatchQueue? = nil, limit: Int = 256) {
        self.sensor = sensor
        self.controls = controls
        self.hz = hz
        self.limit = limit
        self.source = source as? SensorSource
        self.writer = SensorWriter(sensor: sensor, writer: writer, hz: hz)
        // Like the primary writer, inherit the submitting work's priority.
        // These queues must drain during capture, even while the UI is busy.
        disk = DispatchQueue(label: "com.snkisk.ski.\(sensor.rawValue)-writer", target: target)
    }

    var status: SensorStatus {
        lock.withLock { state == .receiving && !received ? .waiting : state }
    }

    /// Called on controls. A source may deliver a callback synchronously.
    func begin(now: () -> MotionTime) {
        guard let source, source.supports(sensor) else { end(.unsupported); return }
        lock.lock()
        guard state == .waiting else { lock.unlock(); return }
        lastReceipt = now().uptime
        state = .receiving
        lock.unlock()
        source.startSensor(sensor, hz: hz) { [weak self] reading in self?.accept(reading) }
    }

    private func accept(_ reading: SensorReading?) {
        lock.lock()
        defer { lock.unlock() }
        guard state == .receiving else { return }
        guard let reading, reading.measured >= 0, reading.measured.isFinite,
              reading.receipt.uptime >= 0, reading.receipt.uptime.isFinite,
              reading.receipt.utc.timeIntervalSince1970.isFinite,
              [reading.x, reading.y, reading.z].allSatisfy({ $0.isFinite && abs($0) <= 1e12 })
        else { endLocked(.sensorError); return }
        guard let previous = lastReceipt, reading.receipt.uptime - previous < 2 else {
            endLocked(.silent)
            return
        }
        guard pending < limit else { endLocked(.overloaded); return }
        lastReceipt = max(previous, reading.receipt.uptime)
        received = true
        pending += 1
        disk.async { [self] in
            let ok = writer.append(reading)
            lock.lock()
            pending -= 1
            if !ok { endLocked(.writeFailed) }
            lock.unlock()
        }
    }

    func check(_ now: Double) {
        lock.withLock {
            if state == .receiving, let lastReceipt, now - lastReceipt >= 2 { endLocked(.silent) }
        }
    }

    /// The main admission lock is already held. The capture owner provides each
    /// selected feed once in RawSensor order. No individual feed acquires a peer
    /// or main lock. Stop delivery and flush asynchronously on the serial queues.
    static func finishRecording(_ feeds: [SensorCapture], trigger: MotionTime,
                                now: () -> MotionTime, refresh: Bool = false) -> MotionTime {
        guard refresh || !feeds.isEmpty else { return trigger }
        for feed in feeds { feed.lock.lock() }
        defer { for feed in feeds.reversed() { feed.lock.unlock() } }
        let boundary = now()
        let end = boundary.uptime >= trigger.uptime ? boundary : trigger
        for feed in feeds {
            let timedOut = feed.lastReceipt.map { end.uptime - $0 >= 2 } ?? false
            feed.endLocked(timedOut ? .silent : .finished)
        }
        return end
    }

    func end(_ reason: SensorStatus) { lock.withLock { endLocked(reason) } }

    private func endLocked(_ reason: SensorStatus) {
        guard state == .receiving || state == .waiting else { return }
        if state == .receiving, let source {
            controls.async { [sensor] in source.stopSensor(sensor) }
        }
        let empty: SensorStatus = state == .waiting ? .notStarted : .silent
        let terminal: SensorStatus = reason == .finished && !received ? empty : reason
        state = terminal
        disk.async { [self] in
            let stored = writer.finish(terminal)
            lock.withLock { state = stored }
        }
    }

    /// Called after admission has closed. Disk work already submitted on each
    /// queue can finish independently of the other files.
    func drained(_ completion: @escaping @Sendable (SensorStatus) -> Void) {
        disk.async { [self] in completion(status) }
    }
}
