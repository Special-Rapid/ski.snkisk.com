import Dispatch
import Foundation

/// Each selection creates one reference, the first event returned by CMAltimeter.
struct AltitudeReading: Sendable {
    let measured: Double
    let receipt: MotionTime
    let relativeMeters: Double
    let kilopascals: Double
}

enum AltitudeAccess: Sendable { case authorized, unavailable, undecided, denied, restricted }

protocol AltitudeSource: AnyObject, Sendable {
    var altitudeAccess: AltitudeAccess { get }
    func startAltitude(_ receive: @escaping @Sendable (AltitudeReading?) -> Void)
    func stopAltitude()
}

/// Start a permission-only query. The caller must stop it before starting capture.
protocol AltitudePermissionSource: AltitudeSource {
    func requestAltitudeAccess(_ reply: @escaping @Sendable () -> Void)
}

enum AltitudeStatus: String, Codable, Sendable {
    case waiting, receiving, finished, notStarted, unsupported, notAuthorized
    case silent, sensorError, overloaded, lowStorage, writeFailed
}

struct AltitudeSummary: Codable, Sendable {
    let schema: Int
    let sessionID: String
    let sensor: String
    let units: [String]
    let reference: String
    let status: AltitudeStatus
    let timing: FrameTiming
    let referenceElapsedNs: Int64?
    let firstRelativeMeters: Double?
}

/// The serial writer owns both native values. An incomplete pair is never a row.
private final class AltitudeWriter {
    private let directory: URL
    private let id: String
    private let start: Int64
    private let formatter = ISO8601DateFormatter()
    private var file: FileHandle?
    private var previous: (measured: Int64, received: Int64)?
    private var first: Int64?
    private var firstMeters: Double?
    private var timing = FrameTiming()
    private var failed = false
    private var checkpoint: Int64

    init(_ writer: SessionWriter) {
        directory = writer.directory
        id = writer.id
        start = writer.start
        checkpoint = writer.start
        formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
    }

    func append(_ value: AltitudeReading) -> Bool {
        guard !failed else { return false }
        do {
            let measured = try SessionWriter.nanoseconds(value.measured)
            let received = try SessionWriter.nanoseconds(value.receipt.uptime)
            if file == nil {
                let path = directory.appendingPathComponent("altimeter.csv")
                let header = "session_id,stream_id,sequence,native_timestamp_ns,session_elapsed_ns,received_elapsed_ns,"
                    + "received_utc,accuracy,status,values_native,native_time_s\n"
                try Data(header.utf8).write(to: path, options: .withoutOverwriting)
                file = try FileHandle(forWritingTo: path)
                try file?.seekToEnd()
            }
            let flag = timing.append(measured: measured, received: received, start: start,
                                     first: first, previous: previous, cadence: .altimeter)
            if first == nil {
                first = measured
                firstMeters = value.relativeMeters
            }
            previous = (measured, received)
            let utc = formatter.string(from: value.receipt.utc)
            let line = "\(id),altimeter,\(timing.frames),\(measured),\(measured - start),\(received - start),"
                + "\(utc),,\(flag),\(value.relativeMeters) \(value.kilopascals),\(value.measured)\n"
            try file?.write(contentsOf: Data(line.utf8))
            if received - checkpoint >= 5_000_000_000 || timing.frames % 128 == 0 {
                try file?.synchronize()
                checkpoint = received
            }
            return true
        } catch {
            failed = true
            return false
        }
    }

    func finish(_ state: AltitudeStatus) -> AltitudeStatus {
        defer { try? file?.close() }
        do {
            if !failed {
                try file?.synchronize()
                try file?.close()
                file = nil
            }
            let summary = AltitudeSummary(schema: 1, sessionID: id, sensor: "altimeter", units: ["m", "kPa"],
                                          reference: "first_event", status: failed ? .writeFailed : state,
                                          timing: failed ? FrameTiming() : timing,
                                          referenceElapsedNs: failed ? nil : first.map { $0 - start },
                                          firstRelativeMeters: failed ? nil : firstMeters)
            try JSONEncoder().encode(summary).write(
                to: directory.appendingPathComponent("altimeter.json"), options: .atomic)
            return summary.status
        } catch {
            return .writeFailed
        }
    }
}

