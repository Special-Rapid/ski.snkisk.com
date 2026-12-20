import Foundation
import SwiftUI

final class PairedSource: MotionSource, SensorSource, @unchecked Sendable {
    let available = true
    private let supported: Set<RawSensor>
    init(_ supported: Set<RawSensor> = [.accelerometer]) { self.supported = supported }
    func supports(_ sensor: RawSensor) -> Bool { supported.contains(sensor) }
    private let lock = NSLock()
    private var processed: (@Sendable (MotionFrame?) -> Void)?
    private var raw = [RawSensor: @Sendable (SensorReading?) -> Void]()
    private var requests = 0

    var started: Bool { lock.withLock { processed != nil } }
    var extraStarts: Int { lock.withLock { requests } }

    func start(hz: Int, receive: @escaping @Sendable (MotionFrame?) -> Void) {
        lock.withLock { processed = receive }
    }

    func startSensor(_ sensor: RawSensor, hz: Int, receive: @escaping @Sendable (SensorReading?) -> Void) {
        lock.withLock {
            precondition(hz == 50)
            requests += 1
            precondition(supported.contains(sensor) && raw[sensor] == nil)
            raw[sensor] = receive
        }
    }

    func emit() {
        let stamp = MotionTime.now()
        lock.withLock { processed }?(MotionFrame(
            uptime: stamp.uptime, receivedUptime: stamp.uptime, receivedUTC: stamp.utc,
            attitude: [0, 0, 0, 1], rotationRate: [0, 0, 1], gravity: [0, 0, -1], userAcceleration: [0, 0, 0]))
    }

    func emitAcceleration(failed: Bool = false) { emit(.accelerometer, failed: failed) }

    func emit(_ sensor: RawSensor, failed: Bool = false) {
        let stamp = MotionTime.now()
        let z: Double = switch sensor { case .accelerometer: -1; case .gyroscope: 2; case .magnetometer: 3 }
        lock.withLock { raw[sensor] }?(failed ? nil : SensorReading(
            measured: stamp.uptime, receipt: stamp, x: 0, y: 0, z: z))
    }

    func stop() { lock.withLock { processed = nil } }
    func stopSensor(_ sensor: RawSensor) { lock.withLock { raw[sensor] = nil } }
}

