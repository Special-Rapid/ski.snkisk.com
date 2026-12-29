import Dispatch
import Foundation
#if canImport(SkiMotionArchive)
import SkiMotionArchive
#endif

struct MotionTime: Sendable {
    let uptime: Double
    let utc: Date
    static func now() -> Self {
        Self(uptime: ProcessInfo.processInfo.systemUptime, utc: Date())
    }
}

/// The source stamps receipt at callback entry, before waiting for disk.
protocol MotionSource: AnyObject, Sendable {
    var available: Bool { get }
    func start(hz: Int, receive: @escaping @Sendable (MotionFrame?) -> Void)
    func stop()
}

enum CaptureError: Error { case unavailable, lowStorage, preparation, storeInUse }

struct RecordingStorage: Sendable {
    let available: @Sendable (URL) -> Int64?
    static let startBytes: Int64 = 128 * 1024 * 1024
    static let recordingBytes: Int64 = 64 * 1024 * 1024

    static let device = Self { directory in
        #if canImport(Darwin)
        // A URL can cache resource values. Ask the recording volume afresh.
        let path = URL(fileURLWithPath: directory.path, isDirectory: true)
        let values = try? path.resourceValues(forKeys: [.volumeAvailableCapacityForImportantUsageKey])
        return values?.volumeAvailableCapacityForImportantUsage
        #else
        return nil
        #endif
    }

    func checkedCapacity(_ threshold: Int64, at directory: URL) throws -> Int64? {
        guard let bytes = available(directory), bytes >= 0 else { return nil }
        guard bytes >= threshold else { throw CaptureError.lowStorage }
        return bytes
    }
}

struct CaptureProgress: Sendable {
    let accepted: Int
    let travel: TravelStatus?
    let pending: Int
    let elapsed: Double
    let accepting: Bool
    let device: DeviceSummary?
    let markers: MarkerProgress
    let sensors: [RawSensor: SensorStatus]
    let altitude: AltitudeStatus?
    var acceleration: SensorStatus? { sensors[.accelerometer] }
    var canMark: Bool {
        guard accepting, accepted > 0, let offset = try? SessionWriter.nanoseconds(elapsed) else { return false }
        return markers.acceptsTap(at: offset)
    }
}

struct CaptureResult: Sendable {
    let directory: URL
    let reason: SessionEnd
    let frames: Int
    let elapsed: Double
    let timingWarnings: Int
    let travel: TravelStatus?
    let finalized: Bool
    let markers: MarkerProgress
    let sensors: [RawSensor: SensorStatus]
    let altitude: AltitudeStatus?
    var acceleration: SensorStatus? { sensors[.accelerometer] }
}

/// One capture owns one source. Call the initializer off the UI thread.
/// Admission and ordered submission share a lock. Only the serial queue touches
/// the writer after construction, including finalization after all accepted frames.
final class MotionCapture: @unchecked Sendable {
    private let source: MotionSource
    private let writer: SessionWriter
    private let feeds: [SensorCapture]
    private let altitude: AltitudeCapture?
    private let travel: TravelCapture?
    private var statuses: [RawSensor: SensorStatus] {
        Dictionary(uniqueKeysWithValues: feeds.map { ($0.sensor, $0.status) })
    }
    private let storage: RecordingStorage
    private let parent: URL
    private var nextStorageCheck: Double
    private var checkingStorage = false
    private var space = DeviceSpace()
    private var device: DeviceSummary?
    private let markerQueue: DispatchQueue
    private var markers = MarkerProgress()
    private let controls = DispatchQueue(label: "com.snkisk.ski.motion-control")
    private let queue: DispatchQueue
    private let requestedHz: Int
    private let limit: Int
    private let start: Double
    private let now: @Sendable () -> MotionTime
    private let completion: @Sendable (CaptureResult) -> Void
    private let timer: DispatchSourceTimer
    private let lock = NSLock()
    private var accepting = true
    private var started = false
    private var pending = 0
    private var accepted = 0
    // Preparation can take longer than the first-delivery timeout.
    private var lastReceipt: Double?
    private var writeFailed = false // writer queue only

