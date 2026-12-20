import Foundation
import SwiftUI

private final class TrialSource: MotionSource, @unchecked Sendable {
    let available = true
    private let lock = NSLock()
    private var callbacks: [@Sendable (MotionFrame?) -> Void] = []
    private var rates: [Int] = []
    private var stops = 0

    func start(hz: Int, receive: @escaping @Sendable (MotionFrame?) -> Void) {
        lock.withLock {
            callbacks.append(receive)
            rates.append(hz)
        }
    }

    func stop() { lock.withLock { stops += 1 } }
    func send(_ index: Int, _ frame: MotionFrame?) { lock.withLock { callbacks[index] }(frame) }
    var started: [Int] { lock.withLock { rates } }
    var stopped: Int { lock.withLock { stops } }
}

extension PhoneTests {
    static func checkTrials(_ store: SessionStore) async throws {
        func frame(_ time: Double, lag: Double = 0, spin: Double = 0.03) -> MotionFrame {
            MotionFrame(uptime: time, receivedUptime: time + lag, receivedUTC: Date(),
                        attitude: [0, 0, 0, 1], rotationRate: [spin, 0.04, 0], gravity: [0, 0, -1],
                        userAcceleration: [0, 0, 0.125])
        }

        func preview(_ data: TrialWindow, _ label: String, dark: Bool = false) throws {
            try render(TrialDetails(result: TrialResult(window: data, outcome: .elapsed)).padding()
                .foregroundStyle(PhonePalette(dark ? .dark : .light).ink)
                .background(PhonePalette(dark ? .dark : .light).background), label, width: 320, dark: dark,
                       size: dark ? .accessibility3 : .large)
        }

        for hz in [25, 50, 100] {
            var trial = TrialWindow(requestedHz: hz, start: 0)
            for i in 0..<(hz * 5) {
                trial.accept(frame(Double(i) / Double(hz), spin: i < hz ? 20 : 0.03))
            }
            trial.accept(frame(5))
            precondition(trial.frames == hz * 5 && abs(trial.measuredHz! - Double(hz)) < 0.001)
            precondition(trial.settled == hz * 4 && trial.gaps == 0 && !trial.lostSignal)
            guard let motion = trial.motion else { preconditionFailure("Missing motion") }
            precondition(motion.gravityG == 1 && motion.accelerationRMSG == 0.125)
            precondition(abs(motion.rateRMS - 0.05) < 1e-10 && abs(motion.ratePeak - 0.05) < 1e-10)
            if hz == 50 { try preview(trial, "trial-details", dark: true) }
        }
        var short = TrialWindow(requestedHz: 25, start: 0)
        precondition(short.measuredHz == nil && short.motion == nil)
        try preview(short, "trial-empty")
        short.accept(frame(1.1))
        precondition(short.measuredHz == nil && short.motion == nil && short.lostSignal)
        short.accept(frame(1.4))
        precondition(short.gaps == 1 && short.motion == nil)
        try preview(short, "trial-lost")
        for bad in [frame(1.4), frame(1.3), frame(1.5, lag: -0.01), frame(1.5, lag: 0.3), frame(.nan)] {
            var fault = short
            fault.accept(bad)
            precondition(fault.timingFault && fault.measuredHz == nil && fault.motion == nil)
        }
        short.accept(frame(1.5, spin: .nan))
        precondition(short.invalidValues)

        let source = TrialSource()
        var timers: [Bool] = []
        let phone = PhoneModel(store: store, setIdleTimerDisabled: { timers.append($0) }) { source }
        let sessionsBefore = try store.history().count
        phone.startTrial()
        precondition(!phone.testing && source.started.isEmpty)
        phone.setActive(true)
        phone.select(25)
        phone.chooseDisplay(true)
        try render(TrialPanel(model: phone), "trial-ready")
        phone.startTrial()
        phone.startTrial()
        phone.select(100)
        phone.chooseDisplay(false)
        phone.place(Placement(position: .waist))
        phone.start()
        precondition(phone.testing && phone.phase == .idle && phone.keepDisplayOn && timers.isEmpty)
        precondition(phone.rate == 25 && source.started == [25] && phone.placement == Placement())
        try render(TrialPanel(model: phone), "trial-active", width: 320, dark: true, size: .accessibility3)
        phone.stopTrial()
        phone.stopTrial()
        precondition(!phone.testing && source.stopped == 1 && phone.trialResult?.outcome == .stopped)
        phone.startTrial()
        source.send(0, nil)
        source.send(1, frame(ProcessInfo.processInfo.systemUptime))
        phone.setActive(false)
        precondition(phone.trialResult?.outcome == .interrupted && source.stopped == 2)
        precondition(phone.trialResult?.window.frames == 1 && !phone.keepDisplayOn && timers.isEmpty)
        phone.setActive(true)
        phone.startTrial()
        source.send(2, nil)
        try await waitFor { !phone.testing }
        precondition(phone.trialResult?.outcome == .failed && source.stopped == 3)
        try render(TrialPanel(model: phone), "trial-failed", width: 320)
        phone.startTrial()
        source.send(1, frame(ProcessInfo.processInfo.systemUptime))
        try await waitFor { phone.trialProgress.remaining <= 3 }
        precondition(phone.trialProgress.count == 0)
        try render(TrialPanel(model: phone), "trial-progress", width: 320)
        try await waitFor { !phone.testing }
        precondition(phone.trialResult?.outcome == .elapsed && source.stopped == 4)
        precondition(phone.trialResult?.window.frames == 0 && timers.isEmpty)
        phone.closeTrial()
        let sessionsAfter = try store.history().count
        precondition(sessionsAfter == sessionsBefore && phone.trialResult == nil)
        phone.start()
        try await waitFor { source.started.count == 5 }
        source.send(3, nil)
        source.send(4, frame(ProcessInfo.processInfo.systemUptime))
        phone.startTrial()
        precondition(phone.phase == .recording && !phone.testing)
        phone.stop()
        try await waitFor { phone.phase == .idle }
        precondition(phone.result?.reason == .stopped && phone.result?.frames == 1 && source.stopped == 5)
        print("Verified five-second trials, timing, silence, exclusive use, stale callbacks and history.")
    }
}