extension PhoneTests {
    static func checkAcceleration(_ store: SessionStore) async throws {
        let source = PairedSource()
        let phone = PhoneModel(store: store) { source }
        let manager = FileManager.default
        phone.choose(.accelerometer, enabled: true)
        precondition(!phone.selectedSensors.contains(.accelerometer))
        phone.setActive(true)
        phone.choose(.gyroscope, enabled: true)
        phone.choose(.magnetometer, enabled: true)
        precondition(phone.selectedSensors.isEmpty && phone.supportedSensors == [.accelerometer])
        try render(RecorderPanel(model: phone) {}, "extra-default")
        phone.choose(.accelerometer, enabled: true)
        try render(RecorderPanel(model: phone) {}, "extra-enabled")
        try render(RecorderPanel(model: phone) {}, "extra-large", width: 320, dark: true, size: .accessibility3)
        phone.setActive(false)
        precondition(!phone.selectedSensors.contains(.accelerometer))
        phone.setActive(true)
        phone.choose(.accelerometer, enabled: true)
        phone.startTrial()
        try await waitFor { source.started }
        phone.choose(.accelerometer, enabled: false)
        precondition(phone.selectedSensors.contains(.accelerometer) && source.extraStarts == 0)
        phone.stopTrial()
        try await waitFor { !phone.testing }
        phone.closeTrial()
        phone.start()
        phone.choose(.accelerometer, enabled: false)
        precondition(phone.selectedSensors.contains(.accelerometer))
        try await waitFor { source.extraStarts == 1 }
        source.emit()
        for _ in 0..<3 {
            source.emitAcceleration()
            try await Task.sleep(nanoseconds: 15_000_000)
        }
        try await waitFor { phone.progress?.acceleration == .receiving }
        try render(RecorderPanel(model: phone) {}, "extra-active", dark: true)
        source.emit()
        phone.stop()
        try await waitFor { phone.phase == .idle }
        precondition(!phone.selectedSensors.contains(.accelerometer) && phone.result?.frames == 2)
        let first = SavedSession(directory: phone.result!.directory)
        precondition(first.canShare && first.canShare(.accelerometer) && first.summaries[.accelerometer]?.timing.frames == 3)
        try render(SavedSessionRow(session: first, busy: false, preparing: false,
                                   request: { _ in }, cancel: {}).padding().background(PhonePalette(.light).background),
                   "extra-saved", width: 320)

        let history = HistoryModel(store: store)
        history.export(first, sensor: .accelerometer)
        precondition(history.preparing?.sensor == .accelerometer)
        history.cancel()
        history.export(first)
        precondition(history.preparing != nil && history.preparing?.sensor == nil)
        try await waitFor { history.share != nil || history.error != nil }
        let standard = history.share!.id
        precondition(!standard.lastPathComponent.contains("Acceleration"))
        history.closeShare()
        history.export(first, sensor: .accelerometer)
        try await waitFor { history.share != nil || history.error != nil }
        let extra = history.share!.id
        precondition(extra.lastPathComponent.hasPrefix("SkiMotion-Acceleration-"))
        precondition(manager.fileExists(atPath: extra.path))
        history.closeShare()
        try await waitFor { (try? manager.contentsOfDirectory(atPath: store.temporary.path).isEmpty) == true }

        phone.start()
        try await waitFor { source.started }
        source.emit()
        phone.stop()
        try await waitFor { phone.phase == .idle }
        let next = SavedSession(directory: phone.result!.directory)
        precondition(source.extraStarts == 1 && !next.requestedSensors.contains(.accelerometer) && !next.canShare(.accelerometer))
        history.export(next, sensor: .accelerometer)
        precondition(history.preparing == nil)

        let before = source.extraStarts
        phone.choose(.accelerometer, enabled: true)
        phone.start()
        phone.setActive(false)
        try await waitFor { phone.phase == .idle }
        precondition(source.extraStarts == before && phone.result?.reason == .interrupted)
        precondition(phone.result?.acceleration == .notStarted)
        let unstarted = SavedSession(directory: phone.result!.directory)
        precondition(unstarted.summaries[.accelerometer]?.status == .notStarted && !unstarted.canShare(.accelerometer))
        try render(RecorderPanel(model: phone) {}, "extra-not-started", width: 320)
        phone.setActive(true)

        for outcome in ["failed", "silent", "interrupted"] {
            let count = source.extraStarts
            phone.choose(.accelerometer, enabled: true)
            phone.start()
            try await waitFor { source.extraStarts == count + 1 }
            source.emit()
            if outcome != "silent" { source.emitAcceleration(failed: outcome == "failed") }
            if outcome == "failed" {
                try await waitFor { phone.progress?.acceleration == .sensorError }
                try render(RecorderPanel(model: phone) {}, "extra-stopped", width: 320)
            }
            if outcome == "interrupted" { phone.setActive(false) }
            else { phone.stop() }
            try await waitFor { phone.phase == .idle }
            let item = SavedSession(directory: phone.result!.directory)
            precondition(!phone.selectedSensors.contains(.accelerometer) && item.canShare && !item.canShare(.accelerometer))
            let expected: SensorStatus = outcome == "failed" ? .sensorError
                : outcome == "silent" ? .silent : .finished
            precondition(item.summaries[.accelerometer]?.status == expected)
            try render(SavedSessionRow(session: item, busy: false, preparing: false, request: { _ in }, cancel: {})
                .padding().background(PhonePalette(.light).background), "extra-" + outcome, width: 320)
            history.export(item, sensor: .accelerometer)
            precondition(history.preparing == nil)
            let file = try store.export(item)
            file.discard()
        }

        let summary = first.id.appendingPathComponent("acceleration.json")
        let saved = try Data(contentsOf: summary)
        try Data("{}".utf8).write(to: summary, options: .atomic)
        let broken = SavedSession(directory: first.id)
        precondition(broken.canShare && broken.requestedSensors.contains(.accelerometer) && !broken.canShare(.accelerometer))
        history.export(first, sensor: .accelerometer)
        try await waitFor { history.error != nil }
        precondition(history.share == nil)
        let fallback = try store.export(broken)
        fallback.discard()
        try saved.write(to: summary, options: .atomic)
        print("Verified acceleration opt-in, independent state, cancellation, both exports, interruption and missing data.")
    }
}