    init(parent: URL, requestedHz: Int, source: MotionSource, limit: Int = 512,
         target: DispatchQueue? = nil, deferStart: Bool = false, sensors: Set<RawSensor> = [],
         altimeter: AltitudeSource? = nil, travelSource: TravelSource? = nil,
         storage: RecordingStorage = .device, placement: Placement? = nil, app: RecordingApp? = nil,
         now: @escaping @Sendable () -> MotionTime = { MotionTime.now() },
         completion: @escaping @Sendable (CaptureResult) -> Void) throws {
        guard source.available else { throw CaptureError.unavailable }
        precondition(limit > 0)
        space.update(try storage.checkedCapacity(RecordingStorage.startBytes, at: parent))
        self.parent = parent
        self.storage = storage
        let initial = now()
        nextStorageCheck = initial.uptime + 5
        start = initial.uptime
        self.source = source
        self.requestedHz = requestedHz
        self.now = now
        markerQueue = DispatchQueue(label: "com.snkisk.ski.marker-writer", target: target)
        queue = DispatchQueue(label: "com.snkisk.ski.motion-writer", target: target)
        self.limit = limit
        self.completion = completion
        writer = try SessionWriter(parent: parent, uptime: initial.uptime, utc: initial.utc,
                                   requestedHz: requestedHz, attitudeDirection: .unknown,
                                   placement: placement, app: app, sensors: sensors,
                                   recordAltitude: altimeter != nil, recordTravel: travelSource != nil)
        travel = travelSource.map { [writer, controls] in
            TravelCapture(source: $0, writer: writer, initial: initial, controls: controls)
        }
        altitude = altimeter.map { [writer, controls] in
            AltitudeCapture(source: $0, writer: writer, controls: controls)
        }
        feeds = RawSensor.allCases.filter(sensors.contains).map { [writer, controls] sensor in
            SensorCapture(sensor: sensor, writer: writer, hz: requestedHz, source: source, controls: controls)
        }
        timer = DispatchSource.makeTimerSource(queue: .global(qos: .userInitiated))
        timer.setEventHandler { [weak self] in self?.checkDeadline() }
        timer.resume()
        if !deferStart { begin() }
    }

    /// A foreground owner can prepare the writer off-thread, then either start
    /// once or interrupt it without ever requesting sensor delivery.
    func begin() {
        lock.lock()
        defer { lock.unlock() }
        guard accepting, !started else { return }
        started = true
        timer.schedule(deadline: .now() + .milliseconds(250), repeating: .milliseconds(250))
        controls.async { [self] in
            guard armDelivery() else { return }
            source.start(hz: requestedHz) { [weak self] frame in
                if let frame { self?.receive(frame) }
                else { self?.end(.error) }
            }
            for feed in feeds {
                guard lock.withLock({ accepting }) else { return }
                feed.begin(now: now)
            }
            if let altitude, lock.withLock({ accepting }) { altitude.begin(now: now) }
            if let travel, lock.withLock({ accepting }) { travel.begin(at: now().uptime) }
        }
    }

    /// Arm before start because the source can call back synchronously.
    private func armDelivery() -> Bool {
        lock.lock()
        defer { lock.unlock() }
        guard accepting else { return false }
        let stamp = now()
        if let reason = expiry(stamp.uptime) {
            finishLocked(reason, stamp)
            return false
        }
        lastReceipt = stamp.uptime
        return true
    }

    var progress: CaptureProgress {
        lock.lock()
        defer { lock.unlock() }
        return CaptureProgress(accepted: accepted, travel: travel?.status, pending: pending,
                               elapsed: max(0, now().uptime - start), accepting: accepting,
                               device: device, markers: markers, sensors: statuses, altitude: altitude?.status)
    }

    // The phone reads UIKit before taking this lock. Never wait for a reading
    // when an automatic stop wins the race.
    func observe(_ reading: DeviceReading, final: Bool = false) {
        lock.withLock {
            guard started, accepting, reading.valid,
                  let instant = try? SessionWriter.nanoseconds(now().uptime), instant >= writer.start else { return }
            let offset = instant - writer.start
            if device == nil {
                device = DeviceSummary(session: writer.id, reading: reading, offset: offset, space: space)
            } else {
                device?.observe(reading, offset: offset, final: final)
            }
        }
    }

    /// Record the tap time, before waiting for the writer. A marker can fail
    /// independently without changing sensor admission or the prior list.
    @discardableResult
    func mark() -> Bool {
        let tap = now().uptime
        return lock.withLock {
            guard started, accepting, accepted > 0, expiry(tap) == nil,
                  let instant = try? SessionWriter.nanoseconds(tap), instant >= writer.start else { return false }
            let offset = instant - writer.start
            guard markers.acceptsTap(at: offset) else { return false }
            let expected = markers
            markers.pending = true
            markerQueue.async { [self] in
                let saved = SessionMarkers.append(in: writer.directory, id: writer.id,
                                                  expected: expected, offset: offset)
                lock.withLock {
                    markers.pending = false
                    markers.failed = !saved
                    if saved {
                        markers.count += 1
                        markers.latestNs = offset
                    }
                }
            }
            return true
        }
    }

    func stop() { end(.stopped) }
    func interrupt() { end(.interrupted) }

    private func expiry(_ uptime: Double) -> SessionEnd? {
        if let lastReceipt, uptime - lastReceipt >= 2 { return .error }
        if uptime - start >= 7200 { return .timeLimit }
        return nil
    }

