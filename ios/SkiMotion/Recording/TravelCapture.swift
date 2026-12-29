import Dispatch
import Foundation
#if canImport(SkiMotionArchive)
import SkiMotionArchive
#endif

/// A serial control queue starts and stops the source. The separate bounded disk
/// queue may drain after motion stops but cannot delay admission of motion frames.
final class TravelCapture: @unchecked Sendable {
    private let source: TravelSource
    private let writer: TravelWriter
    private let controls: DispatchQueue
    private let disk: DispatchQueue
    private let limit: Int
    private let lock = NSLock()
    private var opened: Double?
    private var lastValid: Double?
    private var checked: Double = 0
    private var pending = 0
    private var terminal: TravelStatus?

    init(source: TravelSource, writer: SessionWriter, initial: MotionTime, controls: DispatchQueue,
         target: DispatchQueue? = nil, limit: Int = 64) {
        self.source = source
        self.writer = TravelWriter(writer, initial: initial)
        self.controls = controls
        disk = DispatchQueue(label: "com.snkisk.ski.travel-writer", target: target)
        self.limit = limit
    }

    private var live: TravelStatus {
        guard let opened else { return .waiting }
        if checked - (lastValid ?? opened) >= 30 { return .silent }
        return lastValid == nil ? .waiting : .receiving
    }

    var status: TravelStatus { lock.withLock { terminal ?? live } }

    func begin(at uptime: Double) {
        lock.lock()
        guard opened == nil, terminal == nil else { lock.unlock(); return }
        opened = uptime
        checked = uptime
        lock.unlock()
        source.startTravel { [weak self] event in self?.accept(event) }
    }

    func check(_ now: Double) {
        lock.withLock { if terminal == nil { checked = max(checked, now) } }
    }

    private func accept(_ event: TravelEvent) {
        lock.lock()
        defer { lock.unlock() }
        guard terminal == nil, opened != nil else { return }
        switch event {
        case .denied: endLocked(.notAuthorized)
        case .reducedAccuracy: endLocked(.reducedAccuracy)
        case .unavailable: endLocked(.unavailable)
        case .failure: endLocked(.sensorError)
        case let .fix(fix):
            guard pending < limit else { endLocked(.overloaded); return }
            pending += 1
            disk.async { [self] in
                let valid = writer.append(fix)
                lock.withLock {
                    pending -= 1
                    if let valid { lastValid = valid }
                    if let failure = writer.failure { endLocked(failure) }
                }
            }
        }
    }

    /// Seal all inputs at one stop boundary, including an already admitted batch.
    func finishRecording(_ closeInputs: () -> MotionTime) -> MotionTime {
        lock.withLock {
            let stamp = closeInputs()
            if terminal == nil { checked = max(checked, stamp.uptime) }
            endLocked(.finished)
            return stamp
        }
    }

    func end(_ reason: TravelStatus) { lock.withLock { endLocked(reason) } }

    private func endLocked(_ reason: TravelStatus) {
        guard terminal == nil else { return }
        terminal = reason
        if opened != nil { controls.async { [source] in source.stopTravel() } }
        disk.async { [self] in
            let final: TravelStatus = lock.withLock {
                guard reason == .finished else { return reason }
                if opened == nil { return .notStarted }
                return live == .receiving ? .finished : .silent
            }
            let stored = writer.finish(final)
            lock.withLock { terminal = stored }
        }
    }

    func drained(_ completion: @escaping @Sendable () -> Void) {
        disk.async(execute: completion)
    }
}
