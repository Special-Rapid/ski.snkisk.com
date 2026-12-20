#if os(iOS)
import SwiftUI
import UIKit

@main
struct SkiMotionApp: App {
    @Environment(\.scenePhase) private var phase
    @Environment(\.colorScheme) private var scheme
    @StateObject private var model = makeModel()
    @State private var history = false

    var body: some Scene {
        WindowGroup {
            ScrollView {
                RecorderPanel(model: model) { history = true }
            }
            .background(PhonePalette(scheme).background.ignoresSafeArea())
            .sheet(isPresented: $history) { HistoryView(store: model.store, didRemove: model.didRemove) }
            .onAppear { model.setActive(phase == .active) }
            .onChange(of: phase) { model.setActive($0 == .active) }
        }
    }

    private static func makeModel() -> PhoneModel {
        let temporary = FileManager.default.temporaryDirectory
        let display: @MainActor (Bool) -> Void = { UIApplication.shared.isIdleTimerDisabled = $0 }
        #if DEBUG && targetEnvironment(simulator)
        if CommandLine.arguments.contains("-ski-synthetic-fixture") {
            let isolated = temporary.appendingPathComponent("ski-fixture-" + UUID().uuidString, isDirectory: true)
            let store = SessionStore(records: isolated, temporary: temporary)
            return PhoneModel(store: store, simulated: true, setIdleTimerDisabled: display) { SimulatorFixture() }
        }
        #endif
        let directory = URL.applicationSupportDirectory.appendingPathComponent("SkiMotion", isDirectory: true)
        let motion = CoreMotionSource()
        return PhoneModel(store: SessionStore(records: directory, temporary: temporary),
                          setIdleTimerDisabled: display) { motion }
    }
}

#if DEBUG && targetEnvironment(simulator)
/// UI automation only. Never linked into a physical-device build.
private final class SimulatorFixture: MotionSource, SensorSource, @unchecked Sendable {
    let available = true
    private var timer: DispatchSourceTimer?
    private var accelerationTimer: DispatchSourceTimer?
    func supports(_ sensor: RawSensor) -> Bool { sensor == .accelerometer }

    private func samples(hz: Int, emit: @escaping @Sendable () -> Void) -> DispatchSourceTimer {
        // Exercise synchronous first delivery even on a cold simulator. Keep subsequent gaps observable.
        emit()
        let interval = 1 / Double(hz)
        let timer = DispatchSource.makeTimerSource(queue: .global(qos: .userInitiated))
        timer.schedule(deadline: .now() + interval, repeating: interval)
        timer.setEventHandler(handler: emit)
        timer.resume()
        return timer
    }

    func startSensor(_ sensor: RawSensor, hz: Int, receive: @escaping @Sendable (SensorReading?) -> Void) {
        accelerationTimer = samples(hz: hz) {
            let time = MotionTime.now()
            receive(SensorReading(measured: time.uptime, receipt: time, x: 0, y: 0, z: -1))
        }
    }

    func stopSensor(_ sensor: RawSensor) {
        accelerationTimer?.cancel()
        accelerationTimer = nil
    }

    func start(hz: Int, receive: @escaping @Sendable (MotionFrame?) -> Void) {
        timer = samples(hz: hz) {
            let stamp = MotionTime.now()
            receive(MotionFrame(uptime: stamp.uptime, receivedUptime: stamp.uptime, receivedUTC: stamp.utc,
                                attitude: [0, 0, 0, 1], rotationRate: [0, 0, 0],
                                gravity: [0, 0, -1], userAcceleration: [0, 0, 0]))
        }
    }

    func stop() {
        timer?.cancel()
        timer = nil
    }
}
#endif
#endif
