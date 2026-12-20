import CoreMotion
import Foundation

/// The owner starts and stops a single source serially. Core Motion owns delivery
/// on a separate serial operation queue, never on the main thread or disk queue.
final class CoreMotionSource: MotionSource, AccelerationSource, @unchecked Sendable {
    private let manager = CMMotionManager()
    private let callbacks: OperationQueue = {
        let queue = OperationQueue()
        queue.name = "com.snkisk.ski.device-motion"
        queue.maxConcurrentOperationCount = 1
        queue.qualityOfService = .userInitiated
        return queue
    }()

    private let accelerationCallbacks: OperationQueue = {
        let queue = OperationQueue()
        queue.name = "com.snkisk.ski.accelerometer"
        queue.maxConcurrentOperationCount = 1
        queue.qualityOfService = .userInitiated
        return queue
    }()

    var accelerationAvailable: Bool { manager.isAccelerometerAvailable }

    func startAcceleration(hz: Int, receive: @escaping @Sendable (AccelerationReading?) -> Void) {
        manager.accelerometerUpdateInterval = 1 / Double(hz)
        manager.startAccelerometerUpdates(to: accelerationCallbacks) { event, error in
            let receipt = MotionTime.now()
            guard error == nil, let event else {
                receive(nil)
                return
            }
            let a = event.acceleration
            receive(AccelerationReading(measured: event.timestamp, receipt: receipt, x: a.x, y: a.y, z: a.z))
        }
    }

    func stopAcceleration() {
        manager.stopAccelerometerUpdates()
        accelerationCallbacks.cancelAllOperations()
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
