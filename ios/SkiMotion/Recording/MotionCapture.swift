import Dispatch
import Foundation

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

enum CaptureError: Error { case unavailable }

struct CaptureProgress: Sendable {
    let accepted: Int
    let pending: Int
    let elapsed: Double
    let accepting: Bool
}

struct CaptureResult: Sendable {
    let directory: URL
    let reason: SessionEnd
    let frames: Int
    let elapsed: Double
    let timingWarnings: Int
    let finalized: Bool
}

/// One capture owns one source. Call the initializer off the UI thread.
/// Admission and ordered submission share a lock. Only the serial queue touches
/// the writer after construction, including finalization after all accepted frames.
final class MotionCapture: @unchecked Sendable {
    private let source: MotionSource
    private let writer: SessionWriter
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
    private var lastReceipt: Double
    private var writeFailed = false // writer queue only

    init(parent: URL, requestedHz: Int, source: MotionSource, limit: Int = 512,
         target: DispatchQueue? = nil, deferStart: Bool = false,
         now: @escaping @Sendable () -> MotionTime = { MotionTime.now() },
         completion: @escaping @Sendable (CaptureResult) -> Void) throws {
        guard source.available else { throw CaptureError.unavailable }
        precondition(limit > 0)
        let initial = now()
        start = initial.uptime
        lastReceipt = start
        self.source = source
        self.requestedHz = requestedHz
        self.now = now
        queue = DispatchQueue(label: "com.snkisk.ski.motion-writer", target: target)
        self.limit = limit
        self.completion = completion
        writer = try SessionWriter(parent: parent, uptime: initial.uptime, utc: initial.utc,
                                   requestedHz: requestedHz, attitudeDirection: .unknown)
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
            guard progress.accepting else { return }
            source.start(hz: requestedHz) { [weak self] frame in
                if let frame { self?.receive(frame) }
                else { self?.end(.error) }
            }
        }
    }

    var progress: CaptureProgress {
        lock.lock()
        defer { lock.unlock() }
        return CaptureProgress(accepted: accepted, pending: pending,
                               elapsed: max(0, now().uptime - start), accepting: accepting)
    }

    func stop() { end(.stopped) }
    func interrupt() { end(.interrupted) }

    private func expiry(_ uptime: Double) -> SessionEnd? {
        if uptime - lastReceipt >= 2 { return .error }
        if uptime - start >= 7200 { return .timeLimit }
        return nil
    }

    func checkDeadline() {
        lock.lock()
        defer { lock.unlock() }
        guard accepting else { return }
        let stamp = now()
        if let reason = expiry(stamp.uptime) { finishLocked(reason, stamp) }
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
        lastReceipt = max(lastReceipt, frame.receivedUptime)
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

    private func finishLocked(_ reason: SessionEnd, _ stamp: MotionTime) {
        accepting = false
        timer.cancel()
        // Stop sensor delivery promptly even if the disk queue is blocked.
        controls.async { [self] in
            source.stop()
            queue.async { [self] in finalize(reason, stamp) }
        }
    }

    private func finalize(_ reason: SessionEnd, _ stamp: MotionTime) {
        if !writeFailed {
            do { try writer.finish(reason, uptime: stamp.uptime, utc: stamp.utc) }
            catch { writeFailed = true }
        }
        completion(CaptureResult(directory: writer.directory, reason: writeFailed ? .error : reason,
                                 frames: writer.frameCount, elapsed: max(0, stamp.uptime - start),
                                 timingWarnings: writer.timingWarnings,
                                 finalized: !writeFailed))
    }

    deinit {
        timer.cancel()
        if accepting { source.stop() }
    }
}