    func checkDeadline() {
        lock.lock()
        defer { lock.unlock() }
        guard accepting else { return }
        let stamp = now()
        if let reason = expiry(stamp.uptime) {
            finishLocked(reason, stamp)
            return
        }
        for feed in feeds { feed.check(stamp.uptime) }
        altitude?.check(stamp.uptime)
        travel?.check(stamp.uptime)
        guard started, !checkingStorage, stamp.uptime >= nextStorageCheck else { return }
        checkingStorage = true
        // A slow volume query must not delay a stop or the silence watchdog.
        DispatchQueue.global(qos: .utility).async { [weak self, storage, parent] in
            let space = storage.available(parent)
            self?.checkedStorage(available: space)
        }
    }

    private func checkedStorage(available: Int64?) {
        lock.lock()
        defer { lock.unlock() }
        guard accepting else { return }
        let stamp = now()
        checkingStorage = false
        nextStorageCheck = stamp.uptime + 5
        space.update(available)
        device?.space = space
        guard let available, available >= 0 else { return }
        if available < SensorCapture.reserveBytes {
            for feed in feeds { feed.end(.lowStorage) }
            altitude?.end(.lowStorage)
            travel?.end(.lowStorage)
        }
        if available < RecordingStorage.recordingBytes { finishLocked(expiry(stamp.uptime) ?? .lowStorage, stamp) }
    }

    private func receive(_ frame: MotionFrame) {
        lock.lock()
        defer { lock.unlock() }
        guard accepting else { return }
        let stamp = MotionTime(uptime: frame.receivedUptime, utc: frame.receivedUTC)
        if let reason = expiry(stamp.uptime) {
            finishLocked(reason, stamp)
            return
        }
        guard pending < limit else {
            finishLocked(.overloaded, stamp)
            return
        }
        pending += 1
        accepted += 1
        lastReceipt = max(lastReceipt ?? start, frame.receivedUptime)
        queue.async { [self] in
            if !writeFailed {
                do { try writer.record(frame) }
                catch {
                    writeFailed = true
                    end(.error)
                }
            }
            lock.lock()
            pending -= 1
            lock.unlock()
        }
    }

    private func end(_ reason: SessionEnd) {
        lock.lock()
        defer { lock.unlock() }
        guard accepting else { return }
        let stamp = now()
        let actual: SessionEnd
        if reason == .stopped {
            actual = accepted == 0 ? .error : (expiry(stamp.uptime) ?? reason)
        } else {
            actual = reason
        }
        finishLocked(actual, stamp)
    }

    private func finishLocked(_ reason: SessionEnd, _ trigger: MotionTime) {
        accepting = false
        func finishInputs() -> MotionTime {
            if let altitude {
                return altitude.finishRecording {
                    SensorCapture.finishRecording(feeds, trigger: trigger, now: now, refresh: true)
                }
            }
            return SensorCapture.finishRecording(feeds, trigger: trigger, now: now,
                                                 refresh: travel != nil || markers.pending || markers.count > 0)
        }
        let stamp = travel?.finishRecording(finishInputs) ?? finishInputs()
        let summary = device
        timer.cancel()
        // Stop sensor delivery promptly even if the disk queue is blocked.
        controls.async { [self] in
            source.stop()
            queue.async { [self] in finalize(reason, stamp, summary) }
        }
    }

    private func finalize(_ reason: SessionEnd, _ stamp: MotionTime, _ summary: DeviceSummary?) {
        if !writeFailed {
            do { try writer.finish(reason, uptime: stamp.uptime, utc: stamp.utc, device: summary) }
            catch { writeFailed = true }
        }
        let frames = writer.frameCount
        let warnings = writer.timingWarnings
        let directory = writer.directory
        let finalized = !writeFailed
        let elapsed = max(0, stamp.uptime - start)
        let drained = DispatchGroup()
        markerQueue.async(group: drained) {}
        for feed in feeds {
            drained.enter()
            feed.drained { _ in drained.leave() }
        }
        if let altitude {
            drained.enter()
            altitude.drained { drained.leave() }
        }
        if let travel {
            drained.enter()
            travel.drained { drained.leave() }
        }
        drained.notify(queue: controls) { [self] in
            completion(CaptureResult(directory: directory, reason: finalized ? reason : .error,
                                     frames: frames, elapsed: elapsed, timingWarnings: warnings,
                                     travel: travel?.status, finalized: finalized, markers: lock.withLock { markers },
                                     sensors: statuses, altitude: altitude?.status))
        }
    }

    deinit {
        timer.cancel()
        if accepting {
            for feed in feeds { feed.end(.finished) }
            altitude?.end(.finished)
            travel?.end(.finished)
            controls.async { [source] in source.stop() }
        }
    }
}
