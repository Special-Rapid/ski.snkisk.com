import Foundation

/// Device Motion produces all four channels on one measurement and delivery timeline.
struct TrialWindow: Sendable {
    enum Outcome: Sendable { case elapsed, stopped, interrupted, failed }

    private(set) var frames = 0
    private(set) var gaps = 0
    private(set) var timingFault = false
    private(set) var invalidValues = false
    private(set) var settled = 0
    private var first: Double?
    private var last: Double?
    private var receipt: Double?
    private var lastSettled = 1.0
    private var incomplete = false
    private var gravityTotal = 0.0
    private var spinTotal = 0.0
    private var peak = 0.0
    private var accelerationTotal = 0.0
    let requestedHz: Int
    let start: Double

    init(requestedHz: Int, start: Double) {
        self.requestedHz = requestedHz
        self.start = start
    }

    var measuredHz: Double? {
        guard !timingFault, let first, let last, last > first else { return nil }
        let hz = Double(frames - 1) / (last - first)
        return hz.isFinite ? hz : nil
    }

    var lostSignal: Bool {
        guard let receipt else { return false }
        return 5 - receipt > 0.25
    }

    struct Motion: Sendable {
        let gravityG, rateRMS, ratePeak, accelerationRMSG: Double
    }

    var motion: Motion? {
        guard !timingFault, !invalidValues, !incomplete, !lostSignal,
              settled >= 80, 5 - lastSettled <= 0.25 else { return nil }
        let n = Double(settled)
        return Motion(gravityG: gravityTotal / n, rateRMS: sqrt(spinTotal / n),
                      ratePeak: sqrt(peak), accelerationRMSG: sqrt(accelerationTotal / n))
    }

    mutating func accept(_ frame: MotionFrame) {
        let t = frame.uptime - start
        let delivered = frame.receivedUptime - start
        guard delivered < 5 else {
            if !delivered.isFinite { timingFault = true }
            return
        }
        frames += 1
        if !t.isFinite || t < 0 || t > delivered || delivered - t > 0.25 ||
            last.map({ t <= $0 }) == true || receipt.map({ delivered < $0 }) == true {
            timingFault = true
        }
        if let last, t - last > 0.25 { gaps += 1 }
        if first == nil { first = t }
        last = t
        receipt = delivered
        let vectors = [frame.rotationRate, frame.gravity, frame.userAcceleration]
        guard frame.attitude.count == 4, vectors.allSatisfy({ $0.count == 3 }),
              (vectors + [frame.attitude]).allSatisfy({ $0.allSatisfy { $0.isFinite && abs($0) <= 1e12 } })
        else { invalidValues = true; return }
        // Leave the first second for placing the phone on the table.
        guard t >= 1 && t < 5 else { return }
        if t - lastSettled > 0.25 { incomplete = true }
        lastSettled = t
        settled += 1
        func squared(_ v: [Double]) -> Double { v.reduce(0) { $0 + $1 * $1 } }
        gravityTotal += sqrt(squared(frame.gravity))
        let spin = squared(frame.rotationRate)
        spinTotal += spin
        peak = max(peak, spin)
        accelerationTotal += squared(frame.userAcceleration)
    }
}

/// Only the callback and the owner access this bounded, in-memory aggregate.
private final class TrialSamples: @unchecked Sendable {
    private let lock = NSLock()
    private var window: TrialWindow
    private var accepting = true
    private var failed = false

    init(_ window: TrialWindow) { self.window = window }

    func receive(_ frame: MotionFrame?) -> Bool {
        lock.withLock {
            guard accepting else { return false }
            if let frame {
                window.accept(frame)
                return false
            }
            accepting = false
            failed = true
            return true
        }
    }

    var count: Int { lock.withLock { window.frames } }

    func finish(_ outcome: TrialWindow.Outcome) -> TrialResult {
        lock.withLock {
            accepting = false
            return TrialResult(window: window, outcome: failed ? .failed : outcome)
        }
    }
}

struct TrialProgress: Sendable {
    var remaining = 5
    var count = 0
}

struct TrialResult: Sendable {
    let window: TrialWindow
    let outcome: TrialWindow.Outcome
}

/// Starts and stops the same source on the main actor. Sensor callbacks stay on its delivery queue.
@MainActor
final class MotionTrial {
    private let source: MotionSource
    private let samples: TrialSamples
    private var timer: Task<Void, Never>?
    private var completed: (@MainActor (TrialResult) -> Void)?

    init(source: MotionSource, hz: Int, update: @escaping @MainActor (TrialProgress) -> Void,
         completed: @escaping @MainActor (TrialResult) -> Void) {
        self.source = source
        self.completed = completed
        samples = TrialSamples(TrialWindow(requestedHz: hz, start: ProcessInfo.processInfo.systemUptime))
        let start = ContinuousClock.now
        // Retain the controller through its deadline even if its screen is dismissed.
        timer = Task { [self] in
            for elapsed in 1...5 {
                let tick = start.advanced(by: .seconds(elapsed))
                do { try await Task.sleep(until: tick, clock: .continuous) }
                catch { return }
                guard !Task.isCancelled else { return }
                if elapsed < 5 {
                    update(TrialProgress(remaining: 5 - elapsed, count: samples.count))
                }
            }
            stop(.elapsed)
        }
        source.start(hz: hz) { [weak self, samples] frame in
            if samples.receive(frame) {
                Task { @MainActor [weak self] in self?.stop(.failed) }
            }
        }
    }

    func stop(_ reason: TrialWindow.Outcome) {
        guard let completed else { return }
        self.completed = nil
        timer?.cancel()
        timer = nil
        let result = samples.finish(reason)
        source.stop()
        completed(result)
    }
}
