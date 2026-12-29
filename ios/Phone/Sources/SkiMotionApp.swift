#if os(iOS)
import SwiftUI
import UIKit

@main
struct SkiMotionApp: App {
    @Environment(\.scenePhase) private var phase
    @Environment(\.colorScheme) private var scheme
    @StateObject private var model = makeModel()
    @State private var history = false
    #if DEBUG && targetEnvironment(simulator)
    @State private var busyFixture: SessionUse?
    #endif

    var body: some Scene {
        WindowGroup {
            ScrollViewReader { reader in
                ScrollView {
                    RecorderPanel(model: model) { history = true }
                }
                .onChange(of: model.phase) { phase in
                    if phase == .recording { reader.scrollTo("capture", anchor: .center) }
                }
                .onChange(of: model.startFailure) { failure in
                    if failure == .storeInUse {
                        #if DEBUG && targetEnvironment(simulator)
                        busyFixture?.end()
                        busyFixture = nil
                        #endif
                        reader.scrollTo("capture", anchor: .bottom)
                    }
                }
            }
            .background(PhonePalette(scheme).background.ignoresSafeArea())
            .sheet(isPresented: $history) { HistoryView(store: model.store, didRemove: model.didRemove) }
            #if DEBUG && targetEnvironment(simulator)
            .transformEnvironment(\.dynamicTypeSize) { size in
                if SimulatorFixture.large { size = .accessibility2 }
            }
            .preferredColorScheme(SimulatorFixture.large ? .dark : nil)
            #endif
            .task(id: phase == .active && !history && model.phase == .idle) {
                if phase == .active && !history { await model.refreshSpace() }
            }
            .onAppear {
                #if DEBUG && targetEnvironment(simulator)
                if model.simulated && CommandLine.arguments.contains("-ski-busy-fixture") {
                    busyFixture = SessionUse(model.store, exclusive: true)
                }
                #endif
                model.setActive(phase == .active)
            }
            .onChange(of: phase) {
                if $0 == .background { model.cancelAccess() }
                model.setActive($0 == .active)
            }
        }
    }

    private static func makeModel() -> PhoneModel {
        let temporary = FileManager.default.temporaryDirectory
        let display: @MainActor (Bool) -> Void = { UIApplication.shared.isIdleTimerDisabled = $0 }
        #if DEBUG && targetEnvironment(simulator)
        if CommandLine.arguments.contains("-ski-synthetic-fixture") {
            let isolated = temporary.appendingPathComponent("ski-fixture-" + UUID().uuidString, isDirectory: true)
            let store = SessionStore(records: isolated, temporary: temporary)
            if CommandLine.arguments.contains("-ski-recovery-fixture") { try? seedRecoveryFixture(store) }
            let monitor = DeviceMonitor(enabled: { false }, setEnabled: { _ in }) {
                DeviceReading(percent: 80, battery: .unplugged, heat: .nominal, lowPower: false)
            }
            return PhoneModel(store: store, simulated: true, altitudeInput: SimulatorAltitude(),
                              travelInput: SimulatorTravelAccess(),
                              monitor: monitor, setIdleTimerDisabled: display) { SimulatorFixture() }
        }
        #endif
        let directory = URL.applicationSupportDirectory.appendingPathComponent("SkiMotion", isDirectory: true)
        let motion = CoreMotionSource()
        return PhoneModel(store: SessionStore(records: directory, temporary: temporary),
                          altitudeInput: CoreAltitudeSource(), travelInput: TravelPermission(),
                          monitor: .phone(), setIdleTimerDisabled: display) { motion }
    }
}

#if DEBUG && targetEnvironment(simulator)
private func seedRecoveryFixture(_ store: SessionStore) throws {
    try store.prepare()
    let utc = Date(timeIntervalSince1970: 1_700_000_000)
    let writer = try SessionWriter(parent: store.records, uptime: 10, utc: utc,
                                   requestedHz: 50, attitudeDirection: .unknown)
    // Leave the first checkpoint without an end marker, in the isolated UI store only.
    for index in 1...128 {
        let s = Double(index) / 50
        try writer.record(MotionFrame(uptime: 10 + s, receivedUptime: 10 + s + 0.001,
                                      receivedUTC: utc.addingTimeInterval(s + 0.001),
                                      attitude: [0, 0, 0, 1], rotationRate: [1, 2, 3],
                                      gravity: [0, 0, -1], userAcceleration: [0, 0, 0]))
    }
}

/// No hardware authorization requests or sensor reads in the simulator fixture.
private final class SimulatorAltitude: AltitudePermissionSource, @unchecked Sendable {
    private let lock = NSLock()
    private var access: AltitudeAccess = .undecided
    var altitudeAccess: AltitudeAccess { lock.withLock { access } }

    func requestAltitudeAccess(_ reply: @escaping @Sendable () -> Void) {
        lock.withLock { access = .authorized }
        reply()
    }

    func startAltitude(_ receive: @escaping @Sendable (AltitudeReading?) -> Void) {
        let stamp = MotionTime.now()
        receive(AltitudeReading(measured: stamp.uptime, receipt: stamp, relativeMeters: 0, kilopascals: 101.325))
    }

    func stopAltitude() {}
}

@MainActor
private final class SimulatorTravelAccess: TravelPermissionSource {
    var travelAccess: TravelAccess = .undecided

    func requestTravelAccess(_ reply: @escaping @MainActor () -> Void) {
        travelAccess = .authorized
        reply()
    }

    func cancelTravelAccess() {}
    func makeTravelSource() -> any TravelSource { SimulatorTravel() }
}

private final class SimulatorTravel: TravelSource, Sendable {
    func startTravel(_ receive: @escaping @Sendable (TravelEvent) -> Void) {
        let stamp = MotionTime.now()
        receive(.fix(TravelFix(measured: stamp.utc, receipt: stamp,
                               speed: 0, speedAccuracy: 1, course: -1, courseAccuracy: -1,
                               horizontalAccuracy: 9, simulated: true, accessory: false)))
        if CommandLine.arguments.contains("-ski-travel-error-fixture") { receive(.failure) }
    }

    func stopTravel() {}
}

/// UI automation only. Never linked into a physical-device build.
private final class SimulatorFixture: MotionSource, SensorSource, @unchecked Sendable {
    static let large = CommandLine.arguments.contains("-ski-synthetic-fixture")
        && CommandLine.arguments.contains("-ski-large-fixture")
    let available = true
    private var timer: DispatchSourceTimer?
    private var sensors = [RawSensor: DispatchSourceTimer]()
    func supports(_ sensor: RawSensor) -> Bool { true }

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
        let z: Double = switch sensor { case .accelerometer: -1; case .gyroscope: 0.25; case .magnetometer: 35 }
        sensors[sensor] = samples(hz: hz) {
            let time = MotionTime.now()
            receive(SensorReading(measured: time.uptime, receipt: time, x: 0, y: 0, z: z))
        }
    }

    func stopSensor(_ sensor: RawSensor) {
        sensors.removeValue(forKey: sensor)?.cancel()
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