/// The altimeter has no configurable sampling frequency. Give it a separate
/// silence deadline and queue so a slow callback cannot stop motion capture.
final class AltitudeCapture: @unchecked Sendable {
    private static let silence: Double = 15
    private let source: AltitudeSource
    private let writer: AltitudeWriter
    private let controls: DispatchQueue
    private let disk: DispatchQueue
    private let limit: Int
    private let lock = NSLock()
    private var state = AltitudeStatus.waiting
    private var lastReceipt: Double?
    private var received = false
    private var pending = 0

    init(source: AltitudeSource, writer: SessionWriter, controls: DispatchQueue,
         target: DispatchQueue? = nil, limit: Int = 64) {
        self.source = source
        self.writer = AltitudeWriter(writer)
        self.controls = controls
        disk = DispatchQueue(label: "com.snkisk.ski.altimeter-writer", target: target)
        self.limit = limit
    }

    var status: AltitudeStatus {
        lock.withLock { state == .receiving && !received ? .waiting : state }
    }

    func begin(now: () -> MotionTime) {
        switch source.altitudeAccess {
        case .unavailable: end(.unsupported); return
        case .denied, .restricted, .undecided: end(.notAuthorized); return
        case .authorized: break
        }
        lock.lock()
        guard state == .waiting else { lock.unlock(); return }
        lastReceipt = now().uptime
        state = .receiving
        lock.unlock()
        source.startAltitude { [weak self] value in self?.accept(value) }
    }

    private func accept(_ value: AltitudeReading?) {
        lock.lock()
        defer { lock.unlock() }
        guard state == .receiving else { return }
        guard let value, (try? SessionWriter.nanoseconds(value.measured)) != nil,
              (try? SessionWriter.nanoseconds(value.receipt.uptime)) != nil,
              value.receipt.utc.timeIntervalSince1970.isFinite, abs(value.relativeMeters) <= 1e12,
              value.kilopascals > 0, value.kilopascals <= 1e12 else {
            endLocked(.sensorError)
            return
        }
        guard let previous = lastReceipt, value.receipt.uptime - previous < Self.silence else {
            endLocked(.silent)
            return
        }
        guard pending < limit else { endLocked(.overloaded); return }
        lastReceipt = max(previous, value.receipt.uptime)
        pending += 1
        received = true
        disk.async { [self] in
            let ok = writer.append(value)
            lock.withLock {
                pending -= 1
                if !ok { endLocked(.writeFailed) }
            }
        }
    }

    func check(_ now: Double) {
        lock.withLock {
            if let lastReceipt, now - lastReceipt >= Self.silence { endLocked(.silent) }
        }
    }

    /// Called under the main admission lock. Close the other inputs while this
    /// lock is held so their final timestamp covers every admitted pair.
    func finishRecording(_ closeInputs: () -> MotionTime) -> MotionTime {
        lock.withLock {
            let stamp = closeInputs()
            let expired = lastReceipt.map { stamp.uptime - $0 >= Self.silence } ?? false
            endLocked(expired ? .silent : .finished)
            return stamp
        }
    }

    func end(_ reason: AltitudeStatus) { lock.withLock { endLocked(reason) } }

    private func endLocked(_ reason: AltitudeStatus) {
        guard state == .waiting || state == .receiving else { return }
        if state == .receiving { controls.async { [source] in source.stopAltitude() } }
        let empty: AltitudeStatus = state == .waiting ? .notStarted : .silent
        let terminal = reason == .finished && !received ? empty : reason
        state = terminal
        disk.async { [self] in
            let stored = writer.finish(terminal)
            lock.withLock { state = stored }
        }
    }

    func drained(_ completion: @escaping @Sendable () -> Void) {
        disk.async(execute: completion)
    }
}
