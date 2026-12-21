import CoreMotion
import Foundation

/// The owner starts and stops a single source serially. Core Motion owns delivery
/// on a separate serial operation queue, never on the main thread or disk queue.
final class CoreMotionSource: MotionSource, SensorSource, @unchecked Sendable {
    private let manager = CMMotionManager()
    private let callbacks = queue("device-motion")
    private let acceleration = queue("accelerometer")
    private let gyro = queue("gyroscope")
    private let field = queue("magnetometer")

    private static func queue(_ name: String) -> OperationQueue {
        let queue = OperationQueue()
        queue.name = "com.snkisk.ski." + name
        queue.maxConcurrentOperationCount = 1
        queue.qualityOfService = .userInitiated
        return queue
    }

    func supports(_ sensor: RawSensor) -> Bool {
        switch sensor {
        case .accelerometer: manager.isAccelerometerAvailable
        case .gyroscope: manager.isGyroAvailable
        case .magnetometer: manager.isMagnetometerAvailable
        }
    }

    func startSensor(_ sensor: RawSensor, hz: Int, receive: @escaping @Sendable (SensorReading?) -> Void) {
        let interval = 1 / Double(hz)
        switch sensor {
        case .accelerometer:
            manager.accelerometerUpdateInterval = interval
            manager.startAccelerometerUpdates(to: acceleration) { event, error in
                let receipt = MotionTime.now()
                guard error == nil, let event else { return receive(nil) }
                let v = event.acceleration
                receive(SensorReading(measured: event.timestamp, receipt: receipt, x: v.x, y: v.y, z: v.z))
            }
        case .gyroscope:
            manager.gyroUpdateInterval = interval
            manager.startGyroUpdates(to: gyro) { event, error in
                let receipt = MotionTime.now()
                guard error == nil, let event else { return receive(nil) }
                let v = event.rotationRate
                receive(SensorReading(measured: event.timestamp, receipt: receipt, x: v.x, y: v.y, z: v.z))
            }
        case .magnetometer:
            manager.magnetometerUpdateInterval = interval
            manager.startMagnetometerUpdates(to: field) { event, error in
                let receipt = MotionTime.now()
                guard error == nil, let event else { return receive(nil) }
                let v = event.magneticField
                receive(SensorReading(measured: event.timestamp, receipt: receipt, x: v.x, y: v.y, z: v.z))
            }
        }
    }

    func stopSensor(_ sensor: RawSensor) {
        switch sensor {
        case .accelerometer:
            manager.stopAccelerometerUpdates()
            acceleration.cancelAllOperations()
        case .gyroscope:
            manager.stopGyroUpdates()
            gyro.cancelAllOperations()
        case .magnetometer:
            manager.stopMagnetometerUpdates()
            field.cancelAllOperations()
        }
    }

    var available: Bool {
        manager.isDeviceMotionAvailable &&
            CMMotionManager.availableAttitudeReferenceFrames().contains(.xArbitraryZVertical)
    }

    func start(hz: Int, receive: @escaping @Sendable (MotionFrame?) -> Void) {
        manager.deviceMotionUpdateInterval = 1 / Double(hz)
        manager.startDeviceMotionUpdates(using: .xArbitraryZVertical, to: callbacks) { event, error in
            let receipt = MotionTime.now()
            guard error == nil, let event else {
                receive(nil)
                return
            }
            let q = event.attitude.quaternion
            let r = event.rotationRate
            let g = event.gravity
            let a = event.userAcceleration
            receive(MotionFrame(uptime: event.timestamp, receivedUptime: receipt.uptime,
                                receivedUTC: receipt.utc, attitude: [q.x, q.y, q.z, q.w],
                                rotationRate: [r.x, r.y, r.z], gravity: [g.x, g.y, g.z],
                                userAcceleration: [a.x, a.y, a.z]))
        }
    }

    func stop() {
        manager.stopDeviceMotionUpdates()
        callbacks.cancelAllOperations()
    }
}

/// The permission request belongs to a separate preflight, outside active capture.
final class CoreAltitudeSource: AltitudePermissionSource, @unchecked Sendable {
    private let altimeter = CMAltimeter()
    private let callbacks: OperationQueue = {
        let queue = OperationQueue()
        queue.name = "com.snkisk.ski.altimeter"
        queue.maxConcurrentOperationCount = 1
        return queue
    }()

    var altitudeAccess: AltitudeAccess {
        guard CMAltimeter.isRelativeAltitudeAvailable() else { return .unavailable }
        switch CMAltimeter.authorizationStatus() {
        case .authorized: return .authorized
        case .notDetermined: return .undecided
        case .denied: return .denied
        case .restricted: return .restricted
        @unknown default: return .unavailable
        }
    }

    func requestAltitudeAccess(_ reply: @escaping @Sendable () -> Void) {
        guard altitudeAccess == .undecided else { return reply() }
        altimeter.startRelativeAltitudeUpdates(to: callbacks) { _, _ in reply() }
    }

    func startAltitude(_ receive: @escaping @Sendable (AltitudeReading?) -> Void) {
        guard altitudeAccess == .authorized else { return receive(nil) }
        altimeter.startRelativeAltitudeUpdates(to: callbacks) { value, error in
            let receipt = MotionTime.now()
            guard let value, error == nil else { return receive(nil) }
            receive(AltitudeReading(measured: value.timestamp, receipt: receipt,
                                    relativeMeters: value.relativeAltitude.doubleValue,
                                    kilopascals: value.pressure.doubleValue))
        }
    }

    func stopAltitude() {
        altimeter.stopRelativeAltitudeUpdates()
        callbacks.cancelAllOperations()
    }
}
