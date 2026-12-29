import Foundation
import SwiftUI

private final class PendingSpace: @unchecked Sendable {
    private let lock = NSLock()
    private let gate = DispatchSemaphore(value: 0)
    private var next = 0
    var started: Bool { lock.withLock { next > 0 } }

    func read(_ directory: URL) -> Int64? {
        precondition(FileManager.default.fileExists(atPath: directory.path))
        let index = lock.withLock { next += 1; return next }
        switch index {
        case 1:
            precondition(gate.wait(timeout: .now() + 10) == .success)
            return 0
        case 2: return 900 * RecordingEstimate.mib + RecordingEstimate.mib - 1
        case 3: return nil
        default: return -1
        }
    }

    func resume() { gate.signal() }
}

extension PhoneTests {
    static func verifyEstimates(_ store: SessionStore) async throws {
        typealias Estimate = RecordingEstimate
        func plan(_ free: Int64, hz: Int = 50, raw: Bool = false,
                  altitude: Bool = false, travel: Bool = false) -> Estimate {
            Estimate(hz: hz, sensors: raw ? Set(RawSensor.allCases) : [],
                     altimeter: altitude, travel: travel, space: .available(free))
        }
        precondition(plan(127).notice == .belowStart && plan(128).notice == .halfHour)
        precondition(plan(161).notice == .halfHour && plan(162).notice == .twoHours)
        precondition(plan(425).notice == .twoHours && plan(426).notice == nil)
        precondition(plan(1000, altitude: true).halfHour == 103)
        precondition(plan(1000, travel: true).twoHours == 415)
        let extra = plan(1406, hz: 100, raw: true, altitude: true, travel: true)
        precondition(extra.halfHour == 336 && extra.twoHours == 1311)
        precondition(extra.notice == .twoHours && extra.reserve == 96)
        precondition(plan(1407, hz: 100, raw: true, altitude: true, travel: true).notice == nil)
        try render(RecordingEstimateView(estimate: extra).padding().background(PhonePalette(.light).background),
                   "estimate-options", width: 320)
        try render(RecordingEstimateView(estimate: plan(161)).padding().background(PhonePalette(.light).background),
                   "estimate-reserve", width: 320, size: .accessibility3)
        try render(RecordingEstimateView(estimate: plan(127)).padding().background(PhonePalette(.dark).background),
                   "estimate-large", width: 320, dark: true, size: .accessibility3)

        let space = PendingSpace()
        let source = TestSource()
        let phone = PhoneModel(store: store, storage: RecordingStorage { space.read($0) }) { source }
        phone.setActive(true)
        let pending = Task { await phone.refreshSpace() }
        try await waitFor { space.started }
        precondition(phone.estimate.space == .checking && phone.estimate.notice == nil)
        for (hz, half, two) in [(50, 98, 362), (25, 54, 186), (100, 186, 714)] {
            phone.select(hz)
            precondition(phone.estimate.halfHour == half && phone.estimate.twoHours == two)
        }
        await phone.refreshSpace()
        space.resume()
        await pending.value
        precondition(phone.estimate.space == .available(900))
        for _ in 0..<2 {
            await phone.refreshSpace()
            precondition(phone.estimate.space == .unknown && phone.estimate.notice == nil)
        }
        precondition(source.starts.isEmpty && phone.phase == .idle)
        precondition(!FileManager.default.fileExists(atPath: store.records.path))
        print("Verified storage estimates, optional inputs, warning boundaries and delayed capacity results.")
    }
}
